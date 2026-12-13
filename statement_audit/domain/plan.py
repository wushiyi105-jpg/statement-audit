"""Four-capability review plan: judge, explain, generate and plan with tools.

The runtime model may only act through the registered, read-only tools in
``tools.py``. Each decision is recorded with its arguments and observation so
that a reviewer can see which tool return drove the next action.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from statement_audit.domain.model import (
    ModelOutputError,
    validate_model_output,
    validate_text_guard,
)
from statement_audit.domain.tools import TOOL_STEP_LIMIT, TOOL_VERSION, ToolRegistry

MAX_STEPS = TOOL_STEP_LIMIT
NARRATIVE_MIN = 200
NARRATIVE_MAX = 1200
EXPLAIN_MIN = 20
EXPLAIN_MAX = 240
UNCERTAINTY_MIN = 8
UNCERTAINTY_MAX = 200
FORBIDDEN_ADVICE = ("买入", "卖出", "增持", "减持", "目标价", "投资建议", "评级")


class PlanError(ModelOutputError):
    """Raised when the plan cannot reach a validated final answer."""


class PlanStepLimitError(PlanError):
    """Raised when the model keeps calling tools instead of concluding."""


def system_prompt(catalog: list[dict[str, Any]]) -> str:
    return (
        "你是财报红旗复核助手，需要完成一次带工具的多步复核。每一轮只输出一个 JSON 对象："
        "要么 {\"action\":\"tool\",\"tool\":名称,\"args\":{...},"
        "\"reason\":\"为什么现在查这一项\"}，"
        "要么 {\"action\":\"final\",\"summary\":...,\"items\":[...],\"explanations\":[...],"
        "\"narrative\":...}。"
        "只能调用这些已登记工具：" + json.dumps(catalog, ensure_ascii=False, sort_keys=True) + "。"
        "开始前先读 case_profile 了解资料缺口，再按需查 flag_detail、check_result 或 impact_order；"
        "工具报错时读取 error 与 available，改用可用编号重试，不得编造编号或数值。"
        "final 中 items 每项含 flag_id、impact(1-5 整数)、rationale、action、evidence_refs，"
        "flag_id 必须来自候选、不得新增，evidence_refs 只能取该候选允许的证据且非空，按影响降序。"
        "explanations 必须与所选 flag_id 一一对应，每项含 why（20-240字，说明为什么这样判断）与"
        "uncertainty（8-200字，说明还缺什么或有什么不确定）。"
        f"narrative 是给财务负责人看的处置建议正文（{NARRATIVE_MIN}-{NARRATIVE_MAX}字），"
        "必须逐条提到所选红旗编号，写明先做什么、谁配合、用什么资料核对、遇到异常怎么办；"
        "只做检查与核实建议，禁止出现买入、卖出、评级、目标价等投资建议措辞。"
        "不要输出 markdown 代码块，不要改写金额、比率、阈值。"
    )


def initial_message(hard_facts: dict[str, Any], case_meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "task": "选择需核实的红旗并关联三表证据，生成按影响排序的风险复核单",
        "case_meta": {
            "case_id": case_meta.get("case_id"),
            "title": case_meta.get("title"),
            "reporting_period": case_meta.get("reporting_period"),
            "currency": case_meta.get("currency"),
            "notice": case_meta.get("notice"),
        },
        "program_facts": {
            "currency": hard_facts.get("currency"),
            "reporting_period": hard_facts.get("reporting_period"),
            "candidate_count": hard_facts.get("candidate_count"),
            "candidates": [
                {
                    "flag_id": item["flag_id"],
                    "title": item["title"],
                    "severity": item["severity"],
                    "metric": item["metric"],
                }
                for item in hard_facts["candidates"]
            ],
            "checks": [
                {"code": item["code"], "title": item["title"], "passed": item["passed"]}
                for item in hard_facts["checks"]
            ],
        },
        "rules": (
            "金额、比率、阈值只能引用程序值；工具返回的编号是唯一可引用集合。"
            "资料缺口写入 narrative 的待补事项，不要假设缺失数据。"
        ),
    }


def _sha(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_explanations(
    output: dict[str, Any],
    selected: list[str],
    hard_facts: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    explanations = output.get("explanations")
    if not isinstance(explanations, list):
        raise PlanError("explanations 必须是数组")
    seen: dict[str, dict[str, str]] = {}
    for index, item in enumerate(explanations):
        if not isinstance(item, dict):
            raise PlanError(f"explanations[{index}] 必须是对象")
        flag_id = item.get("flag_id")
        if flag_id not in selected:
            raise PlanError(f"explanations 含未选择的红旗: {flag_id!r}")
        if flag_id in seen:
            raise PlanError(f"explanations 重复: {flag_id}")
        why = item.get("why")
        uncertainty = item.get("uncertainty")
        if not isinstance(why, str) or not (EXPLAIN_MIN <= len(why.strip()) <= EXPLAIN_MAX):
            raise PlanError(f"{flag_id}.why 必须是 {EXPLAIN_MIN}-{EXPLAIN_MAX} 字")
        if not isinstance(uncertainty, str) or not (
            UNCERTAINTY_MIN <= len(uncertainty.strip()) <= UNCERTAINTY_MAX
        ):
            raise PlanError(f"{flag_id}.uncertainty 必须是 {UNCERTAINTY_MIN}-{UNCERTAINTY_MAX} 字")
        if hard_facts is not None:
            try:
                validate_text_guard(why.strip(), f"{flag_id}.why", hard_facts)
                validate_text_guard(
                    uncertainty.strip(), f"{flag_id}.uncertainty", hard_facts
                )
            except ModelOutputError as exc:
                raise PlanError(str(exc)) from exc
        seen[flag_id] = {"why": why.strip(), "uncertainty": uncertainty.strip()}
    missing = sorted(set(selected) - set(seen))
    if missing:
        raise PlanError("explanations 缺少所选红旗: " + ",".join(missing))
    return [{"flag_id": flag_id, **seen[flag_id]} for flag_id in selected]


def validate_narrative(
    output: dict[str, Any],
    selected: list[str],
    hard_facts: dict[str, Any] | None = None,
) -> str:
    narrative = output.get("narrative")
    if not isinstance(narrative, str):
        raise PlanError("narrative 必须是字符串")
    text = narrative.strip()
    if not (NARRATIVE_MIN <= len(text) <= NARRATIVE_MAX):
        raise PlanError(f"narrative 必须是 {NARRATIVE_MIN}-{NARRATIVE_MAX} 字")
    missing = [flag_id for flag_id in selected if flag_id not in text]
    if missing:
        raise PlanError("narrative 未逐条提到红旗: " + ",".join(missing))
    hits = [word for word in FORBIDDEN_ADVICE if word in text]
    if hits:
        raise PlanError("narrative 含投资建议措辞: " + ",".join(hits))
    if hard_facts is not None:
        try:
            validate_text_guard(text, "narrative", hard_facts)
        except ModelOutputError as exc:
            raise PlanError(str(exc)) from exc
    return text


def run_plan(
    hard_facts: dict[str, Any],
    case_meta: dict[str, Any],
    registry: ToolRegistry,
    chat: Any,
    max_steps: int = MAX_STEPS,
) -> dict[str, Any]:
    messages: list[dict[str, str]] = [
        {"role": "system", "content": system_prompt(registry.catalog())},
        {
            "role": "user",
            "content": json.dumps(initial_message(hard_facts, case_meta), ensure_ascii=False),
        },
    ]
    trace: list[dict[str, Any]] = []
    request_sha = ""
    for step in range(1, max_steps + 1):
        output = chat(messages)
        if not isinstance(output, dict):
            raise PlanError("模型每轮必须输出 JSON 对象")
        request_sha = str(output.pop("_request_sha256", request_sha))
        action = output.get("action")
        if action == "tool":
            tool = output.get("tool")
            args = output.get("args", {})
            result = registry.call(tool, args)
            observation = result.as_dict()
            trace.append(
                {
                    "step": step,
                    "action": "tool",
                    "tool": tool,
                    "args": args,
                    "reason": str(output.get("reason") or "")[:240],
                    "ok": result.ok,
                    "observation": observation,
                    "observation_sha256": _sha(observation),
                }
            )
            messages.append(
                {"role": "assistant", "content": json.dumps(output, ensure_ascii=False)}
            )
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"tool_result step={step}: "
                        + json.dumps(observation, ensure_ascii=False, sort_keys=True)
                        + "；请依据这个返回值决定下一步：继续查证或给 final。"
                    ),
                }
            )
            continue
        if action == "final":
            validated = validate_model_output(output, hard_facts)
            selected = [item["flag_id"] for item in validated["items"]]
            explanations = validate_explanations(output, selected, hard_facts)
            narrative = validate_narrative(output, selected, hard_facts)
            tool_steps = [item for item in trace if item["action"] == "tool"]
            if not tool_steps:
                raise PlanError("final 之前必须先调用至少一次业务工具")
            failed_tools = [item for item in tool_steps if not item["ok"]]
            if failed_tools and not any(item["ok"] for item in tool_steps):
                raise PlanError("工具全部失败时不得直接给 final，请改用 available 编号重试")
            merged = []
            by_flag = {item["flag_id"]: item for item in explanations}
            for item in validated["items"]:
                merged.append({**item, "explanation": by_flag[item["flag_id"]]})
            trace.append(
                {
                    "step": step,
                    "action": "final",
                    "tool": None,
                    "args": {},
                    "reason": "依据工具返回值收敛",
                    "ok": True,
                    "observation": {"selected": selected},
                    "observation_sha256": _sha({"selected": selected}),
                }
            )
            plan = {
                "tool_version": TOOL_VERSION,
                "trace": trace,
                "step_count": len(trace),
                "tool_call_count": len(tool_steps),
                "failed_tool_count": len(failed_tools),
                "stop_reason": "final",
                "max_steps": max_steps,
            }
            plan["plan_sha256"] = _sha(trace)
            return {
                "review": {
                    "summary": validated["summary"],
                    "items": merged,
                    "selected_count": validated["selected_count"],
                    "candidate_count": validated["candidate_count"],
                    "deferred_flags": validated["deferred_flags"],
                    "output_sha256": validated["output_sha256"],
                },
                "narrative": narrative,
                "plan": plan,
                "raw_output": output,
                "request_sha256": request_sha,
            }
        raise PlanError(f"第 {step} 步 action 必须是 tool 或 final，实际 {action!r}")
    raise PlanStepLimitError(f"模型在 {max_steps} 步内未收敛，最后一步仍为工具调用")


def validate_plan(
    plan: Any,
    registry: ToolRegistry,
    selected: list[str],
    hard_facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Replay every recorded tool call and reconcile all plan counters."""
    if not isinstance(plan, dict):
        raise PlanError("plan 必须是对象")
    trace = plan.get("trace")
    if not isinstance(trace, list) or not trace:
        raise PlanError("plan.trace 必须是非空数组")
    _require(plan.get("tool_version") == TOOL_VERSION, "plan.tool_version 与当前工具版本不一致")
    _require(plan.get("max_steps") == TOOL_STEP_LIMIT, "plan.max_steps 与工具步数上限不一致")
    _require(plan.get("stop_reason") == "final", "plan.stop_reason 必须是 final")
    _require(plan.get("step_count") == len(trace), "plan.step_count 与 trace 不一致")
    _require(len(trace) <= TOOL_STEP_LIMIT, "plan.trace 实际步数超过工具步数上限")
    _require(plan.get("plan_sha256") == _sha(trace), "plan 摘要与 trace 不一致")

    tool_steps: list[dict[str, Any]] = []
    final_steps = 0
    for index, step in enumerate(trace, start=1):
        _require(isinstance(step, dict), f"plan.trace[{index - 1}] 必须是对象")
        _require(step.get("step") == index, f"plan.trace 第 {index} 步序号不连续")
        action = step.get("action")
        if action == "tool":
            tool = step.get("tool")
            args = step.get("args", {})
            observation = step.get("observation")
            _require(isinstance(tool, str) and bool(tool), f"第 {index} 步工具名无效")
            if hard_facts is not None:
                reason = step.get("reason", "")
                _require(isinstance(reason, str), f"第 {index} 步 reason 必须是字符串")
                try:
                    validate_text_guard(reason, "plan_reason", hard_facts)
                except ModelOutputError as exc:
                    raise PlanError(str(exc)) from exc
            _require(isinstance(observation, dict), f"第 {index} 步 observation 无效")
            _require(
                step.get("observation_sha256") == _sha(observation),
                f"第 {index} 步 observation_sha256 不一致",
            )
            replayed = registry.call(tool, args)
            expected = replayed.as_dict()
            _require(
                observation == expected,
                f"第 {index} 步工具重放结果与记录不一致",
            )
            _require(step.get("ok") is replayed.ok, f"第 {index} 步 ok 与重放结果不一致")
            tool_steps.append(step)
        elif action == "final":
            final_steps += 1
            _require(index == len(trace), "final 必须是 plan.trace 的最后一步")
            expected_observation = {"selected": selected}
            _require(
                step.get("observation") == expected_observation,
                "final 观测与所选复核项不一致",
            )
            _require(
                step.get("observation_sha256") == _sha(expected_observation),
                "final observation_sha256 不一致",
            )
        else:
            raise PlanError(f"第 {index} 步 action 必须是 tool 或 final")
    _require(final_steps == 1, "plan.trace 必须且只能有一个 final")
    _require(bool(tool_steps), "final 之前必须至少调用一次业务工具")
    successful_steps = [step for step in tool_steps if step.get("ok") is True]
    _require(bool(successful_steps), "plan 必须至少包含一次重放成功的业务工具")
    failed_steps = [step for step in tool_steps if not step.get("ok")]
    _require(
        plan.get("tool_call_count") == len(tool_steps),
        "plan.tool_call_count 与 trace 不一致",
    )
    _require(
        plan.get("failed_tool_count") == len(failed_steps),
        "plan.failed_tool_count 与 trace 不一致",
    )
    return plan


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise PlanError(message)


__all__ = [
    "MAX_STEPS",
    "PlanError",
    "PlanStepLimitError",
    "run_plan",
    "system_prompt",
    "validate_explanations",
    "validate_narrative",
    "validate_plan",
]
