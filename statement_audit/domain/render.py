"""Markdown export for a confirmed red-flag review."""
from __future__ import annotations

from typing import Any


def render_markdown(record: dict[str, Any]) -> str:
    review = record["review"]
    explanations = {
        item.get("flag_id"): item
        for item in (record.get("model_output") or {}).get("explanations", [])
        if isinstance(item, dict)
    }
    lines = [
        f"# 红旗复核单 · {record['case_id']}",
        "",
        f"- 状态：已确认（`{record['status']}`）",
        f"- 输入 SHA-256：`{record['input_sha256']}`",
        f"- 硬事实 SHA-256：`{record['hard_facts']['hard_facts_sha256']}`",
        f"- 模型：`{record['model_run']['model']}`",
        f"- 模型 run：`{record['model_run']['run_id']}`",
        f"- 模型输出 SHA-256：`{record['model_run']['output_sha256']}`",
        f"- 确认时间：{record['confirmed_at']}",
        "",
        "## 复核摘要",
        "",
        review["summary"],
        "",
        f"共选择 {review['selected_count']} / {review['candidate_count']} 条候选红旗；"
        "未选择项列在文末，供人工决定是否补充。",
        "",
    ]
    narrative = record.get("narrative") or ""
    if narrative:
        lines.extend(["## 处置建议（模型生成，可编辑后使用）", "", narrative, ""])
    lines.extend(["## 按影响排序的复核项", ""])
    for index, item in enumerate(review["items"], start=1):
        lines.extend(
            [
                f"### {index}. [{item['severity']}] {item['title']}（影响 {item['impact']}/5）",
                "",
                f"- 红旗编号：`{item['flag_id']}`",
                f"- 硬事实：{item['metric']['name']} = {item['metric']['value']} "
                f"{item['metric']['unit']}（阈值 {item['metric']['threshold']}）",
                f"- 模型判断：{item['rationale']}",
                f"- 复核动作：{item['action']}",
            ]
        )
        explain = explanations.get(item["flag_id"])
        if explain:
            lines.extend(
                [
                    f"- 为什么这样判断：{explain.get('why', '')}",
                    f"- 尚不确定：{explain.get('uncertainty', '')}",
                ]
            )
        lines.append("- 证据：")
        for evidence in item["evidence"]:
            lines.append(
                f"  - `{evidence['ref']}` {evidence['label']} = {evidence['value']} "
                f"{evidence['unit']}（{evidence['kind']}）"
            )
        lines.append("")
    plan = record.get("plan") or {}
    trace = plan.get("trace") or []
    if trace:
        lines.extend(["## 执行轨迹（模型调用业务工具）", ""])
        for step in trace:
            if step.get("action") == "tool":
                observation = step.get("observation") or {}
                brief = (
                    observation.get("data")
                    if observation.get("ok")
                    else observation.get("error")
                )
                lines.append(
                    f"- 第 {step.get('step')} 步 调用 `{step.get('tool')}`，"
                    f"参数 {step.get('args')}，结果 "
                    f"{'成功' if step.get('ok') else '失败'}："
                    f"{str(brief)[:240]}"
                )
            else:
                lines.append(f"- 第 {step.get('step')} 步 依据工具返回值给出最终复核单。")
        lines.extend(["", f"- 停止原因：{plan.get('stop_reason')}；"
                      f"工具调用 {plan.get('tool_call_count')} 次。", ""])
    if record.get("capabilities"):
        lines.extend(["## 四能力台账", ""])
        labels = {"judge": "判断", "explain": "解释", "generate": "生成", "plan": "规划"}
        for key, label in labels.items():
            entry = record["capabilities"].get(key) or {}
            lines.append(f"- {label}：{entry.get('status', '未登记')}")
        lines.append("")
    if review.get("deferred_flags"):
        lines.extend(
            [
                "## 模型未选择但硬规则命中的候选",
                "",
                ", ".join(f"`{flag}`" for flag in review["deferred_flags"]),
                "",
                "未选择不等于已排除；如人工需要，可要求模型补充说明或修改来源后重跑。",
                "",
            ]
        )
    lines.extend(
        [
            "## 边界",
            "",
            "- 金额、比率、阈值、勾稽关系由硬规则先算；模型只选择、归因和提出复核动作。",
            "- 本结果基于合成或用户提供的授权数据，不构成投资建议、审计结论或买卖评级。",
            "- 未附来源的数据不得直接用于真实财务决策。",
            "",
        ]
    )
    return "\n".join(lines)
