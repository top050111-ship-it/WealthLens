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
    assert evaluate(request.model_copy(update={"as_of": date(2025, 1, 1)}), [rule]) == {"status": "needs_rule", "year": 2025}


def test_pension_uses_combined_cap_and_requires_official_source():
    rule = PensionRule(kind="pension", **common, contribution_limit_krw=1800, pension_credit_ceiling_krw=600,
                       combined_credit_ceiling_krw=900, lower_income_threshold_krw=5000,
                       lower_income_credit_bps=1500, regular_credit_bps=1000)
    request = PensionAssessment(kind="pension", as_of=date(2024, 12, 31), employment_income_krw=5000,
                                pension_paid_krw=800, other_eligible_pension_paid_krw=400)
    result = evaluate(request, [rule])
    assert result["remaining_contribution_krw"] == 600
    assert result["eligible_credit_base_krw"] == 900
    assert result["estimated_credit_krw"] == 135
    with pytest.raises(ValidationError, match="공식 정부"):
        PensionRule.model_validate({**rule.model_dump(), "official_source": "https://example.org/source"})
