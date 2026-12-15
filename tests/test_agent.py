"""Stage C tests: four-capability plan, tools, workbench pages and settings."""
from __future__ import annotations

import copy
import json
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    agent_final_output,
    agent_final_output_b,
    agent_turns,
    agent_turns_for,
)
from fastapi.testclient import TestClient

from statement_audit.domain.analysis import compute_hard_facts
from statement_audit.domain.engine import (
    confirm_document,
    get_record,
    run_agent_review,
    write_artifacts,
)
from statement_audit.domain.model import (
    ModelConfigError,
    ModelOutputError,
    ModelTransportError,
    validate_text_guard,
)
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


def json_digest(value: Any) -> str:
    return sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def sync_plan_meta(
    document: dict[str, Any], trace: list[dict[str, Any]], tool_calls: int, failed: int
) -> None:
    plan = document["plan"]
    plan["trace"] = trace
    plan["step_count"] = len(trace)
    plan["tool_call_count"] = tool_calls
    plan["failed_tool_count"] = failed
    plan["plan_sha256"] = json_digest(trace)
    run = document["model_run"]
    run["plan_sha256"] = plan["plan_sha256"]
    run["step_count"] = plan["step_count"]
    run["tool_call_count"] = plan["tool_call_count"]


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


def test_case_profile_reports_source_count() -> None:
    case = sample()
    registry = build_registry(compute_hard_facts(case), meta(case))
    observation = registry.call("case_profile", {}).as_dict()
    assert observation["ok"] is True
    assert observation["data"]["source_count"] == len(case["sources"])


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


