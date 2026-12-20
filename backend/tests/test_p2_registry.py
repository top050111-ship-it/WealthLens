"""Synthetic registry values only; these are not Korean policy rates."""

from copy import deepcopy
from datetime import date
import json
import pytest
from pydantic import ValidationError
from app.tax_rules import RetirementRule, retirement_parameters, read_catalog


def synthetic(**updates):
    return RetirementRule.model_validate(
        dict(
            kind="retirement",
            id="synthetic-national",
            version="test-only",
            year=2026,
            effective_from="2026-01-01",
            effective_to="2026-12-31",
            official_source="https://synthetic.go.kr/test-only",
            legal_basis="Synthetic test, not policy",
            verified_at="2026-01-01",
            policy="national_pension",
            parameters={"synthetic_parameter": 123},
            scope="Synthetic only",
        )
        | updates
    )


def test_year_selection_is_explicit_and_future_is_unknown():
    rule = synthetic()
    before = deepcopy(rule.model_dump())
    assert (
        retirement_parameters("national_pension", 2025, rules=[rule])["status"]
        == "needs_rule"
    )
    assert retirement_parameters("national_pension", 2026, rules=[rule])[
        "parameters"
    ] == {"synthetic_parameter": 123}
    assert (
        retirement_parameters("national_pension", 2027, rules=[rule])["status"]
        == "needs_rule"
    )
    frozen = retirement_parameters(
        "national_pension", 2027, freeze_current=True, rules=[rule]
    )
    assert (
        frozen["basis_year"] == 2026 and frozen["assumption"] == "현행 제도 고정 가정"
    )
    assert rule.model_dump() == before
    assert (
        retirement_parameters(
            "basic_pension",
            2027,
            freeze_current=True,
            rules=[synthetic(policy="basic_pension")],
        )["status"]
        == "needs_rule"
    )
    assert (
        retirement_parameters(
            "national_pension", 2026, rules=[synthetic(verified_at=date(9999, 1, 1))]
        )["status"]
        == "needs_rule"
    )


def test_shared_catalog_accepts_distinct_policy_scopes_and_quarantines_overlap(
    tmp_path, monkeypatch
):
    path = tmp_path / "catalog.json"
    first = synthetic().model_dump(mode="json")
    second = synthetic(id="synthetic-basic", policy="basic_pension").model_dump(
        mode="json"
    )
    path.write_text(json.dumps([first, second]))
    monkeypatch.setenv("WEALTHLENS_TAX_CATALOG", str(path))
    assert len(read_catalog()["rules"]) == 2
    path.write_text(json.dumps([first, second, first | {"id": "ambiguous"}]))
    result = read_catalog()
    assert result["rejected"] == 2 and len(result["rules"]) == 1
    assert retirement_parameters("national_pension", 2026)["status"] == "needs_rule"


def test_parameters_are_bounded_and_official_evidence_is_required():
    for update in (
        {"parameters": {}},
        {"parameters": {"x": -1}},
        {"parameters": {"x": 1.5}},
        {"parameters": {str(i): i for i in range(65)}},
        {"official_source": "https://example.org"},
        {"effective_to": "2027-01-01"},
    ):
        with pytest.raises(ValidationError):
            synthetic(**update)
