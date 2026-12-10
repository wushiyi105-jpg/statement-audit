"""Contract tests for deterministic finance facts in statement_audit."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from statement_audit.domain.analysis import compute_hard_facts
from statement_audit.domain.engine import CaseValidationError, build_draft, canonical_digest

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "examples" / "statement-audit-case.json"


def sample() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def test_sample_is_synthetic_and_complete() -> None:
    case = sample()
    assert case["case_id"] == "statement-audit-synthetic-001"
    assert case["facts"]["synthetic"] is True
    assert case["sources"]


def test_hard_facts_are_reproducible_and_rule_based() -> None:
    first = compute_hard_facts(sample())
    second = compute_hard_facts(sample())
    assert first["hard_facts_sha256"] == second["hard_facts_sha256"]
    flags = {item["flag_id"] for item in first["candidates"]}
    assert flags == {"CF001", "LIQ001", "LEV001", "AR001", "INV001"}
    cash = next(item for item in first["candidates"] if item["flag_id"] == "CF001")
    assert cash["metric"]["value"] == 0.6
    assert cash["metric"]["threshold"] == "< 0.80"
    assert set(cash["evidence_refs"]) == {"E3", "E4"}
    assert all(item["evidence_refs"] for item in first["candidates"])


def test_draft_is_facts_ready_and_not_a_model_result() -> None:
    draft = build_draft(sample())
    assert draft["status"] == "facts_ready"
    assert "model_run" not in draft
    assert "model_output" not in draft
    assert draft["hard_facts"]["candidate_count"] == 5
    assert draft["source_refs"]
    assert len(draft["input_sha256"]) == 64


def test_missing_sources_is_rejected() -> None:
    case = sample()
    case["sources"] = []
    try:
        build_draft(case)
    except CaseValidationError as exc:
        assert "sources" in str(exc)
    else:
        raise AssertionError("empty sources must be rejected")


def test_unbalanced_sheet_produces_hard_flag() -> None:
    case = sample()
    for line in case["facts"]["statement_lines"]:
        if line["item"] == "总资产":
            line["value"] = 2500000
    facts = compute_hard_facts(case)
    balance = next(item for item in facts["candidates"] if item["flag_id"] == "BS001")
    assert balance["metric"]["value"] == 100000.0


def test_digest_is_stable() -> None:
    case = sample()
    assert canonical_digest(case) == canonical_digest(sample())
