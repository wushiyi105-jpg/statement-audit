"""Business orchestration for statement_audit: facts, model review, confirm, export."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from pathlib import Path
from typing import Any

from statement_audit.domain.analysis import FactInputError, compute_hard_facts
from statement_audit.domain.model import (
    ARTIFACT_KIND,
    MODEL_TASK,
    ModelConfigError,
    ModelOutputError,
    ModelTransportError,
    chat_json,
    model_status,
    now_iso,
    request_model_review,
    validate_model_output,
)
from statement_audit.domain.plan import (
    PlanError,
    run_plan,
    validate_explanations,
    validate_narrative,
    validate_plan,
)
from statement_audit.domain.render import render_markdown
from statement_audit.domain.store import (
    StoreError,
    get_by_case,
    get_by_id,
    list_recent,
    save_review,
)
from statement_audit.domain.tools import TOOL_VERSION, build_registry

REQUIRED_FIELDS = ("case_id", "title", "context", "facts", "sources")


class CaseValidationError(ValueError):
    """Raised when an input case misses required facts or sources."""


def load_case(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CaseValidationError("case root must be a JSON object")
    return data


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaseValidationError(f"{field} must be a non-empty string")
    return value.strip()


def validate_case(case: dict[str, Any]) -> None:
    for field in REQUIRED_FIELDS:
        if field not in case:
            raise CaseValidationError(f"missing field: {field}")
    for field in ("case_id", "title", "context"):
        _text(case[field], field)
    if not isinstance(case["facts"], dict) or not case["facts"]:
        raise CaseValidationError("facts must be a non-empty object")
    sources = case["sources"]
    if not isinstance(sources, list) or not sources:
        raise CaseValidationError("sources must be a non-empty array")
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            raise CaseValidationError(f"sources[{index}] must be an object")
        _text(source.get("name"), f"sources[{index}].name")
        _text(source.get("version"), f"sources[{index}].version")


def canonical_digest(case: dict[str, Any]) -> str:
    payload = json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def source_refs(case: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"name": item["name"].strip(), "version": item["version"].strip()}
        for item in case["sources"]
    ]


def build_draft(case: dict[str, Any]) -> dict[str, Any]:
    validate_case(case)
    try:
        hard_facts = compute_hard_facts(case)
    except FactInputError as exc:
        raise CaseValidationError(str(exc)) from exc
    return {
        "schema_version": "0.2",
        "case_id": case["case_id"].strip(),
        "status": "facts_ready",
        "stage": "base",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "model_status": model_status(),
        "input_sha256": canonical_digest(case),
        "source_refs": source_refs(case),
        "hard_facts": hard_facts,
        "notice": (
            "硬事实已由规则复算；运行模型后才会生成需核实的红旗清单。"
            "未配置模型、超时或非法输出时不会产生正式复核单。"
        ),
    }


def run_model_review(case: dict[str, Any]) -> dict[str, Any]:
    validate_case(case)
    try:
        hard_facts = compute_hard_facts(case)
    except FactInputError as exc:
        raise CaseValidationError(str(exc)) from exc
    result = request_model_review(hard_facts)
    return {
        "schema_version": "0.2",
        "case_id": case["case_id"].strip(),
        "status": "model_reviewed",
        "stage": "base",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": canonical_digest(case),
        "input_case": case,
        "source_refs": source_refs(case),
        "hard_facts": hard_facts,
        "model_run": result["model_run"],
        "model_output": result["model_output"],
        "review": result["review"],
        "notice": (
            "模型结果已通过 schema、数字和引用校验，但尚未正式保存；"
            "必须由用户显式确认后才写入本地复核库。"
        ),
    }


def _case_meta(case: dict[str, Any], hard_facts: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_id": case["case_id"].strip(),
        "title": case["title"].strip(),
        "context": case["context"].strip(),
        "reporting_period": hard_facts.get("reporting_period"),
        "currency": hard_facts.get("currency"),
        "sources": source_refs(case),
        "notice": (
            "复核依据为提供的报表数据；正式使用前请确认报告期、币种、来源名称与版本。"
            "合成样例仅用于开发、自检与演示。"
        ),
    }


def run_agent_review(case: dict[str, Any]) -> dict[str, Any]:
    """Judge -> explain -> generate -> plan, all in one runtime-model task."""
    validate_case(case)
    try:
        hard_facts = compute_hard_facts(case)
    except FactInputError as exc:
        raise CaseValidationError(str(exc)) from exc
    meta = _case_meta(case, hard_facts)
    registry = build_registry(hard_facts, meta)
    result = run_plan(hard_facts, meta, registry, chat_json)
    review = result["review"]
    plan = result["plan"]
    run_id = str(uuid.uuid4())
    selected = [item["flag_id"] for item in review["items"]]
    capabilities = {
        "judge": {
            "status": "model",
            "selected_count": review["selected_count"],
            "candidate_count": review["candidate_count"],
            "deferred_flags": review["deferred_flags"],
        },
        "explain": {
            "status": "model",
            "explained_flags": selected,
            "uncertainty_items": len(selected),
        },
        "generate": {
            "status": "model",
            "artifact": "红旗复核单与处置建议",
            "narrative_chars": len(result["narrative"]),
        },
        "plan": {
            "status": "model",
            "tool_version": TOOL_VERSION,
            "tool_calls": plan["tool_call_count"],
            "steps": plan["step_count"],
            "stop_reason": plan["stop_reason"],
            "tools": registry.names(),
        },
    }
    return {
        "schema_version": "0.3",
        "case_id": meta["case_id"],
        "status": "model_reviewed",
        "stage": "agent",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": canonical_digest(case),
        "input_case": case,
        "source_refs": meta["sources"],
        "hard_facts": hard_facts,
        "model_run": {
            "run_id": run_id,
            "provider": "openai-compatible",
            "model": (model_status().get("model") or "unknown"),
            "host": (model_status().get("host") or "unknown"),
            "request_sha256": result.get("request_sha256", ""),
            "output_sha256": review["output_sha256"],
            "plan_sha256": plan["plan_sha256"],
            "created_at": now_iso(),
            "temperature": 0,
            "step_count": plan["step_count"],
            "tool_call_count": plan["tool_call_count"],
        },
        "model_output": result["raw_output"],
        "review": review,
        "narrative": result["narrative"],
        "plan": plan,
        "capabilities": capabilities,
        "notice": (
            "模型在受控工具循环中完成判断、解释、生成与规划；金额、比率与阈值由规则复算。"
            "结果尚未正式保存，需用户显式确认。"
        ),
    }


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ModelOutputError(message)


def confirm_document(document: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    required = (
        "case_id",
        "status",
        "stage",
        "input_sha256",
        "input_case",
        "source_refs",
        "hard_facts",
        "model_run",
        "model_output",
    )
    for key in required:
        if key not in document:
            raise ModelOutputError(f"复核文件缺少字段: {key}")
    stage = document.get("stage")
    _require(stage in {"base", "agent"}, "stage 必须是 base 或 agent")
    _require(document["status"] == "model_reviewed", "只能确认 model_reviewed 状态的结果")
    case_id = document["case_id"]
    _require(isinstance(case_id, str) and bool(case_id.strip()), "case_id 无效")
    case = document["input_case"]
    _require(isinstance(case, dict), "input_case 无效")
    try:
        validate_case(case)
        recomputed = compute_hard_facts(case)
    except (CaseValidationError, FactInputError) as exc:
        raise ModelOutputError(f"input_case 无法复算: {exc}") from exc
    input_sha = document["input_sha256"]
    _require(isinstance(input_sha, str) and len(input_sha) == 64, "input_sha256 无效")
    _require(canonical_digest(case) == input_sha, "input_sha256 与 input_case 不一致")
    hard_facts = document["hard_facts"]
    _require(isinstance(hard_facts, dict), "hard_facts 无效")
    _require(
        isinstance(hard_facts.get("hard_facts_sha256"), str)
        and len(hard_facts["hard_facts_sha256"]) == 64,
        "hard_facts_sha256 无效",
    )
    _require(recomputed == hard_facts, "确认前硬事实与 input_case 不一致")
    sources = document["source_refs"]
    _require(isinstance(sources, list) and bool(sources), "source_refs 无效")
    _require(sources == source_refs(case), "source_refs 与 input_case 不一致")
    for index, source in enumerate(sources):
        _require(
            isinstance(source, dict)
            and isinstance(source.get("name"), str)
            and isinstance(source.get("version"), str),
            f"source_refs[{index}] 无效",
        )

    normalized = validate_model_output(document["model_output"], hard_facts)
    run = document["model_run"]
    _require(isinstance(run, dict), "model_run 无效")
    for key in ("run_id", "model", "host", "request_sha256", "output_sha256", "created_at"):
        _require(key in run, f"model_run 缺少 {key}")
    _require(
        run["output_sha256"] == normalized["output_sha256"],
        "模型输出在确认前被修改",
    )

    narrative = ""
    plan: dict[str, Any] = {}
    if stage == "agent":
        _require(isinstance(document.get("narrative"), str), "agent 复核缺少 narrative")
        _require(isinstance(document.get("plan"), dict), "agent 复核缺少 plan")
        selected = [item["flag_id"] for item in normalized["items"]]
        _require(
            set(document["model_output"]) == {
                "action",
                "summary",
                "items",
                "explanations",
                "narrative",
            },
            "agent 模型输出字段不完整",
        )
        try:
            validate_explanations(document["model_output"], selected, hard_facts)
            derived_narrative = validate_narrative(
                document["model_output"], selected, hard_facts
            )
        except PlanError as exc:
            raise ModelOutputError(str(exc)) from exc
        _require(
            document["narrative"] == derived_narrative,
            "narrative 与模型输出不一致，拒绝保存未经校验的正文",
        )
        plan = document["plan"]
        registry = build_registry(hard_facts, _case_meta(case, hard_facts))
        try:
            validate_plan(plan, registry, selected, hard_facts)
        except PlanError as exc:
            raise ModelOutputError(str(exc)) from exc
        _require(
            run.get("plan_sha256") == plan["plan_sha256"],
            "model_run.plan_sha256 与 plan 不一致",
        )
        _require(run.get("step_count") == plan["step_count"], "model_run.step_count 不一致")
        _require(
            run.get("tool_call_count") == plan["tool_call_count"],
            "model_run.tool_call_count 不一致",
        )
        narrative = derived_narrative
    else:
        _require(
            not document.get("plan") and not document.get("narrative"),
            "base 复核不得携带 plan/narrative",
        )
        _require(
            "narrative" not in document["model_output"]
            and "explanations" not in document["model_output"],
            "base 模型输出不得携带 agent 字段",
        )

    final = {
        "schema_version": "0.3" if stage == "agent" else "0.2",
        "case_id": case_id.strip(),
        "status": "confirmed",
        "stage": stage,
        "artifact_kind": ARTIFACT_KIND,
        "input_sha256": input_sha,
        "input_case": case,
        "source_refs": sources,
        "hard_facts": hard_facts,
        "model_run": run,
        "model_output": document["model_output"],
        "review": normalized,
        "narrative": narrative,
        "plan": plan,
        "capabilities": document.get("capabilities", {}),
        "notice": (
            "本复核单由硬规则和运行时模型共同生成；金额、比率、阈值由规则复算，"
            "模型负责选择、归因和提出复核动作。不构成投资建议、审计结论或买卖评级。"
        ),
    }
    return save_review(final)


def load_document(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ModelOutputError("复核文件根必须是 JSON 对象")
    return data


def artifact_dir() -> Path:
    configured = os.getenv("STATEMENT_AUDIT_ARTIFACT_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.cwd() / "artifacts"


def write_artifacts(document: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_case = "".join(
        ch if ch.isalnum() or ch in "-_" else "_" for ch in document["case_id"]
    )[:80] or "case"
    stem = f"{safe_case}-复核单"
    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"
    json_path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_markdown(document), encoding="utf-8", newline="\n")
    return json_path, md_path


def get_record(case_id: str) -> dict[str, Any] | None:
    return get_by_case(case_id)


def get_record_by_id(record_id: str) -> dict[str, Any] | None:
    return get_by_id(record_id)


__all__ = [
    "ARTIFACT_KIND",
    "CaseValidationError",
    "FactInputError",
    "MODEL_TASK",
    "ModelConfigError",
    "ModelOutputError",
    "ModelTransportError",
    "PlanError",
    "StoreError",
    "artifact_dir",
    "build_draft",
    "canonical_digest",
    "confirm_document",
    "get_record",
    "get_record_by_id",
    "list_recent",
    "load_case",
    "load_document",
    "model_status",
    "run_agent_review",
    "run_model_review",
    "source_refs",
    "validate_case",
    "write_artifacts",
]