def test_confirm_rejects_tampered_agent_narrative_and_keeps_store_empty(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    document = run_agent_review(sample())
    tampered = copy.deepcopy(document)
    tampered["narrative"] = "这是一段未经过模型输出校验的替代正文，不应进入正式复核单。" + (
        "本单先核对 CF001，再核对 AR001 与 LEV001，最后核对资料缺口。" * 5
    )
    with pytest.raises(ModelOutputError, match="narrative"):
        confirm_document(tampered)
    assert get_record(document["case_id"]) is None


def test_confirm_rejects_rehashed_plan_observation(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    document = run_agent_review(sample())
    tampered = copy.deepcopy(document)
    trace = tampered["plan"]["trace"]
    trace[0]["observation"]["data"]["case_id"] = "TAMPERED-CASE"
    trace[0]["observation_sha256"] = json_digest(trace[0]["observation"])
    tampered["plan"]["plan_sha256"] = json_digest(trace)
    tampered["model_run"]["plan_sha256"] = tampered["plan"]["plan_sha256"]
    with pytest.raises(ModelOutputError, match="重放"):
        confirm_document(tampered)
    assert get_record(document["case_id"]) is None


def test_confirm_rejects_stage_downgrade(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    document = run_agent_review(sample())
    tampered = copy.deepcopy(document)
    tampered["stage"] = "base"
    with pytest.raises(ModelOutputError, match="base"):
        confirm_document(tampered)
    assert get_record(document["case_id"]) is None


def test_confirm_rejects_unsupported_financial_number(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    document = run_agent_review(sample())
    tampered = copy.deepcopy(document)
    tampered["model_output"]["summary"] = "经营现金流覆盖率为 0.55，需要核实。"
    with pytest.raises(ModelOutputError, match="0.55"):
        confirm_document(tampered)
    assert get_record(document["case_id"]) is None


def test_text_guard_binds_metric_unit_and_operation_days() -> None:
    facts = compute_hard_facts(sample())
    validate_text_guard(
        "经营现金流为36000元，净利润为6万元；经营现金流覆盖率为0.6倍/60%。",
        "summary",
        facts,
    )
    validate_text_guard("毛利率为31%。", "summary", facts)
    validate_text_guard("近3年，5个工具，按步骤核对。", "narrative", facts)
    with pytest.raises(ModelOutputError, match="3.6"):
        validate_text_guard("经营现金流为3.6元。", "summary", facts)
    with pytest.raises(ModelOutputError, match="0.72"):
        # A ratio atom must not authorize the number as a money amount.
        validate_text_guard("资产负债率为0.72元。", "summary", facts)
    with pytest.raises(ModelOutputError, match="6000000"):
        # A money atom must not authorize the number as a percentage.
        validate_text_guard("经营现金流为6000000%。", "summary", facts)
    with pytest.raises(ModelOutputError, match="0.65"):
        validate_text_guard("资产负债率为0.65。", "summary", facts)


def test_confirm_rejects_ratio_number_as_cash_amount(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    document = run_agent_review(sample())
    tampered = copy.deepcopy(document)
    tampered["model_output"]["summary"] = "经营现金流为 60 元，需要核实。"
    with pytest.raises(ModelOutputError, match="60"):
        confirm_document(tampered)
    assert get_record(document["case_id"]) is None


def test_confirm_rejects_final_only_plan_with_synced_metadata(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    document = run_agent_review(sample())
    tampered = copy.deepcopy(document)
    final = copy.deepcopy(tampered["plan"]["trace"][-1])
    final["step"] = 1
    sync_plan_meta(tampered, [final], 0, 0)
    with pytest.raises(ModelOutputError, match="final 之前"):
        confirm_document(tampered)
    assert get_record(document["case_id"]) is None


def test_confirm_rejects_all_failed_tool_plan_with_synced_metadata(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    document = run_agent_review(sample())
    tampered = copy.deepcopy(document)
    facts = compute_hard_facts(sample())
    registry = build_registry(facts, meta(sample()))
    failed = registry.call("flag_detail", {"flag_id": "ZZZ"}).as_dict()
    failed_step = copy.deepcopy(tampered["plan"]["trace"][0])
    failed_step.update(
        {
            "step": 1,
            "tool": "flag_detail",
            "args": {"flag_id": "ZZZ"},
            "reason": "先查错误编号",
            "ok": False,
            "observation": failed,
            "observation_sha256": json_digest(failed),
        }
    )
    final = copy.deepcopy(tampered["plan"]["trace"][-1])
    final["step"] = 2
    sync_plan_meta(tampered, [failed_step, final], 1, 1)
    with pytest.raises(ModelOutputError, match="至少包含一次重放成功"):
        confirm_document(tampered)
    assert get_record(document["case_id"]) is None


def test_confirm_rejects_actual_six_step_plan_with_synced_metadata(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "reviews.db"))
    document = run_agent_review(sample())
    tampered = copy.deepcopy(document)
    facts = compute_hard_facts(sample())
    registry = build_registry(facts, meta(sample()))
    observation = registry.call("case_profile", {}).as_dict()
    steps = [
        {
            "step": index,
            "action": "tool",
            "tool": "case_profile",
            "args": {},
            "reason": "补充核对",
            "ok": True,
            "observation": observation,
            "observation_sha256": json_digest(observation),
        }
        for index in range(1, 6)
    ]
    final = copy.deepcopy(tampered["plan"]["trace"][-1])
    final["step"] = 6
    sync_plan_meta(tampered, [*steps, final], 5, 0)
    with pytest.raises(ModelOutputError, match="实际步数超过"):
        confirm_document(tampered)
    assert get_record(document["case_id"]) is None


def test_stage_c_two_outputs_and_recovery_evidence(
    agent_endpoint: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = sample()
    out = ROOT / "test-evidence" / "stage-c"
    out.mkdir(parents=True, exist_ok=True)
    agent_endpoint.contents = agent_turns_for(agent_final_output()) + agent_turns_for(
        agent_final_output_b()
    )
    agent_endpoint.calls = 0
    agent_endpoint.history = []

    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "a.db"))
    doc_a = run_agent_review(case)
    requests_a = list(agent_endpoint.history[:3])
    record_a, created_a = confirm_document(doc_a)
    assert created_a is True

    monkeypatch.setenv("STATEMENT_AUDIT_DB", str(tmp_path / "b.db"))
    doc_b = run_agent_review(case)
    requests_b = list(agent_endpoint.history[3:])
    record_b, created_b = confirm_document(doc_b)
    assert created_b is True
    assert doc_a["input_sha256"] == doc_b["input_sha256"]
    assert doc_a["model_run"]["output_sha256"] != doc_b["model_run"]["output_sha256"]
    assert record_a["id"] != record_b["id"]

    _json_a, md_a = write_artifacts(record_a, out / "a")
    _json_b, md_b = write_artifacts(record_b, out / "b")
    files = {
        "input.json": case,
        "doc-a.json": doc_a,
        "doc-b.json": doc_b,
        "record-a.json": record_a,
        "record-b.json": record_b,
        "runs.json": {
            "a": {
                "responses": [json.loads(item) for item in agent_endpoint.contents[:3]],
                "requests": requests_a,
            },
            "b": {
                "responses": [json.loads(item) for item in agent_endpoint.contents[3:]],
                "requests": requests_b,
            },
        },
    }
    for name, value in files.items():
        (out / name).write_text(
            json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    recovery = run_plan(
        compute_hard_facts(case),
        meta(case),
        build_registry(compute_hard_facts(case), meta(case)),
        scripted(
            [
                tool_turn("flag_detail", flag_id="ZZZ"),
                tool_turn("flag_detail", flag_id="CF001"),
                agent_final_output(),
            ]
        ),
    )
    recovery_path = out / "recovery.json"
    recovery_path.write_text(
        json.dumps(
            {
                "failed_then_recovered": recovery["plan"]["failed_tool_count"] == 1,
                "plan": recovery["plan"],
                "selected": [item["flag_id"] for item in recovery["review"]["items"]],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    manifest_files = {}
    for path in sorted(out.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            manifest_files[path.relative_to(out).as_posix()] = sha256(
                path.read_bytes()
            ).hexdigest()
    manifest = {
        "task_id": "next40-01-statement-audit-fix-3b9bd2a-20261214",
        "base_delivery": "3b9bd2a9ba1ccc44529f2a3ee74d11ecb04bf1e3",
        "known_good_sha": "922166243674aef81e0e823697f81b06c2815653",
        "input_sha256": doc_a["input_sha256"],
        "same_input": doc_a["input_sha256"] == doc_b["input_sha256"],
        "different_model_outputs": (
            doc_a["model_run"]["output_sha256"] != doc_b["model_run"]["output_sha256"]
        ),
        "selected_a": [item["flag_id"] for item in doc_a["review"]["items"]],
        "selected_b": [item["flag_id"] for item in doc_b["review"]["items"]],
        "plan_a_sha256": doc_a["plan"]["plan_sha256"],
        "plan_b_sha256": doc_b["plan"]["plan_sha256"],
        "formal_object_ids": [record_a["id"], record_b["id"]],
        "markdown_sha256": {
            "a": sha256(md_a.read_bytes()).hexdigest(),
            "b": sha256(md_b.read_bytes()).hexdigest(),
        },
        "recovery": {
            "failed_tool_count": recovery["plan"]["failed_tool_count"],
            "tool_call_count": recovery["plan"]["tool_call_count"],
        },
        "files": manifest_files,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    assert recovery["plan"]["failed_tool_count"] == 1
    assert manifest["same_input"] is True
    assert manifest["different_model_outputs"] is True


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
