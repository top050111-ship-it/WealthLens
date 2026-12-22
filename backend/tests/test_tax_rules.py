from datetime import date

import pytest
from pydantic import ValidationError

from app.tax_rules import IsaAssessment, IsaRule, PensionAssessment, PensionRule, evaluate

common = {
    "id": "synthetic-only", "version": "test", "year": 2024,
    "effective_from": date(2024, 1, 1), "effective_to": date(2024, 12, 31),
    "verified_at": date(2024, 1, 1), "official_source": "https://www.law.go.kr/",
    "legal_basis": "합성 단위 테스트 규칙",
}


def test_isa_rule_exact_year_carry_and_term():
    rule = IsaRule(kind="isa", **common, annual_limit_krw=1000, lifetime_limit_krw=2000,
                   standard_exempt_krw=100, reduced_exempt_krw=200, term_years=3, excess_tax_bps=1000)
    request = IsaAssessment(kind="isa", as_of=date(2024, 6, 1), opened=date(2021, 6, 1), variant="standard",
                            paid_current_krw=500, lifetime_paid_krw=1500, eligible_carry_krw=300, eligible_net_gain_krw=400)
    result = evaluate(request, [rule])
    assert result["estimated_tax_krw"] == 30 and result["remaining_contribution_krw"] == 500
    assert result["rule"]["version"] == "test"
    assert evaluate(request.model_copy(update={"as_of": date(2024, 5, 31)}), [rule])["estimated_tax_krw"] is None
    assert evaluate(request.model_copy(update={"as_of": date(2025, 1, 1)}), [rule]) == {"status": "needs_rule", "year": 2025, "reason": "year_unavailable"}


def test_pension_uses_combined_cap_and_requires_official_source():
    rule = PensionRule(kind="pension", **common, contribution_limit_krw=1800, pension_credit_ceiling_krw=600,
                       combined_credit_ceiling_krw=900, lower_income_threshold_krw=5000,
                       lower_income_credit_bps=1500, regular_credit_bps=1000)
    request = PensionAssessment(kind="pension", as_of=date(2024, 12, 31), employment_income_krw=5000,
                                pension_paid_krw=800, other_eligible_pension_paid_krw=400, non_credit_pension_paid_krw=0)
    result = evaluate(request, [rule])
    assert result["remaining_contribution_krw"] == 600
    assert result["eligible_credit_base_krw"] == 900
    assert result["estimated_credit_krw"] == 135
    with pytest.raises(ValidationError, match="공식 정부"):
        PensionRule.model_validate({**rule.model_dump(), "official_source": "https://example.org/source"})


def synthetic_isa(**updates):
    data = dict(kind="isa", **common, annual_limit_krw=1000, lifetime_limit_krw=2000,
                standard_exempt_krw=100, reduced_exempt_krw=200, term_years=3, excess_tax_bps=1000)
    return IsaRule.model_validate(data | updates)


def synthetic_pension(**updates):
    data = dict(kind="pension", **common, contribution_limit_krw=1800, pension_credit_ceiling_krw=600,
                combined_credit_ceiling_krw=900, lower_income_threshold_krw=5000,
                lower_comprehensive_income_threshold_krw=4000, lower_income_credit_bps=1500, regular_credit_bps=1000)
    return PensionRule.model_validate(data | updates)


