"""Runtime OpenAI-compatible model call and formal-output guards for statement_audit."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

MODEL_TASK = "选择需核实的红旗并关联三表证据，生成按影响排序的风险复核单"
ARTIFACT_KIND = "红旗复核单JSON/Markdown"


class ModelConfigError(ValueError):
    """Raised when the runtime model endpoint is not configured."""


class ModelTransportError(RuntimeError):
    """Raised when the model endpoint cannot be reached or returns non-2xx."""


class ModelOutputError(ValueError):
    """Raised when model output violates schema, references, or numeric guards."""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _config() -> dict[str, Any]:
    stored: dict[str, str] | None = None
    try:
        from statement_audit.domain.ai_settings import SettingsError, effective_config

        stored = effective_config()
    except (OSError, sqlite3.Error, SettingsError):
        stored = None
    env_base = os.getenv("LLM_BASE_URL", "").strip()
    env_model = os.getenv("LLM_MODEL", "").strip()
    base_url = (stored or {}).get("base_url") or env_base
    model = (stored or {}).get("model") or env_model
    if not base_url or not model:
        raise ModelConfigError("未配置运行时模型：需要 LLM_BASE_URL 与 LLM_MODEL")
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ModelConfigError("LLM_BASE_URL 必须是 http(s) 地址")
    try:
        timeout = float(os.getenv("LLM_TIMEOUT", "45"))
    except ValueError as exc:
        raise ModelConfigError("LLM_TIMEOUT 必须是数值") from exc
    if timeout <= 0:
        raise ModelConfigError("LLM_TIMEOUT 必须大于 0")
    return {
        "base_url": base_url.rstrip("/"),
        "model": model,
        "api_key": (stored or {}).get("api_key") or os.getenv("LLM_API_KEY", ""),
        "timeout": timeout,
        "host": parsed.netloc,
    }


def model_status() -> dict[str, Any]:
    try:
        cfg = _config()
    except ModelConfigError as exc:
        return {"configured": False, "reason": str(exc)}
    return {"configured": True, "model": cfg["model"], "host": cfg["host"]}


def _endpoint(base_url: str) -> str:
    if base_url.endswith("/chat/completions"):
        return base_url
    return base_url + "/chat/completions"


def _request_payload(hard_facts: dict[str, Any]) -> dict[str, Any]:
    system = (
        "你是财报红旗复核助手。只允许从 given candidates 中选择需要核实的红旗；"
        "不得新增红旗、改写金额/比率/阈值或编造证据。输出严格 JSON："
        "summary（字符串，中文，80字以内）、items（数组，1-20项）。每项含 "
        "flag_id（必须来自 candidates）、impact（整数1-5，5为影响最大）、"
        "rationale（为什么需要核实，必须引用给定证据的语义）、action（可执行的复核动作）、"
        "evidence_refs（只能从该 candidate 的 evidence_refs 中选取，非空）。"
        "按影响从高到低排列，不要输出 markdown。"
    )
    user = {
        "task": MODEL_TASK,
        "formal_artifact": ARTIFACT_KIND,
        "hard_facts": hard_facts,
        "instructions": (
            "硬规则已先计算金额、比率、阈值和候选；模型只做选择、归因、影响判断和复核建议。"
            "若信息不足，不得假设缺失数据；选择保守且可核实的候选。"
        ),
    }
    return {
        "model": _config()["model"],
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False, sort_keys=True)},
        ],
    }


def _post_json(payload: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "statement-audit-model-client",
    }
    if cfg["api_key"]:
        headers["Authorization"] = "Bearer " + cfg["api_key"]
    request = urllib.request.Request(
        _endpoint(cfg["base_url"]), data=body, method="POST", headers=headers
    )
    try:
        with urllib.request.urlopen(request, timeout=cfg["timeout"]) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise ModelTransportError(f"模型端点 HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ModelTransportError(f"模型端点不可达: {exc}") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ModelOutputError("模型端点返回非 JSON") from exc


def _content(response: dict[str, Any]) -> str:
    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelOutputError("模型响应缺少 choices[0].message.content") from exc
    if isinstance(content, dict):
        return json.dumps(content, ensure_ascii=False)
    if not isinstance(content, str) or not content.strip():
        raise ModelOutputError("模型 content 为空")
    return content.strip()


def _strip_fence(text: str) -> str:
    if text.startswith("```"):
        lines = text.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


ADVICE_WORDS = ("买入", "卖出", "增持", "减持", "目标价", "投资建议", "评级", "推荐")
FINANCIAL_CONTEXT = (
    "现金流",
    "净利润",
    "营业收入",
    "营收",
    "资产",
    "负债",
    "权益",
    "毛利率",
    "净利率",
    "流动比率",
    "资产负债率",
    "应收账款",
    "存货",
    "金额",
    "成本",
    "费率",
    "覆盖",
    "增速",
    "元",
    "万元",
    "亿元",
    "%",
    "％",
    "倍",
    "比率",
    "率",
)
NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])\d+(?:\.\d+)?")
RATIO_UNITS = {"ratio", "%", "％", "百分比", "个百分点", "倍", "bp", "基点"}
PCT_UNITS = {"ratio", "%", "％", "百分比", "个百分点"}
BP_UNITS = {"bp", "基点"}
MONEY_UNITS = {"CNY", "元", "人民币"}


def _format_variants(value: float) -> set[str]:
    variants = set()
    for fmt in (".0f", ".1f", ".2f", ".3f", ".4f", ".6f"):
        try:
            variants.add(format(value, fmt))
        except (TypeError, ValueError):
            continue
    return variants


def _number_scales(value: Any, unit: Any = "") -> dict[str, set[str]]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return {}
    base = _format_variants(number)
    raw = str(value or "").strip()
    if raw:
        base.add(raw)
    scales = {"raw": {item for item in base if item not in {"", "nan", "inf", "-inf"}}}
    unit_text = str(unit or "").strip()
    if unit_text in PCT_UNITS:
        scales["pct"] = _format_variants(number * 100)
    if unit_text in BP_UNITS:
        scales["bp"] = _format_variants(number * 10000)
    if unit_text == "倍":
        # A multiple is the raw ratio (0.6 倍 == 0.6), not a percentage.
        scales["raw"] = _format_variants(number)
    if unit_text in MONEY_UNITS:
        scales["wan"] = _format_variants(number / 10000)
        scales["yi"] = _format_variants(number / 100000000)
    return {
        key: {item for item in values if item not in {"", "nan", "inf", "-inf"}}
        for key, values in scales.items()
    }


def _tokens(text: Any) -> list[str]:
    if not isinstance(text, str):
        return []
    return [match.group(0) for match in NUMBER_RE.finditer(text)]


def _unit_kind(unit: Any) -> str:
    text = str(unit or "").strip()
    if text in RATIO_UNITS:
        return "ratio"
    if text in MONEY_UNITS or text in {"金额", "人民币"}:
        return "money"
    return "other"


def _metric_aliases(label: Any) -> set[str]:
    text = str(label or "").strip()
    aliases = {text}
    if not text:
        return aliases
    aliases.add(text.replace(" ", ""))
    if text == "经营现金流/净利润":
        aliases.update(
            {
                "经营现金流覆盖",
                "经营现金流覆盖率",
                "现金流覆盖",
                "现金流覆盖率",
                "利润含金量",
            }
        )
    if text == "应收增速-营收增速":
        aliases.update({"应收增速差", "应收与营收增速差"})
    if text == "存货增速-营收增速":
        aliases.update({"存货增速差", "存货与营收增速差"})
    return aliases


def _fact_atoms(hard_facts: dict[str, Any]) -> list[dict[str, Any]]:
    """Build fact/threshold atoms without merging amount and ratio labels."""
    atoms: list[dict[str, Any]] = []

    def add(label: Any, value: Any, unit: Any, kind: str) -> None:
        aliases = _metric_aliases(label)
        variants = _number_scales(value, unit)
        if not aliases or not variants:
            return
        atoms.append(
            {
                "aliases": aliases,
                "unit": _unit_kind(unit),
                "kind": kind,
                "numbers": variants,
            }
        )

    for evidence in hard_facts.get("evidence", []) or []:
        if isinstance(evidence, dict):
            add(evidence.get("label"), evidence.get("value"), evidence.get("unit"), "fact")

    for candidate in hard_facts.get("candidates", []) or []:
        if not isinstance(candidate, dict):
            continue
        metric = candidate.get("metric")
        if not isinstance(metric, dict):
            continue
        aliases = _metric_aliases(metric.get("name"))
        unit = metric.get("unit")
        add(metric.get("name"), metric.get("value"), unit, "fact")
        for token in _tokens(metric.get("threshold")):
            variants = _number_scales(token, unit)
            if not aliases or not variants:
                continue
            atoms.append(
                {
                    "aliases": aliases,
                    "unit": _unit_kind(unit),
                    "kind": "threshold",
                    "numbers": variants,
                }
            )
    return atoms


def _explicit_unit(text: str, end: int) -> tuple[str, str] | None:
    """Return (unit kind, scale key) for the suffix after a number.

    Money and ratio must not share a scale key: ``元`` is money/raw while ``倍``
    is ratio/raw, and ``%`` is ratio/pct.  The caller binds both the atom's unit
    kind and the scale key before allowing the number.
    """
    suffix = text[end: end + 20].lstrip()
    if suffix.startswith(("亿元", "亿")):
        return "money", "yi"
    if suffix.startswith(("万元", "万")):
        return "money", "wan"
    if suffix.startswith(("人民币", "CNY", "元")):
        return "money", "raw"
    if suffix.startswith(("个百分点", "%", "％", "百分之")):
        return "ratio", "pct"
    if suffix.startswith(("bp", "基点")):
        return "ratio", "bp"
    if suffix.startswith("倍"):
        return "ratio", "raw"
    return None


def _threshold_context(text: str, start: int, end: int) -> bool:
    prefix = text[max(0, start - 12): start]
    suffix = text[end: end + 4]
    markers = ("阈值", "上限", "下限", "低于", "高于", "超过", "小于", "大于", "<", ">", "≤", "≥")
    if any(marker in prefix for marker in markers):
        return True
    return any(suffix.startswith(marker) for marker in ("以上", "以下", "以内"))


def _is_operational_number(text: str, end: int) -> bool:
    suffix = text[end: end + 10].lstrip()
    return suffix.startswith(
        (
            "年",
            "天",
            "日",
            "月",
            "周",
            "小时",
            "分钟",
            "秒",
            "次",
            "步",
            "个交易日",
            "交易日",
            "季度",
        )
    )


def _alias_gap(text: str, start: int, end: int, alias: str) -> int | None:
    left = max(0, start - 40)
    right = min(len(text), end + 40)
    pos = text.find(alias, left, right)
    best: int | None = None
    while pos != -1:
        alias_end = pos + len(alias)
        if alias_end <= start:
            gap = start - alias_end
        elif pos >= end:
            gap = pos - end
        else:
            gap = 0
        best = gap if best is None else min(best, gap)
        if best == 0:
            break
        pos = text.find(alias, pos + 1, right)
    return best


def _bound_atoms(
    text: str,
    start: int,
    end: int,
    atoms: list[dict[str, Any]],
    include_threshold: bool,
) -> list[dict[str, Any]]:
    best_gap: int | None = None
    chosen: list[dict[str, Any]] = []
    for atom in atoms:
        if atom["kind"] == "threshold" and not include_threshold:
            continue
        gaps = [
            gap
            for alias in atom["aliases"]
            if (gap := _alias_gap(text, start, end, alias)) is not None
        ]
        if not gaps:
            continue
        gap = min(gaps)
        if best_gap is None or gap < best_gap:
            best_gap = gap
            chosen = [atom]
        elif gap == best_gap:
            chosen.append(atom)
    return chosen


def _is_number_allowed(token: str, numbers: set[str]) -> bool:
    if token in numbers:
        return True
    try:
        value = float(token)
    except ValueError:
        return False
    for item in numbers:
        try:
            if abs(value - float(item)) <= 0.0005:
                return True
        except ValueError:
            continue
    return False


def validate_text_guard(text: Any, field: str, hard_facts: dict[str, Any]) -> None:
    """Reject advice wording and numbers not bound to the nearest fact atom."""
    if not isinstance(text, str):
        return
    advice = [word for word in ADVICE_WORDS if word in text]
    if advice:
        raise ModelOutputError(f"{field} 含投资建议措辞: {','.join(advice)}")
    atoms = _fact_atoms(hard_facts)
    for match in NUMBER_RE.finditer(text):
        token = match.group(0)
        try:
            float(token)
        except ValueError:
            continue
        if token.isdigit() and 1900 <= int(token) <= 2100:
            continue
        if _is_operational_number(text, match.end()):
            continue
        window = text[max(0, match.start() - 40): match.end() + 40]
        explicit = _explicit_unit(text, match.end())
        threshold_context = _threshold_context(text, match.start(), match.end())
        chosen = _bound_atoms(text, match.start(), match.end(), atoms, threshold_context)
        if explicit is not None:
            unit_kind, scale_key = explicit
            chosen = [
                atom
                for atom in chosen
                if atom["unit"] == unit_kind and scale_key in atom["numbers"]
            ]
        if not chosen:
            if any(term in window for term in FINANCIAL_CONTEXT):
                if explicit is None:
                    raise ModelOutputError(f"{field} 的数字缺少金额或比率单位: {token}")
                unit_kind, scale_key = explicit
                chosen = [
                    atom
                    for atom in atoms
                    if atom["kind"] == "fact"
                    and atom["unit"] == unit_kind
                    and scale_key in atom["numbers"]
                ]
                if not chosen:
                    raise ModelOutputError(
                        f"{field} 的数字未绑定到指标、单位或阈值: {token}"
                    )
            else:
                continue
        scale_key = explicit[1] if explicit is not None else "raw"
        allowed = set().union(
            *(atom["numbers"].get(scale_key, set()) for atom in chosen)
        )
        if not _is_number_allowed(token, allowed):
            raise ModelOutputError(f"{field} 含未经硬事实支持的数字: {token}")


def validate_model_output(output: Any, hard_facts: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(output, dict):
        raise ModelOutputError("模型输出根必须是 JSON 对象")
    summary = output.get("summary")
    if not isinstance(summary, str) or not summary.strip() or len(summary) > 1000:
        raise ModelOutputError("summary 必须是非空字符串且不超过 1000 字")
    validate_text_guard(summary, "summary", hard_facts)
    items = output.get("items")
    if not isinstance(items, list) or not (1 <= len(items) <= 20):
        raise ModelOutputError("items 必须是 1-20 项的数组")
    candidates = {item["flag_id"]: item for item in hard_facts["candidates"]}
    selected: set[str] = set()
    normalized = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ModelOutputError(f"items[{index}] 必须是对象")
        flag_id = item.get("flag_id")
        if not isinstance(flag_id, str) or flag_id not in candidates:
            raise ModelOutputError(f"items[{index}].flag_id 不在候选红旗中: {flag_id!r}")
        if flag_id in selected:
            raise ModelOutputError(f"红旗重复选择: {flag_id}")
        selected.add(flag_id)
        impact = item.get("impact")
        if isinstance(impact, bool) or not isinstance(impact, (int, float)):
            raise ModelOutputError(f"{flag_id}.impact 必须是 1-5 的整数")
        impact_int = int(impact)
        if impact_int != impact or not (1 <= impact_int <= 5):
            raise ModelOutputError(f"{flag_id}.impact 超出 1-5 或不是整数")
        rationale = item.get("rationale")
        action = item.get("action")
        if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 800:
            raise ModelOutputError(f"{flag_id}.rationale 必须是非空字符串且不超过 800 字")
        if not isinstance(action, str) or not action.strip() or len(action) > 500:
            raise ModelOutputError(f"{flag_id}.action 必须是非空字符串且不超过 500 字")
        validate_text_guard(rationale, f"{flag_id}.rationale", hard_facts)
        validate_text_guard(action, f"{flag_id}.action", hard_facts)
        refs = item.get("evidence_refs")
        if not isinstance(refs, list) or not refs:
            raise ModelOutputError(f"{flag_id}.evidence_refs 必须是非空数组")
        allowed = set(candidates[flag_id]["evidence_refs"])
        if not set(refs).issubset(allowed):
            raise ModelOutputError(f"{flag_id}.evidence_refs 含未知引用")
        evidence = {
            ref: next((e for e in hard_facts["evidence"] if e["ref"] == ref), None)
            for ref in refs
        }
        if any(value is None for value in evidence.values()):
            raise ModelOutputError(f"{flag_id}.evidence_refs 无法回溯")
        normalized.append(
            {
                "flag_id": flag_id,
                "title": candidates[flag_id]["title"],
                "severity": candidates[flag_id]["severity"],
                "impact": impact_int,
                "rationale": rationale.strip(),
                "action": action.strip(),
                "metric": candidates[flag_id]["metric"],
                "evidence": [evidence[ref] for ref in refs],
            }
        )
    normalized.sort(key=lambda item: (-item["impact"], item["flag_id"]))
    output_sha = hashlib.sha256(
        json.dumps(output, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "summary": summary.strip(),
        "items": normalized,
        "selected_count": len(normalized),
        "candidate_count": len(candidates),
        "deferred_flags": sorted(set(candidates) - selected),
        "output_sha256": output_sha,
    }


def chat_json(messages: list[dict[str, str]], max_retries: int = 1) -> dict[str, Any]:
    """One JSON-mode chat turn, with bounded retries on transport failures only."""
    cfg = _config()
    payload = {
        "model": cfg["model"],
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": messages,
    }
    request_sha = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    for attempt in range(max_retries + 1):
        try:
            response = _post_json(payload, cfg)
        except ModelTransportError:
            if attempt >= max_retries:
                raise
            time.sleep(0.4 * (attempt + 1))
            continue
        raw = _content(response)
        try:
            output = json.loads(_strip_fence(raw))
        except json.JSONDecodeError as exc:
            raise ModelOutputError("模型输出不是合法 JSON") from exc
        if not isinstance(output, dict):
            raise ModelOutputError("模型输出根必须是 JSON 对象")
        output["_request_sha256"] = request_sha
        return output
    raise ModelTransportError("模型端点不可达：重试次数已用尽")


def model_probe() -> dict[str, Any]:
    """User-initiated connection test; never called automatically on save."""
    cfg = _config()
    payload = {
        "model": cfg["model"],
        "temperature": 0,
        "messages": [
            {"role": "system", "content": "只输出 JSON 对象，不要解释。"},
            {"role": "user", "content": '返回 {"ok": true, "probe": "statement-audit"}'},
        ],
    }
    response = _post_json(payload, cfg)
    raw = _content(response)
    try:
        reply = json.loads(_strip_fence(raw))
    except json.JSONDecodeError:
        reply = {"raw": raw[:200]}
    return {"ok": True, "model": cfg["model"], "host": cfg["host"], "reply": reply}


def request_model_review(hard_facts: dict[str, Any]) -> dict[str, Any]:
    cfg = _config()
    payload = _request_payload(hard_facts)
    request_sha = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    response = _post_json(payload, cfg)
    raw = _content(response)
    try:
        output = json.loads(_strip_fence(raw))
    except json.JSONDecodeError as exc:
        raise ModelOutputError("模型输出不是合法 JSON") from exc
    validated = validate_model_output(output, hard_facts)
    run = {
        "run_id": str(uuid.uuid4()),
        "provider": "openai-compatible",
        "model": cfg["model"],
        "host": cfg["host"],
        "request_sha256": request_sha,
        "output_sha256": validated["output_sha256"],
        "created_at": now_iso(),
        "temperature": 0,
    }
    return {"model_run": run, "model_output": output, "review": validated}
