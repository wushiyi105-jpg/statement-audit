"""Registered business tools the runtime model may call during a review plan.

Every tool is read-only over facts that the deterministic engine has already
computed. The model cannot reach storage, the network, or arbitrary code from
here; it can only request one of these named tools with validated arguments.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

TOOL_VERSION = "1.0"
TOOL_STEP_LIMIT = 5
SEVERITY_WEIGHT = {"高": 3, "中": 2, "低": 1}
UNTAGGED = "未标注"


class ToolError(ValueError):
    """Raised inside a tool handler when arguments cannot be served."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args: dict[str, str]
    optional: tuple[str, ...] = ()
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    data: dict[str, Any] | None = None
    error: dict[str, str] | None = None

    def as_dict(self) -> dict[str, Any]:
        if self.ok:
            return {"ok": True, "data": self.data}
        return {"ok": False, "error": self.error}


class ToolRegistry:
    """Name -> handler map with schema checks and read-only guarantees."""

    def __init__(
        self,
        specs: list[ToolSpec],
        handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]],
    ) -> None:
        self._specs = {spec.name: spec for spec in specs}
        self._handlers = handlers

    def catalog(self) -> list[dict[str, Any]]:
        return [
            {
                "tool": spec.name,
                "description": spec.description,
                "args": spec.args,
                "optional": list(spec.optional),
            }
            for spec in self._specs.values()
        ]

    def names(self) -> list[str]:
        return list(self._specs)

    def call(self, name: Any, args: Any) -> ToolResult:
        if not isinstance(name, str) or name not in self._specs:
            return ToolResult(
                ok=False,
                error={
                    "code": "unknown_tool",
                    "message": f"未登记的工具：{name!r}",
                    "available": ",".join(self._specs),
                },
            )
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return ToolResult(
                ok=False,
                error={"code": "invalid_args", "message": "args 必须是 JSON 对象"},
            )
        spec = self._specs[name]
        required = [key for key in spec.args if key not in spec.optional]
        unknown = sorted(set(args) - set(spec.args))
        missing = [key for key in required if key not in args]
        if unknown or missing:
            return ToolResult(
                ok=False,
                error={
                    "code": "invalid_args",
                    "message": f"参数不符：缺少 {missing}，多出 {unknown}",
                },
            )
        for key, value in args.items():
            if not isinstance(value, str) or not value.strip():
                return ToolResult(
                    ok=False,
                    error={"code": "invalid_args", "message": f"{key} 必须是非空字符串"},
                )
        try:
            data = self._handlers[name]({key: value.strip() for key, value in args.items()})
        except ToolError as exc:
            return ToolResult(ok=False, error={"code": "tool_error", "message": str(exc)})
        return ToolResult(ok=True, data=data)


def _candidate(hard_facts: dict[str, Any], flag_id: str) -> dict[str, Any]:
    for item in hard_facts["candidates"]:
        if item["flag_id"] == flag_id:
            return item
    raise ToolError(
        "未找到该红旗候选；可用：" + ",".join(item["flag_id"] for item in hard_facts["candidates"])
    )


def _evidence_rows(hard_facts: dict[str, Any], refs: list[str]) -> list[dict[str, Any]]:
    rows = []
    for ref in refs:
        found = next((item for item in hard_facts["evidence"] if item["ref"] == ref), None)
        if found is None:
            raise ToolError(f"证据 {ref} 无法回溯")
        rows.append(found)
    return rows


def build_registry(hard_facts: dict[str, Any], case_meta: dict[str, Any]) -> ToolRegistry:
    def flag_detail(args: dict[str, Any]) -> dict[str, Any]:
        item = _candidate(hard_facts, args["flag_id"])
        return {
            "flag_id": item["flag_id"],
            "title": item["title"],
            "severity": item["severity"],
            "metric": item["metric"],
            "allowed_evidence_refs": item["evidence_refs"],
            "evidence": _evidence_rows(hard_facts, item["evidence_refs"]),
        }

    def evidence_lookup(args: dict[str, Any]) -> dict[str, Any]:
        item = _candidate(hard_facts, args["flag_id"])
        return {
            "flag_id": item["flag_id"],
            "evidence": _evidence_rows(hard_facts, item["evidence_refs"]),
        }

    def check_result(args: dict[str, Any]) -> dict[str, Any]:
        code = args["code"]
        for check in hard_facts["checks"]:
            if check["code"] == code:
                return {
                    "code": check["code"],
                    "title": check["title"],
                    "observed": check["observed"],
                    "passed": check["passed"],
                    "evidence_refs": check["evidence_refs"],
                }
        raise ToolError(
            "未找到该检查；可用：" + ",".join(item["code"] for item in hard_facts["checks"])
        )

    def case_profile(_: dict[str, Any]) -> dict[str, Any]:
        period = str(case_meta.get("reporting_period", UNTAGGED))
        currency = str(case_meta.get("currency", UNTAGGED))
        missing = [
            label
            for label, value in (("报告期", period), ("币种", currency))
            if value == UNTAGGED or not value.strip()
        ]
        return {
            "case_id": case_meta["case_id"],
            "title": case_meta.get("title", ""),
            "reporting_period": period,
            "currency": currency,
            "source_count": len(hard_facts.get("source_refs", [])),
            "missing_meta": missing,
            "candidate_flags": [item["flag_id"] for item in hard_facts["candidates"]],
            "checks": [item["code"] for item in hard_facts["checks"]],
        }

    def impact_order(_: dict[str, Any]) -> dict[str, Any]:
        ranked = sorted(
            hard_facts["candidates"],
            key=lambda item: (
                -SEVERITY_WEIGHT.get(item["severity"], 0),
                -abs(float(item["metric"]["value"])),
                item["flag_id"],
            ),
        )
        return {
            "basis": "severity_weight,abs(metric),flag_id",
            "order": [
                {
                    "rank": index,
                    "flag_id": item["flag_id"],
                    "severity": item["severity"],
                    "metric": item["metric"],
                }
                for index, item in enumerate(ranked, start=1)
            ],
        }

    specs = [
        ToolSpec(
            "case_profile",
            "读取本案例的报告期、币种、来源数量、资料缺口与候选/检查编号。",
            {},
        ),
        ToolSpec(
            "flag_detail",
            "读取单个红旗候选的指标、阈值、允许引用的证据编号与证据数值。",
            {"flag_id": "红旗编号，来自 case_profile"},
        ),
        ToolSpec(
            "evidence_lookup",
            "只读查询某个红旗候选允许引用的证据行，用于核对引用是否可回溯。",
            {"flag_id": "红旗编号，来自 case_profile"},
        ),
        ToolSpec(
            "check_result",
            "读取某项规则检查的复算口径、观测值与是否通过；数字只能以这里为准。",
            {"code": "检查编号，如 CF001"},
        ),
        ToolSpec(
            "impact_order",
            "读取程序按严重度权重与指标绝对值给出的默认影响排序，供模型对照。",
            {},
        ),
    ]
    handlers = {
        "case_profile": case_profile,
        "flag_detail": flag_detail,
        "evidence_lookup": evidence_lookup,
        "check_result": check_result,
        "impact_order": impact_order,
    }
    return ToolRegistry(specs, handlers)


__all__ = [
    "SEVERITY_WEIGHT",
    "TOOL_STEP_LIMIT",
    "TOOL_VERSION",
    "ToolError",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
    "build_registry",
]
