"""Stage C tests: four-capability plan, tools, workbench pages and settings."""
from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from conftest import agent_final_output, agent_turns
from fastapi.testclient import TestClient

from statement_audit.domain.analysis import compute_hard_facts
from statement_audit.domain.engine import (
    confirm_document,
    run_agent_review,
    write_artifacts,
)
from statement_audit.domain.model import ModelConfigError, ModelTransportError
from statement_audit.domain.plan import (
    PlanError,
    PlanStepLimitError,
    run_plan,
    validate_narrative,
)
from statement_audit.domain.tools import build_registry
from statement_audit.iface.web import app as web_app

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "examples" / "statement-audit-case.json"
client = TestClient(web_app)


def sample() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def meta(case: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_id": case["case_id"],
        "title": case["title"],
        "reporting_period": "2025年度",
        "currency": "CNY",
        "sources": case["sources"],
        "notice": "合成样例",
    }


def scripted(turns: list[dict[str, Any]]) -> Any:
    remaining = list(turns)

    def chat(_: list[dict[str, str]]) -> dict[str, Any]:
        if not remaining:
            raise AssertionError("scripted chat exhausted")
        return remaining.pop(0)

    return chat


def tool_turn(tool: str, **args: str) -> dict[str, Any]:
    return {"action": "tool", "tool": tool, "args": args, "reason": "unit"}


def test_plan_runs_tools_then_final() -> None:
    case = sample()
    facts = compute_hard_facts(case)
    registry = build_registry(facts, meta(case))
    result = run_plan(
        facts, meta(case), registry, scripted([tool_turn("case_profile"), agent_final_output()])
    )
    assert result["plan"]["tool_call_count"] == 1
    assert result["plan"]["stop_reason"] == "final"
    assert result["review"]["selected_count"] == 3
    assert all(item["explanation"]["why"] for item in result["review"]["items"])
    assert result["plan"]["trace"][0]["observation"]["ok"] is True


def test_plan_recovers_from_unknown_flag() -> None:
    case = sample()
    facts = compute_hard_facts(case)
    registry = build_registry(facts, meta(case))
    result = run_plan(
        facts,
        meta(case),
        registry,
        scripted(
            [
                tool_turn("flag_detail", flag_id="ZZZ"),
                tool_turn("flag_detail", flag_id="CF001"),
                agent_final_output(),
            ]
        ),
    )
    first, second = result["plan"]["trace"][0], result["plan"]["trace"][1]
    assert first["ok"] is False
    assert first["observation"]["error"]["code"] == "tool_error"
    assert second["ok"] is True
    assert result["plan"]["failed_tool_count"] == 1


def test_plan_rejects_final_without_tools() -> None:
    case = sample()
    facts = compute_hard_facts(case)
    registry = build_registry(facts, meta(case))
    with pytest.raises(PlanError):
        run_plan(facts, meta(case), registry, scripted([agent_final_output()]))


def test_plan_stops_at_step_limit() -> None:
    case = sample()
    facts = compute_hard_facts(case)
    registry = build_registry(facts, meta(case))
    with pytest.raises(PlanStepLimitError):
        run_plan(
            facts,
            meta(case),
            registry,
            scripted([tool_turn("case_profile") for _ in range(9)]),
            max_steps=3,
        )


def test_narrative_requires_every_flag_and_no_advice() -> None:
    base = agent_final_output()
    broken = dict(base)
    broken["narrative"] = base["narrative"].replace("LEV001", "该杠杆项")
    with pytest.raises(PlanError):
        validate_narrative(broken, ["CF001", "AR001", "LEV001"])
    advice = dict(base)
    advice["narrative"] = base["narrative"].replace("本单先核对", "建议买入前先核对")
    with pytest.raises(PlanError):
        validate_narrative(advice, ["CF001", "AR001", "LEV001"])


def test_plan_rejects_short_explanation() -> None:
    case = sample()
    facts = compute_hard_facts(case)
    registry = build_registry(facts, meta(case))
    final = agent_final_output()
    final["explanations"][0]["why"] = "太短"
    with pytest.raises(PlanError):
        run_plan(facts, meta(case), registry, scripted([tool_turn("case_profile"), final]))


def test_agent_http_end_to_end_confirm_and_export(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    monkeypatch.setenv("STATEMENT_AUDIT_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    document = run_agent_review(sample())
    assert document["stage"] == "agent"
    assert document["plan"]["tool_call_count"] == 2
    assert document["capabilities"]["plan"]["status"] == "model"
    assert len(agent_endpoint.contents) == len(agent_turns())

    record, created = confirm_document(document)
    assert created is True
    _json_path, md = write_artifacts(record, tmp_path / "artifacts")
    text = md.read_text(encoding="utf-8")
    assert "处置建议" in text
    assert "执行轨迹" in text

    evidence_dir = ROOT / "test-evidence"
    evidence_dir.mkdir(exist_ok=True)
    bundle = {
        "task_id": "next40-01-statement-audit-20261210",
        "stage": "C",
        "selected": [item["flag_id"] for item in document["review"]["items"]],
        "narrative_sha256": sha256(document["narrative"].encode("utf-8")).hexdigest(),
        "plan": document["plan"],
        "model_output_sha256": document["model_run"]["output_sha256"],
        "formal_object_id": record["id"],
    }
    (evidence_dir / "statement-audit-agent.json").write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def test_agent_web_pages_and_audit_flow(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    monkeypatch.setenv("STATEMENT_AUDIT_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    for path in ("/", "/app", "/app/cases", "/app/assistant", "/app/settings/ai", "/help"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "财报体检" in response.text

    audit = client.post("/api/audit", json=sample())
    assert audit.status_code == 200, audit.text
    document = audit.json()
    assert document["stage"] == "agent"

    confirm = client.post("/api/confirm", json={"review": document})
    assert confirm.status_code == 200
    saved = confirm.json()
    detail = client.get("/app/cases/" + saved["id"])
    assert detail.status_code == 200
    assert "执行轨迹" in detail.text
    listing = client.get("/api/reviews")
    assert listing.status_code == 200
    assert listing.json()[0]["stage"] == "agent"


def test_agent_without_model_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    response = client.post("/api/audit", json=sample())
    assert response.status_code == 503
    with pytest.raises(ModelConfigError):
        run_agent_review(sample())


def test_agent_transport_failure_is_reported(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    agent_endpoint.forced_status = 500
    with pytest.raises(ModelTransportError):
        run_agent_review(sample())


def test_settings_save_mask_and_probe(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    saved = client.post(
        "/api/settings/ai",
        json={
            "base_url": f"http://127.0.0.1:{agent_endpoint.server_port}/v1",
            "model": "synthetic-model",
            "api_key": "sk-test-12345678",
        },
    ).json()
    assert saved["configured"] is True
    assert saved["source"] == "database"
    assert "12345678" not in json.dumps(saved)
    assert saved["api_key_masked"].startswith("••••")

    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    probe = client.post("/api/settings/ai/test")
    assert probe.status_code == 200, probe.text
    assert probe.json()["ok"] is True

    cleared = client.delete("/api/settings/ai/key").json()
    assert cleared["api_key_masked"] == "未保存"
    removed = client.delete("/api/settings/ai").json()
    assert removed["configured"] is False