def test_next_year_preload_and_invalid_rule_isolation(tmp_path, monkeypatch, caplog):
    import json
    from app.tax_rules import read_catalog, available_rules
    current = synthetic_isa().model_dump(mode="json")
    future = synthetic_isa(id="synthetic-future", year=2027, effective_from=date(2027, 1, 1),
                           effective_to=date(2027, 12, 31), verified_at=date(2026, 12, 1)).model_dump(mode="json")
    path = tmp_path / "synthetic-only-catalog.json"
    path.write_text(json.dumps([current, future, {"kind": "isa", "private-invalid": "not-a-rule"}]))
    monkeypatch.setenv("WEALTHLENS_TAX_CATALOG", str(path))
    catalog = read_catalog()
    assert len(catalog["rules"]) == 2 and catalog["rejected"] == 1
    assert "tax_rule_rejected" in caplog.text and "private-invalid" not in caplog.text
    assert 2024 in available_rules(None)["years"]
    request = IsaAssessment(kind="isa", as_of=date(2024, 6, 1), opened=date(2021, 1, 1), variant="standard",
                            paid_current_krw=0, lifetime_paid_krw=0, eligible_carry_krw=0, eligible_net_gain_krw=400)
    assert evaluate(request, catalog["rules"])["estimated_tax_krw"] == 30


@pytest.mark.parametrize("updates", [{"annual_limit_krw": 3000}, {"standard_exempt_krw": 300}])
def test_isa_cross_field_inversions_are_rejected(updates):
    with pytest.raises(ValidationError):
        synthetic_isa(**updates)


@pytest.mark.parametrize("updates", [{"pension_credit_ceiling_krw": 1000}, {"lower_income_credit_bps": 500}])
def test_pension_cross_field_inversions_are_rejected(updates):
    with pytest.raises(ValidationError):
        synthetic_pension(**updates)


def test_excesses_are_returned_and_carry_is_bounded():
    from fastapi import HTTPException
    rule = synthetic_isa()
    request = IsaAssessment(kind="isa", as_of=date(2024, 6, 1), opened=date(2021, 1, 1), variant="standard",
                            paid_current_krw=1200, lifetime_paid_krw=2200, eligible_carry_krw=0, eligible_net_gain_krw=400)
    result = evaluate(request, [rule])
    assert result["limit_exceeded"] and result["excess"] == {"annual_contribution_krw": 200, "lifetime_contribution_krw": 200}
    with pytest.raises(HTTPException) as error:
        evaluate(request.model_copy(update={"eligible_carry_krw": 1001}), [rule])
    assert error.value.status_code == 422
    pension = PensionAssessment(kind="pension", as_of=date(2024, 1, 1), employment_income_krw=1000,
                                pension_paid_krw=1000, other_eligible_pension_paid_krw=1000)
    result = evaluate(pension, [synthetic_pension()])
    assert result["excess"] == {"contribution_krw": 200, "pension_credit_krw": 400, "combined_credit_krw": 700}


def test_comprehensive_income_boundary_and_zero_salary_need_input():
    request = PensionAssessment(kind="pension", as_of=date(2024, 1, 1), income_basis="comprehensive",
                                comprehensive_income_krw=4000, employment_income_krw=0,
                                pension_paid_krw=600, other_eligible_pension_paid_krw=300)
    assert evaluate(request, [synthetic_pension()])["estimated_credit_krw"] == 135
    assert evaluate(request.model_copy(update={"comprehensive_income_krw": 4001}), [synthetic_pension()])["estimated_credit_krw"] == 90
    missing = evaluate(request.model_copy(update={"income_basis": "employment"}), [synthetic_pension()])
    assert missing["income_required"] and missing["estimated_credit_krw"] is None
    assert synthetic_pension().includes_local_income_tax is True


def test_future_verification_and_missing_catalog_reasons(monkeypatch):
    from app.tax_rules import read_catalog
    rule = synthetic_isa(verified_at=date(9999, 1, 1))
    request = IsaAssessment(kind="isa", as_of=date(2024, 6, 1), opened=date(2021, 1, 1), variant="standard",
                            paid_current_krw=0, lifetime_paid_krw=0, eligible_carry_krw=0, eligible_net_gain_krw=0)
    assert evaluate(request, [rule])["reason"] == "future_verification"
    monkeypatch.delenv("WEALTHLENS_TAX_CATALOG", raising=False)
    assert read_catalog()["status"] == "missing_catalog"
    assert evaluate(request, [], "missing_catalog")["reason"] == "missing_catalog"


