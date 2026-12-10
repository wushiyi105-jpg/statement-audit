"""Deterministic financial facts and red-flag candidates for statement_audit.

The model may select and explain candidates, but every amount, ratio and
threshold in a formal review comes from this module and is reproducible.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


class FactInputError(ValueError):
    """Raised when the finance facts cannot be interpreted safely."""


LINE_ALIASES: dict[str, tuple[str, ...]] = {
    "revenue": ("营业收入", "营业总收入", "revenue"),
    "cost": ("营业成本", "营业总成本", "cost_of_revenue"),
    "net_profit": ("净利润", "net_profit"),
    "operating_cash_flow": ("经营现金流", "经营活动现金流", "operating_cash_flow"),
    "total_assets": ("总资产", "资产总额", "total_assets"),
    "total_liabilities": ("总负债", "负债总额", "total_liabilities"),
    "total_equity": ("所有者权益", "股东权益", "净资产", "total_equity"),
    "current_assets": ("流动资产", "current_assets"),
    "current_liabilities": ("流动负债", "current_liabilities"),
    "accounts_receivable": ("应收账款", "accounts_receivable"),
    "inventory": ("存货", "inventory"),
}

RATIO_ALIASES: dict[str, tuple[str, ...]] = {
    "gross_margin": ("毛利率", "gross_margin"),
    "net_margin": ("净利率", "net_margin"),
    "current_ratio": ("流动比率", "current_ratio"),
    "debt_ratio": ("资产负债率", "debt_ratio"),
    "receivable_growth": ("应收账款增速", "应收增速", "receivable_growth"),
    "revenue_growth": ("营业收入增速", "营收增速", "revenue_growth"),
    "inventory_growth": ("存货增速", "inventory_growth"),
}


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FactInputError(f"{label} 必须是数值")
    return float(value)


def _line_items(case: dict[str, Any]) -> list[dict[str, Any]]:
    facts = case.get("facts")
    if not isinstance(facts, dict):
        raise FactInputError("facts 必须是对象")
    lines = facts.get("statement_lines")
    if not isinstance(lines, list) or not lines:
        raise FactInputError("facts.statement_lines 必须是非空数组")
    result = []
    for index, item in enumerate(lines):
        if not isinstance(item, dict):
            raise FactInputError(f"statement_lines[{index}] 必须是对象")
        label = item.get("item")
        if not isinstance(label, str) or not label.strip():
            raise FactInputError(f"statement_lines[{index}].item 必须是非空字符串")
        result.append(
            {
                "label": label.strip(),
                "value": _number(item.get("value"), f"statement_lines[{index}].value"),
                "unit": str(item.get("unit") or "").strip(),
            }
        )
    return result


def _ratio_items(case: dict[str, Any]) -> list[dict[str, Any]]:
    facts = case.get("facts")
    ratios = facts.get("ratio_table") if isinstance(facts, dict) else None
    if ratios is None:
        return []
    if not isinstance(ratios, list):
        raise FactInputError("facts.ratio_table 必须是数组")
    result = []
    for index, item in enumerate(ratios):
        if not isinstance(item, dict):
            raise FactInputError(f"ratio_table[{index}] 必须是对象")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise FactInputError(f"ratio_table[{index}].name 必须是非空字符串")
        result.append(
            {
                "label": name.strip(),
                "value": _number(item.get("value"), f"ratio_table[{index}].value"),
                "unit": str(item.get("unit") or "").strip(),
            }
        )
    return result


def _lookup(items: list[dict[str, Any]], aliases: tuple[str, ...]) -> dict[str, Any] | None:
    normalized = {alias.casefold() for alias in aliases}
    for item in items:
        if item["label"].casefold() in normalized:
            return item
    return None


def compute_hard_facts(case: dict[str, Any]) -> dict[str, Any]:
    lines = _line_items(case)
    ratios = _ratio_items(case)
    evidence = []
    for item in lines:
        evidence.append(
            {
                "ref": f"E{len(evidence) + 1}",
                "kind": "statement_line",
                "label": item["label"],
                "value": item["value"],
                "unit": item["unit"],
            }
        )
    for item in ratios:
        evidence.append(
            {
                "ref": f"E{len(evidence) + 1}",
                "kind": "ratio",
                "label": item["label"],
                "value": item["value"],
                "unit": item["unit"],
            }
        )
    by_line = {key: _lookup(lines, aliases) for key, aliases in LINE_ALIASES.items()}
    by_ratio = {key: _lookup(ratios, aliases) for key, aliases in RATIO_ALIASES.items()}

    def ev(label: str) -> str:
        found = next((item for item in evidence if item["label"] == label), None)
        if found is None:
            raise FactInputError(f"缺少证据引用：{label}")
        return found["ref"]

    checks = []
    candidates = []

    def add_check(code: str, title: str, observed: str, passed: bool, refs: list[str]) -> None:
        checks.append(
            {"code": code, "title": title, "observed": observed, "passed": passed,
             "evidence_refs": refs}
        )

    revenue = by_line["revenue"]
    cost = by_line["cost"]
    net_profit = by_line["net_profit"]
    ocf = by_line["operating_cash_flow"]
    assets = by_line["total_assets"]
    liabilities = by_line["total_liabilities"]
    equity = by_line["total_equity"]
    current_assets = by_line["current_assets"]
    current_liabilities = by_line["current_liabilities"]
    gross_margin = by_ratio["gross_margin"]
    current_ratio = by_ratio["current_ratio"]
    debt_ratio = by_ratio["debt_ratio"]
    revenue_growth = by_ratio["revenue_growth"]
    receivable_growth = by_ratio["receivable_growth"]
    inventory_growth = by_ratio["inventory_growth"]

    if ocf and net_profit and net_profit["value"] > 0:
        ratio = ocf["value"] / net_profit["value"]
        passed = ratio >= 0.8
        add_check(
            "CF001",
            "经营现金流对净利润覆盖",
            f"{ocf['label']} / {net_profit['label']} = {ratio:.2f}，阈值 < 0.80",
            passed,
            [ev(ocf["label"]), ev(net_profit["label"])],
        )
        if not passed:
            candidates.append(
                {
                    "flag_id": "CF001",
                    "title": "经营现金流覆盖不足",
                    "severity": "高",
                    "metric": {
                        "name": "经营现金流/净利润",
                        "value": round(ratio, 4),
                        "unit": "ratio",
                        "threshold": "< 0.80",
                    },
                    "evidence_refs": [ev(ocf["label"]), ev(net_profit["label"])],
                }
            )

    if current_assets and current_liabilities and current_liabilities["value"] > 0:
        ratio = current_assets["value"] / current_liabilities["value"]
        passed = ratio >= 1.0
        add_check(
            "LIQ001",
            "流动比率",
            f"{current_assets['label']} / {current_liabilities['label']} = "
            f"{ratio:.2f}，阈值 < 1.00",
            passed,
            [ev(current_assets["label"]), ev(current_liabilities["label"])],
        )
        if not passed:
            candidates.append(
                {
                    "flag_id": "LIQ001",
                    "title": "短期偿债覆盖不足",
                    "severity": "高",
                    "metric": {
                        "name": "流动比率",
                        "value": round(ratio, 4),
                        "unit": "ratio",
                        "threshold": "< 1.00",
                    },
                    "evidence_refs": [
                        ev(current_assets["label"]),
                        ev(current_liabilities["label"]),
                    ],
                }
            )
    elif current_ratio:
        passed = current_ratio["value"] >= 1.0
        add_check(
            "LIQ001",
            "流动比率",
            f"{current_ratio['label']} = {current_ratio['value']:.2f}，阈值 < 1.00",
            passed,
            [ev(current_ratio["label"])],
        )
        if not passed:
            candidates.append(
                {
                    "flag_id": "LIQ001",
                    "title": "短期偿债覆盖不足",
                    "severity": "高",
                    "metric": {
                        "name": "流动比率",
                        "value": round(current_ratio["value"], 4),
                        "unit": "ratio",
                        "threshold": "< 1.00",
                    },
                    "evidence_refs": [ev(current_ratio["label"])],
                }
            )

    if liabilities and assets and assets["value"] > 0:
        ratio = liabilities["value"] / assets["value"]
        passed = ratio <= 0.65
        add_check(
            "LEV001",
            "资产负债率",
            f"{liabilities['label']} / {assets['label']} = {ratio:.2f}，阈值 > 0.65",
            passed,
            [ev(liabilities["label"]), ev(assets["label"])],
        )
        if not passed:
            candidates.append(
                {
                    "flag_id": "LEV001",
                    "title": "杠杆水平偏高",
                    "severity": "中",
                    "metric": {
                        "name": "资产负债率",
                        "value": round(ratio, 4),
                        "unit": "ratio",
                        "threshold": "> 0.65",
                    },
                    "evidence_refs": [ev(liabilities["label"]), ev(assets["label"])],
                }
            )
    elif debt_ratio:
        passed = debt_ratio["value"] <= 0.65
        add_check(
            "LEV001",
            "资产负债率",
            f"{debt_ratio['label']} = {debt_ratio['value']:.2f}，阈值 > 0.65",
            passed,
            [ev(debt_ratio["label"])],
        )
        if not passed:
            candidates.append(
                {
                    "flag_id": "LEV001",
                    "title": "杠杆水平偏高",
                    "severity": "中",
                    "metric": {
                        "name": "资产负债率",
                        "value": round(debt_ratio["value"], 4),
                        "unit": "ratio",
                        "threshold": "> 0.65",
                    },
                    "evidence_refs": [ev(debt_ratio["label"])],
                }
            )

    if assets and liabilities and equity:
        diff = assets["value"] - liabilities["value"] - equity["value"]
        tolerance = max(abs(assets["value"]) * 0.01, 1.0)
        passed = abs(diff) <= tolerance
        add_check(
            "BS001",
            "资产等于负债加权益",
            f"差额 = {diff:.2f}，容差 = {tolerance:.2f}",
            passed,
            [ev(assets["label"]), ev(liabilities["label"]), ev(equity["label"])],
        )
        if not passed:
            candidates.append(
                {
                    "flag_id": "BS001",
                    "title": "三表勾稽关系不平",
                    "severity": "高",
                    "metric": {
                        "name": "资产-负债-权益",
                        "value": round(diff, 2),
                        "unit": "CNY",
                        "threshold": f"绝对值 > {tolerance:.2f}",
                    },
                    "evidence_refs": [
                        ev(assets["label"]),
                        ev(liabilities["label"]),
                        ev(equity["label"]),
                    ],
                }
            )

    if revenue_growth and receivable_growth:
        gap = receivable_growth["value"] - revenue_growth["value"]
        passed = gap <= 0.15
        add_check(
            "AR001",
            "应收增速相对营收增速",
            f"{receivable_growth['label']} - {revenue_growth['label']} = {gap:.2f}，阈值 > 0.15",
            passed,
            [ev(receivable_growth["label"]), ev(revenue_growth["label"])],
        )
        if not passed:
            candidates.append(
                {
                    "flag_id": "AR001",
                    "title": "应收账款扩张快于营收",
                    "severity": "中",
                    "metric": {
                        "name": "应收增速-营收增速",
                        "value": round(gap, 4),
                        "unit": "ratio",
                        "threshold": "> 0.15",
                    },
                    "evidence_refs": [ev(receivable_growth["label"]), ev(revenue_growth["label"])],
                }
            )

    if revenue_growth and inventory_growth:
        gap = inventory_growth["value"] - revenue_growth["value"]
        passed = gap <= 0.10
        add_check(
            "INV001",
            "存货增速相对营收增速",
            f"{inventory_growth['label']} - {revenue_growth['label']} = {gap:.2f}，阈值 > 0.10",
            passed,
            [ev(inventory_growth["label"]), ev(revenue_growth["label"])],
        )
        if not passed:
            candidates.append(
                {
                    "flag_id": "INV001",
                    "title": "存货积压风险",
                    "severity": "中",
                    "metric": {
                        "name": "存货增速-营收增速",
                        "value": round(gap, 4),
                        "unit": "ratio",
                        "threshold": "> 0.10",
                    },
                    "evidence_refs": [ev(inventory_growth["label"]), ev(revenue_growth["label"])],
                }
            )

    if revenue and cost and revenue["value"] > 0:
        computed = (revenue["value"] - cost["value"]) / revenue["value"]
        if gross_margin:
            gap = abs(computed - gross_margin["value"])
            passed = gap <= 0.02
            add_check(
                "GM001",
                "毛利率与三表复算一致",
                f"复算 = {computed:.4f}，披露 = {gross_margin['value']:.4f}，差额 = {gap:.4f}",
                passed,
                [ev(revenue["label"]), ev(cost["label"]), ev(gross_margin["label"])],
            )
            if not passed:
                candidates.append(
                    {
                        "flag_id": "GM001",
                        "title": "披露毛利率与三表复算不一致",
                        "severity": "中",
                        "metric": {
                            "name": "披露毛利率-复算毛利率",
                            "value": round(gross_margin["value"] - computed, 4),
                            "unit": "ratio",
                            "threshold": "绝对差额 > 0.02",
                        },
                        "evidence_refs": [
                            ev(revenue["label"]),
                            ev(cost["label"]),
                            ev(gross_margin["label"]),
                        ],
                    }
                )
        elif computed < 0.20:
            add_check("GM001", "毛利率", f"复算毛利率 = {computed:.4f}，阈值 < 0.20", False,
                      [ev(revenue["label"]), ev(cost["label"])])
            candidates.append(
                {
                    "flag_id": "GM001",
                    "title": "毛利率偏低",
                    "severity": "中",
                    "metric": {
                        "name": "毛利率",
                        "value": round(computed, 4),
                        "unit": "ratio",
                        "threshold": "< 0.20",
                    },
                    "evidence_refs": [ev(revenue["label"]), ev(cost["label"])],
                }
            )

    if not candidates:
        raise FactInputError("硬规则未产生红旗候选，无法执行模型选源任务")

    payload = {
        "case_id": case["case_id"].strip(),
        "reporting_period": str(
            (case.get("facts") or {}).get("reporting_period", "未标注")
        ),
        "currency": str((case.get("facts") or {}).get("currency", "未标注")),
        "evidence": evidence,
        "checks": checks,
        "candidates": candidates,
        "candidate_count": len(candidates),
    }
    payload["hard_facts_sha256"] = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return payload
