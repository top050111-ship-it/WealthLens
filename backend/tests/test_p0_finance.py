"""A7-A9 use deliberately synthetic limits and ledger values."""
from copy import deepcopy
from datetime import date

from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from app.ledger import Workspace, ledger_summary
from app.tax_rules import IsaAssessment, PensionAssessment, evaluate
from test_hosted import workbook
from test_tax_rules import synthetic_isa, synthetic_pension


@pytest.mark.parametrize('opened,prior,carry,accepted', [
    ('2024-01-01', 0, 1, False),
    ('2024-01-01', 0, 0, True),
    ('2023-12-31', 900, 101, False),
    ('2023-12-31', 900, 100, True),
])
def test_isa_carry_uses_opening_year_and_prior_payments(opened, prior, carry, accepted):
    request = IsaAssessment(kind='isa', as_of=date(2024, 6, 1), opened=date.fromisoformat(opened), variant='standard',
                            paid_current_krw=0, lifetime_paid_krw=prior, eligible_carry_krw=carry, eligible_net_gain_krw=0)
    if accepted:
        assert evaluate(request, [synthetic_isa()])['remaining_contribution_krw'] <= 1000 + carry
    else:
        with pytest.raises(HTTPException) as failure:
            evaluate(request, [synthetic_isa()])
        assert failure.value.status_code == 422


def savings(recorded, principal, included):
    data = deepcopy(workbook())
    data.update(as_of=recorded, journal=[])
    data['assets'] = [dict(data['assets'][2], minor_value=principal, valuation_date=recorded)]
    data['deposits'][0].update(opens='2026-01-01', matures='2026-04-01', annual_rate_bps=0,
                               monthly_contribution_krw=100, opening_contribution_included=included)
    return data


@pytest.mark.parametrize('recorded,principal,included,accepted', [
    ('2025-12-31', 0, False, False),
    ('2026-01-01', 0, False, True),
    ('2026-01-01', 0, True, False),
    ('2026-01-01', 100, True, True),
    ('2026-01-02', 0, True, False),
    ('2026-01-02', 100, True, True),
    ('2026-02-01', 100, True, False),
    ('2026-02-01', 200, True, True),
    ('2026-01-02', 100, False, False),
])
def test_first_savings_installment_boundaries(recorded, principal, included, accepted):
    data = savings(recorded, principal, included)
    if accepted:
        summary = ledger_summary(Workspace.model_validate(data))
        assert summary['deposit_maturities'][0]['gross_krw'] == 300
    else:
        with pytest.raises(ValidationError):
            Workspace.model_validate(data)


def test_credit_only_pension_inputs_do_not_claim_total_remaining_capacity():
    request = PensionAssessment(kind='pension', as_of=date(2024, 6, 1), employment_income_krw=5000,
                                pension_paid_krw=600, other_eligible_pension_paid_krw=300)
    result = evaluate(request, [synthetic_pension()])
    assert result['remaining_contribution_krw'] is None
    assert result['non_credit_pension_paid_krw'] is None and not result['contribution_total_known']
    assert result['eligible_credit_base_krw'] == 900
    full = request.model_copy(update={'non_credit_pension_paid_krw': 800})
    complete = evaluate(full, [synthetic_pension()])
    assert complete['remaining_contribution_krw'] == 100
    assert complete['non_credit_pension_paid_krw'] == 800 and complete['contribution_total_known']
    assert complete['estimated_credit_krw'] == result['estimated_credit_krw']