def test_inactive_future_rule_cannot_disable_active_rule_and_ambiguous_active_rules_are_isolated(tmp_path, monkeypatch):
    import json
    from app.tax_rules import read_catalog
    current = synthetic_isa().model_dump(mode="json")
    future = synthetic_isa(id="synthetic-future-overlap", verified_at=date(9999, 1, 1)).model_dump(mode="json")
    path = tmp_path / "synthetic-overlaps.json"
    path.write_text(json.dumps([future, current]))
    monkeypatch.setenv("WEALTHLENS_TAX_CATALOG", str(path))
    assert read_catalog()["rejected"] == 0
    overlapping = synthetic_isa(id="synthetic-ambiguous").model_dump(mode="json")
    path.write_text(json.dumps([current, overlapping, synthetic_pension().model_dump(mode="json") | {"id": "synthetic-pension"}]))
    result = read_catalog()
    assert result["rejected"] == 2 and [rule.kind for rule in result["rules"]] == ["pension"]


def test_preview_catalog_requires_both_flags_and_is_excluded_from_operator_rules(monkeypatch):
    from pathlib import Path

    from app.tax_rules import assess, available_rules, read_catalog, read_rules
    fixture = Path(__file__).parent / "fixtures" / "synthetic-tax-catalog.json"
    monkeypatch.delenv("WEALTHLENS_TAX_CATALOG", raising=False)
    monkeypatch.setenv("WEALTHLENS_SYNTHETIC_TAX_CATALOG", str(fixture))
    monkeypatch.delenv("WEALTHLENS_TEST_ONLY", raising=False)
    assert available_rules(None)["status"] == "missing_catalog"
    assert available_rules(None)["synthetic"] is False

    monkeypatch.setenv("WEALTHLENS_TEST_ONLY", "1")
    catalog = available_rules(None)
    assert catalog["synthetic"] is True and catalog["years"] == [2024]
    isa = IsaAssessment(kind="isa", as_of=date(2024, 6, 1), opened=date(2021, 6, 1),
                        variant="standard", paid_current_krw=500, lifetime_paid_krw=1500,
                        eligible_carry_krw=300, eligible_net_gain_krw=400)
    result = assess(isa, None, None)
    assert result["synthetic"] is True
    assert result["estimated_tax_krw"] == 30 and result["remaining_contribution_krw"] == 500
    assert result["rule"] == {"id": "synthetic-isa-first-half", "version": "test", "year": 2024}
    assert assess(isa.model_copy(update={"as_of": date(2026, 12, 22)}), None, None) == {
        "status": "needs_rule", "reason": "year_unavailable", "year": 2026, "synthetic": True,
    }
    pension = PensionAssessment(kind="pension", as_of=date(2024, 12, 31),
                                employment_income_krw=5000, pension_paid_krw=800,
                                other_eligible_pension_paid_krw=400, non_credit_pension_paid_krw=0)
    result = assess(pension, None, None)
    assert result["estimated_credit_krw"] == 135 and result["remaining_contribution_krw"] == 600
    assert read_catalog()["status"] == "missing_catalog"
    assert read_rules() == []

    monkeypatch.delenv("WEALTHLENS_SYNTHETIC_TAX_CATALOG")
    assert available_rules(None)["synthetic"] is False


def test_preview_catalog_refuses_rules_without_synthetic_markers(monkeypatch, tmp_path):
    import json
    from fastapi import HTTPException

    from app.tax_rules import available_rules
    p = tmp_path / "catalog.json"
    p.write_text(json.dumps([synthetic_isa(id="non-synthetic", version="production").model_dump(mode="json")]))
    monkeypatch.setenv("WEALTHLENS_TEST_ONLY", "1")
    monkeypatch.setenv("WEALTHLENS_SYNTHETIC_TAX_CATALOG", str(p))
    with pytest.raises(HTTPException) as error:
        available_rules(None)
    assert error.value.status_code == 503
