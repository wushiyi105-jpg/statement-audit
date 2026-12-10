"""End-to-end CLI and HTTP flows for statement_audit."""
from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from statement_audit.iface.cli import app as cli_app
from statement_audit.iface.web import app as web_app

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "examples" / "statement-audit-case.json"
runner = CliRunner()
client = TestClient(web_app)


def sample() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def test_cli_review_confirm_and_show(
    model_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    monkeypatch.setenv("STATEMENT_AUDIT_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    review_path = tmp_path / "review.json"
    review_result = runner.invoke(
        cli_app, ["review", "--input", str(SAMPLE_PATH), "--out", str(review_path)]
    )
    assert review_result.exit_code == 0, review_result.output
    document = json.loads(review_path.read_text(encoding="utf-8"))
    assert document["status"] == "model_reviewed"

    confirm_result = runner.invoke(
        cli_app,
        ["confirm", "--review", str(review_path), "--out-dir", str(tmp_path / "artifacts")],
    )
    assert confirm_result.exit_code == 0, confirm_result.output
    md = tmp_path / "artifacts" / "statement-audit-synthetic-001-复核单.md"
    assert md.exists()
    assert "CF001" in md.read_text(encoding="utf-8")

    show_result = runner.invoke(
        cli_app, ["show", "--case-id", "statement-audit-synthetic-001"]
    )
    assert show_result.exit_code == 0, show_result.output
    assert "confirmed" in show_result.output


def test_cli_review_without_model_exits_without_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    out = tmp_path / "review.json"
    result = runner.invoke(
        cli_app, ["review", "--input", str(SAMPLE_PATH), "--out", str(out)]
    )
    assert result.exit_code == 3
    assert "模型未配置" in result.output
    assert not out.exists()


def test_web_review_confirm_download_and_history(
    model_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    monkeypatch.setenv("STATEMENT_AUDIT_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    response = client.post("/api/review", json=sample())
    assert response.status_code == 200, response.text
    document = response.json()
    assert document["status"] == "model_reviewed"

    confirm = client.post("/api/confirm", json={"review": document})
    assert confirm.status_code == 200, confirm.text
    saved = confirm.json()
    assert saved["created"] is True
    assert saved["review"]["status"] == "confirmed"

    second = client.post("/api/confirm", json={"review": document})
    assert second.status_code == 200
    assert second.json()["created"] is False
    assert second.json()["id"] == saved["id"]

    json_download = client.get(saved["json_url"])
    assert json_download.status_code == 200
    assert "confirmed" in json_download.text
    assert "filename*=UTF-8''" in json_download.headers["content-disposition"]
    md_download = client.get(saved["markdown_url"])
    assert md_download.status_code == 200
    assert "CF001" in md_download.text

    history = client.get("/api/reviews/statement-audit-synthetic-001")
    assert history.status_code == 200
    assert history.json()["id"] == saved["id"]

    evidence_dir = ROOT / "test-evidence"
    evidence_dir.mkdir(exist_ok=True)
    bundle = {
        "task_id": "next40-01-statement-audit-20261210",
        "request": model_endpoint.last_request,
        "model_run": document["model_run"],
        "source_refs": document["source_refs"],
        "selected": [
            {
                "flag_id": item["flag_id"],
                "impact": item["impact"],
                "metric": item["metric"],
                "evidence_refs": [e["ref"] for e in item["evidence"]],
            }
            for item in document["review"]["items"]
        ],
        "model_output_sha256": document["model_run"]["output_sha256"],
        "formal_object_id": saved["id"],
        "formal_object_status": saved["review"]["status"],
        "formal_object_sha256": sha256(
            json.dumps(saved["review"], ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest(),
        "download_json_sha256": sha256(json_download.content).hexdigest(),
        "download_markdown_sha256": sha256(md_download.content).hexdigest(),
    }
    (evidence_dir / "statement-audit-synthetic-http.json").write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def test_web_review_without_model_returns_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    response = client.post("/api/review", json=sample())
    assert response.status_code == 503
    assert "模型未配置" in response.json()["detail"]
