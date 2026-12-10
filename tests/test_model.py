"""Model path, guards and no-fake-success tests for statement_audit."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from statement_audit.domain.engine import (
    ModelConfigError,
    ModelOutputError,
    ModelTransportError,
    confirm_document,
    get_record,
    run_model_review,
)
from statement_audit.domain.model import model_status

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "examples" / "statement-audit-case.json"


def sample() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def test_model_review_selects_candidates_and_sorts_by_impact(
    model_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    document = run_model_review(sample())
    assert document["status"] == "model_reviewed"
    assert document["model_run"]["model"] == "synthetic-model"
    assert document["review"]["selected_count"] == 3
    assert document["review"]["candidate_count"] == 5
    assert [item["flag_id"] for item in document["review"]["items"]] == [
        "CF001",
        "AR001",
        "LEV001",
    ]
    assert document["review"]["items"][0]["metric"]["value"] == 0.6
    assert document["review"]["deferred_flags"] == ["INV001", "LIQ001"]
    assert document["review"]["output_sha256"] == document["model_run"]["output_sha256"]
    request = model_endpoint.last_request
    assert request["model"] == "synthetic-model"
    user_payload = json.loads(request["messages"][1]["content"])
    assert "hard_facts" in user_payload
    assert user_payload["task"].startswith("选择需核实")


def test_confirmation_is_idempotent(
    model_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    document = run_model_review(sample())
    first, created = confirm_document(document)
    second, created_again = confirm_document(document)
    assert created is True
    assert created_again is False
    assert first["id"] == second["id"]
    assert first["status"] == "confirmed"
    assert get_record(first["case_id"])["id"] == first["id"]


def test_unknown_evidence_reference_is_rejected(
    model_endpoint: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = {
        "summary": "测试非法引用",
        "items": [
            {
                "flag_id": "CF001",
                "impact": 5,
                "rationale": "引用不存在的证据",
                "action": "重跑",
                "evidence_refs": ["E99"],
            }
        ],
    }
    model_endpoint.content = json.dumps(output, ensure_ascii=False)
    with pytest.raises(ModelOutputError, match="未知引用"):
        run_model_review(sample())


def test_unknown_flag_and_non_integer_impact_are_rejected(
    model_endpoint: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = {
        "summary": "测试非法红旗与影响",
        "items": [
            {
                "flag_id": "EVIL001",
                "impact": 5,
                "rationale": "不应通过",
                "action": "不应通过",
                "evidence_refs": ["E4"],
            }
        ],
    }
    model_endpoint.content = json.dumps(output, ensure_ascii=False)
    with pytest.raises(ModelOutputError, match="不在候选红旗"):
        run_model_review(sample())

    output["items"][0]["flag_id"] = "CF001"
    output["items"][0]["impact"] = 4.5
    model_endpoint.content = json.dumps(output, ensure_ascii=False)
    with pytest.raises(ModelOutputError, match="整数"):
        run_model_review(sample())


def test_http_failure_is_explicit(model_endpoint: Any) -> None:
    model_endpoint.forced_status = 500
    with pytest.raises(ModelTransportError, match="HTTP 500"):
        run_model_review(sample())


def test_no_model_config_fails_without_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    with pytest.raises(ModelConfigError):
        run_model_review(sample())
    assert get_record("statement-audit-synthetic-001") is None
    assert model_status()["configured"] is False


def test_tampered_review_is_rejected_on_confirm(
    model_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    document = run_model_review(sample())
    document["model_output"]["items"][0]["rationale"] = "确认前被偷偷改过"
    with pytest.raises(ModelOutputError, match="确认前被修改"):
        confirm_document(document)
