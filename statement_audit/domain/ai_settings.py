"""Per-install model settings for the single-operator Web app.

The key is sealed with a local secret derived from a file next to the SQLite
database. This is a local obfuscation layer for one operator on one machine,
not a shared-secret KMS; the API only ever returns a mask.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from statement_audit.domain.store import db_path

KEY_FILE = "model.key"


class SettingsError(ValueError):
    """Raised when submitted settings cannot be accepted."""


def _secret() -> bytes:
    configured = os.getenv("STATEMENT_AUDIT_SECRET", "").strip()
    if configured:
        return hashlib.sha256(configured.encode("utf-8")).digest()
    path = db_path().parent / KEY_FILE
    if path.exists():
        return path.read_bytes()[:32]
    path.parent.mkdir(parents=True, exist_ok=True)
    material = secrets.token_bytes(32)
    path.write_bytes(material)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return material


def _keystream(nonce: bytes, length: int) -> bytes:
    secret = _secret()
    blocks = []
    counter = 0
    while sum(len(block) for block in blocks) < length:
        blocks.append(hashlib.sha256(secret + nonce + counter.to_bytes(4, "big")).digest())
        counter += 1
    return b"".join(blocks)[:length]


def seal(plain: str) -> str:
    nonce = secrets.token_bytes(12)
    raw = plain.encode("utf-8")
    data = bytes(a ^ b for a, b in zip(raw, _keystream(nonce, len(raw)), strict=True))
    return "v1:" + nonce.hex() + ":" + base64.b64encode(data).decode("ascii")


def unseal(token: str) -> str:
    parts = token.split(":")
    if len(parts) != 3 or parts[0] != "v1":
        raise SettingsError("无法识别已保存的 Key 格式")
    nonce = bytes.fromhex(parts[1])
    data = base64.b64decode(parts[2])
    return bytes(a ^ b for a, b in zip(data, _keystream(nonce, len(data)), strict=True)).decode(
        "utf-8"
    )


def _connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_settings (
            id TEXT PRIMARY KEY,
            base_url TEXT NOT NULL,
            model TEXT NOT NULL,
            api_key_sealed TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )
    return connection


def _validate(base_url: str, model: str) -> tuple[str, str]:
    base = base_url.strip().rstrip("/")
    name = model.strip()
    if not base or not name:
        raise SettingsError("Base URL 与模型名都必须填写")
    parsed = urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise SettingsError("Base URL 必须是 http(s) 地址")
    if len(name) > 120:
        raise SettingsError("模型名过长")
    return base, name


def save_settings(base_url: str, model: str, api_key: str | None) -> dict[str, Any]:
    base, name = _validate(base_url, model)
    sealed = seal(api_key.strip()) if api_key is not None and api_key.strip() else None
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _connect() as connection:
        connection.execute(
            "INSERT INTO ai_settings (id, base_url, model, api_key_sealed, updated_at) "
            "VALUES ('default', ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET base_url=excluded.base_url, "
            "model=excluded.model, "
            "api_key_sealed=COALESCE(excluded.api_key_sealed, ai_settings.api_key_sealed), "
            "updated_at=excluded.updated_at",
            (base, name, sealed, now),
        )
    return load_settings()


def clear_key() -> dict[str, Any]:
    with _connect() as connection:
        connection.execute(
            "UPDATE ai_settings SET api_key_sealed=NULL, updated_at=? WHERE id='default'",
            (datetime.now(timezone.utc).isoformat(timespec="seconds"),),
        )
    return load_settings()


def delete_settings() -> dict[str, Any]:
    with _connect() as connection:
        connection.execute("DELETE FROM ai_settings WHERE id='default'")
    return load_settings()


def effective_config() -> dict[str, str] | None:
    try:
        with _connect() as connection:
            row = connection.execute(
                "SELECT base_url, model, api_key_sealed FROM ai_settings WHERE id='default'"
            ).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    key = ""
    if row["api_key_sealed"]:
        try:
            key = unseal(row["api_key_sealed"])
        except SettingsError:
            key = ""
    return {"base_url": row["base_url"], "model": row["model"], "api_key": key}


def load_settings() -> dict[str, Any]:
    try:
        with _connect() as connection:
            row = connection.execute(
                "SELECT base_url, model, api_key_sealed, updated_at FROM ai_settings "
                "WHERE id='default'"
            ).fetchone()
    except sqlite3.Error:
        row = None
    env_configured = bool(
        os.getenv("LLM_BASE_URL", "").strip() and os.getenv("LLM_MODEL", "").strip()
    )
    if row is None:
        return {
            "configured": env_configured,
            "source": "environment" if env_configured else "none",
            "base_url": os.getenv("LLM_BASE_URL", ""),
            "model": os.getenv("LLM_MODEL", ""),
            "api_key_masked": "环境变量托管" if os.getenv("LLM_API_KEY") else "未设置",
            "updated_at": None,
        }
    mask = "未保存"
    if row["api_key_sealed"]:
        try:
            plain = unseal(row["api_key_sealed"])
            mask = "••••" + plain[-4:] if len(plain) >= 8 else "••••"
        except SettingsError:
            mask = "无法解密"
    return {
        "configured": True,
        "source": "database",
        "base_url": row["base_url"],
        "model": row["model"],
        "api_key_masked": mask,
        "updated_at": row["updated_at"],
    }


def settings_json(settings: dict[str, Any] | None = None) -> str:
    return json.dumps(settings or load_settings(), ensure_ascii=False, sort_keys=True)


__all__ = [
    "SettingsError",
    "clear_key",
    "delete_settings",
    "effective_config",
    "load_settings",
    "save_settings",
    "seal",
    "unseal",
]
