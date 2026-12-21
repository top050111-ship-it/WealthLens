"""Synthetic rules exercise algorithms, never activate Korean operational rates."""

import numpy as np
from app.simulation_engine import run_cells
from app.simulation_tax import TaxBook
from test_p4_cells import plan, cell


def rule(kind, year=2024, **fields):
    return (
        dict(
            id="synthetic-" + kind,
            version="synthetic-v1",
            kind=kind,
            year=year,
            effective_from=f"{year}-01-01",
            effective_to=f"{year}-12-31",
            official_source="https://www.nts.go.kr/",
            legal_basis="Synthetic algorithm test only",
            verified_at="2024-01-01",
        )
        | fields
    )


def investment(asset="global_equity", year=2024):
    return rule(
        "investment",
        year,
        wrapper_type="general",
        asset_class=asset,
        income_tax_bps=1000,
        realized_gain_tax_bps=2000,
    )


def policy(name, parameters, year=2024):
    return rule(
        "retirement",
        year,
        policy=name,
        parameters=parameters,
        scope="Synthetic unit-test parameters only",
    )


def isa(year=2024):
    return rule(
        "isa",
        year,
        annual_limit_krw=300,
        lifetime_limit_krw=1000,
        term_years=3,
        standard_exempt_krw=100,
        reduced_exempt_krw=200,
        excess_tax_bps=1000,
    )


def tax_plan(rules, **changes):
    return plan(
        engine_version=4,
        tax={
            "rule_snapshot": rules,
            "health": {"enabled": False},
            "cap_private_threshold": False,
            "private_tax_choice": "separate",
        },
        **changes,
    )


def test_foreign_gain_exemption_resets_each_year_and_cash_pays_tax():
    rules = []
    for year in (2024, 2025):
        rules += [
            investment(year=year),
            policy(
                "financial_income", {"foreign_equity_annual_exemption_krw": 100}, year
            ),
        ]
    p = tax_plan(
        rules,
        months=24,
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "stock",
                asset_class="global_equity",
                initial_krw=1000,
                cost_basis_krw=500,
            ),
        ],
        events=[
            {"month": 1, "cell_id": "stock", "kind": "sale", "fraction_bps": 5000},
            {"month": 13, "cell_id": "stock", "kind": "sale", "fraction_bps": 10000},
        ],
    )
    r = run_cells(p)
    assert [row["tax_krw"]["p50"] for row in r["annual_settlement"]] == [30, 30]
    assert r["cumulative_tax_krw"]["p50"] == 60
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 940
    assert r["tax_status"] == "estimated" and not r["pretax"]


def test_isa_exemption_is_lifetime_once_not_annual_again():
    p = tax_plan(
        [
            isa(),
            isa(2025),
            policy("isa_transfer", {"withdrawal_gain_recognition_bps": 10000}),
            policy("isa_transfer", {"withdrawal_gain_recognition_bps": 10000}, 2025),
        ],
        months=24,
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "isa",
                wrapper="isa",
                account_id="isa",
                initial_krw=1000,
                cost_basis_krw=500,
                isa_exemption_used_krw=0,
            ),
        ],
        events=[
            {"month": 1, "cell_id": "isa", "kind": "sale", "fraction_bps": 5000},
            {"month": 13, "cell_id": "isa", "kind": "sale"},
        ],
    )
    r = run_cells(p)
    assert [row["tax_krw"]["p50"] for row in r["annual_settlement"]] == [15, 25]
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 960


def pension_cell(balance=1000):
    return cell(
        "pension",
        wrapper="pension",
        account_id="pension",
        initial_krw=balance,
        cost_basis_krw=balance,
        owner_birth_year=1964,
        receipt_start_year=2024,
        contribution_basis={
            "credited_principal_krw": balance,
            "uncredited_principal_krw": 0,
            "retirement_principal_krw": 0,
            "estimated_gains_krw": 0,
        },
    )


def pension_rules():
    return [
        policy(
            "personal_pension",
            {
                "private_income_threshold_krw": 500,
                "minimum_start_age": 40,
                "limit_denominator_base": 1,
                "limit_multiplier_bps": 10000,
                "tax_rate_age_le_120_bps": 1000,
                "private_excess_separate_tax_bps": 2000,
            },
        )
    ]


def test_private_threshold_switches_rate_and_tax_payment_sale_is_reassessed():
    p = tax_plan(
        pension_rules(),
        cells=[cell(initial_krw=0, cost_basis_krw=0), pension_cell()],
        events=[{"month": 1, "cell_id": "pension", "kind": "sale", "amount_krw": 600}],
    )
    r = run_cells(p)
    assert r["cumulative_tax_krw"]["p50"] == 120
    crossing = r["annual_settlement"][0]["crossings"][0]
    assert crossing["kind"] == "private_pension" and crossing["excess_p50_krw"] == 100
    p = tax_plan(
        pension_rules(),
        cells=[cell(initial_krw=0, cost_basis_krw=0), pension_cell()],
        flows=[{"month": 1, "essential_krw": 600}],
    )
    r = run_cells(p)
    assert r["cumulative_tax_krw"]["p50"] == 150
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 250
    assert r["fully_funded_paths"] == 1000


def test_unpaid_tax_and_missing_basis_never_claim_aftertax_certainty():
    p = tax_plan(
        pension_rules(),
        cells=[cell(initial_krw=0, cost_basis_krw=0), pension_cell(600)],
        flows=[{"month": 1, "essential_krw": 600}],
    )
    r = run_cells(p)
    assert r["unpaid_tax_health_krw"]["p50"] == 120 and r["fully_funded_paths"] == 0
    p = tax_plan(
        [
            investment(),
            policy("financial_income", {"foreign_equity_annual_exemption_krw": 100}),
        ],
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell("stock", asset_class="global_equity", cost_basis_krw=None),
        ],
        events=[{"month": 1, "cell_id": "stock", "kind": "sale"}],
    )
    r = run_cells(p)
    assert r["pretax"] and r["tax_status"] == "needs_rule"
    assert r["annual_settlement"][0]["tax_krw"] is None


def health_rule():
    return policy(
        "health_insurance",
        {
            "dependent_income_threshold_krw": 1000,
            "dependent_property_low_krw": 100,
            "dependent_property_high_krw": 200,
            "dependent_middle_income_threshold_krw": 500,
            "regional_income_rate_bps": 1000,
            "property_point_value_milli_krw": 1000,
            "minimum_monthly_krw": 10,
            "longterm_care_rate_bps": 1000,
            "voluntary_max_months": 3,
            "private_pension_inclusion_bps": 0,
            "registered_business_income_max_krw": 0,
            "unregistered_business_income_max_krw": 100,
        },
    )


def test_health_boundaries_business_and_voluntary_duration():
    for income, property_base, business, registered, expected in [
        (1000, 100, 0, False, 0),
        (1001, 100, 0, False, 132),
        (501, 150, 0, False, 132),
        (0, 201, 0, False, 132),
        (0, 100, 1, True, 132),
    ]:
        p = plan(
            engine_version=4,
            tax={
                "rule_snapshot": [health_rule()],
                "health": {
                    "current_membership": "employee",
                    "after_retirement": "dependent",
                    "retirement_month": 1,
                    "property_tax_base_krw": property_base,
                    "property_points": 0,
                    "business_income_krw": business,
                    "business_registered": registered,
                },
            },
        )
        b = TaxBook(p)
        b.entry(2024)["months"] = set(range(1, 13))
        costs, meta = b.health(2024, np.full(1000, income), np.zeros(1000))
        assert costs[0] == expected
        assert meta["dependent_eligible_paths"] == (1000 if expected == 0 else 0)
    p.tax.health.after_retirement = "voluntary"
    p.tax.health.voluntary_monthly_premium_krw = 5
    b = TaxBook(p)
    b.entry(2024)["months"] = set(range(1, 13))
    assert b.health(2024, np.zeros(1000), np.zeros(1000))[0][0] == 114


def test_unknown_operational_rules_stay_needs_rule_and_snapshots_are_not_read_live():
    p = plan(engine_version=4)
    r = run_cells(p)
    assert r["pretax"] and r["tax_status"] == "needs_rule"
    assert r["annual_settlement"][0]["health"]["status"] == "needs_rule"
    assert r["liquidation_after_tax_krw"] is None


def test_gross_sale_can_consume_asset_when_sale_cost_is_all_proceeds():
    p = tax_plan(
        [],
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "asset",
                asset_class="real_estate_primary",
                primary_home=True,
                sale_cost_bps=10000,
            ),
        ],
        events=[{"month": 1, "cell_id": "asset", "kind": "sale"}],
    )
    r = run_cells(p)
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 0
    assert r["totals"]["fees"]["p50"] == 1000


def test_foreign_allowance_is_individual_not_a_shared_household_deduction():
    rules = [
        investment(),
        policy("financial_income", {"foreign_equity_annual_exemption_krw": 100}),
    ]
    p = tax_plan(
        rules,
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "one",
                asset_class="global_equity",
                account_id="one",
                person="self",
                initial_krw=200,
                cost_basis_krw=100,
            ),
            cell(
                "two",
                asset_class="global_equity",
                account_id="two",
                person="spouse",
                initial_krw=200,
                cost_basis_krw=100,
            ),
        ],
        events=[
            {"month": 1, "cell_id": "one", "kind": "sale"},
            {"month": 1, "cell_id": "two", "kind": "sale"},
        ],
    )
    r = run_cells(p)
    assert r["cumulative_tax_krw"]["p50"] == 0
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 400


def test_funding_failure_does_not_consume_contribution_cap_and_refund_is_recorded():
    pr = rule(
        "pension",
        contribution_limit_krw=100,
        pension_credit_ceiling_krw=100,
        combined_credit_ceiling_krw=100,
        lower_income_threshold_krw=1000,
        lower_income_credit_bps=1000,
        regular_credit_bps=1000,
    )
    p = tax_plan(
        [pr],
        cells=[cell(initial_krw=0, cost_basis_krw=0), pension_cell(0)],
        flows=[
            {"month": 1, "contributions": {"pension": 100}},
            {"month": 2, "income_krw": 100, "contributions": {"pension": 100}},
        ],
    )
    r = run_cells(p)
    assert r["totals"]["contributions"]["p50"] == 100
    assert r["distribution"][-1]["pension_median_krw"] == 100
    p = tax_plan(
        [
            pr,
            investment("cash"),
            policy("financial_income", {"financial_income_threshold_krw": 1000}),
        ],
        cells=[
            cell(initial_krw=1000, cost_basis_krw=1000, income_yield_bps=1200),
            pension_cell(0),
        ],
        flows=[{"month": 12, "contributions": {"pension": 100}}],
    )
    p.cells[1].contribution_credit_bps = 10000
    p.tax.credit_enabled = True
    r = run_cells(p)
    assert r["cumulative_credit_krw"]["p50"] > 0
    paid = r["annual_settlement"][0]["paid_tax_krw"]["p50"]
    assert r["cumulative_tax_krw"]["p50"] == paid
    assert r["distribution"][-1]["pension_median_krw"] == 100


def test_client_cannot_supply_its_own_verified_rule_snapshot(hosted_database):
    from test_hosted import activate, WRITE

    a = activate(hosted_database, "tax-snapshot@example.org")
    p = tax_plan([investment()])
    saved = a.post("/api/v1/forecasts", headers=WRITE, json=p.model_dump(mode="json"))
    assert saved.status_code == 202, saved.text
    assert saved.json()["input"]["tax"]["rule_snapshot"] == []


def test_partial_year_requires_ytd_confirmation_and_uses_prior_tax_history():
    p = tax_plan(
        [
            investment(),
            policy("financial_income", {"foreign_equity_annual_exemption_krw": 100}),
        ],
        as_of="2024-07-01",
        months=6,
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "stock",
                asset_class="global_equity",
                initial_krw=200,
                cost_basis_krw=100,
            ),
        ],
        events=[{"month": 1, "cell_id": "stock", "kind": "sale"}],
    )
    r = run_cells(p)
    assert (
        r["pretax"]
        and "prior_year_to_date_missing" in r["annual_settlement"][0]["unknown"]
    )
    p.tax.prior_ytd_confirmed = True
    p.tax.prior_gains_by_cell = {"stock": 100}
    r = run_cells(p)
    assert r["annual_settlement"][0]["tax_krw"]["p50"] == 20


def test_net_return_fee_flag_avoids_double_deduction_and_new_engine_is_reproducible():
    p = tax_plan(
        [],
        cells=[cell(initial_krw=1000, annual_fee_bps=1200)],
        returns_include_fees=True,
    )
    r = run_cells(p)
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 1000
    assert run_cells(p) == r
    p.returns_include_fees = False
    assert run_cells(p)["distribution"][-1]["net_worth_nominal"]["p50"] < 1000


def test_tax_engine_performance_includes_book_and_pretax_counterfactual():
    from time import monotonic
    from app.simulation_model import MAX_CELL_WORK_V4

    markets = [
        {"key": str(i), "annual_return_bps": 500, "annual_volatility_bps": 2000}
        for i in range(12)
    ]
    cells = [cell()] + [
        cell(str(i), asset_class="global_equity", exposures={str(i % 12): 10000})
        for i in range(23)
    ]
    months = MAX_CELL_WORK_V4 // (1000 * (24 * 4 + 144) * 2)
    p = tax_plan(
        [],
        months=months,
        markets=markets,
        cells=cells,
        correlations_bps=[
            [10000 if i == j else 0 for j in range(12)] for i in range(12)
        ],
    )
    start = monotonic()
    r = run_cells(p)
    elapsed = monotonic() - start
    assert elapsed < 15
    assert len(r["pretax_distribution"]) == len(r["distribution"])
    print(
        "P4 tax/book/counterfactual 12markets/24cells/1000paths/",
        months,
        "months, seconds",
        round(elapsed, 3),
    )


def test_p3_buffer_goal_is_reserved_once_and_catches_future_cash_inflows():
    p = plan(
        engine_version=4,
        tax={"enabled": False},
        buffer_target_krw=500,
        cells=[cell("cash", initial_krw=1000), cell("cash2", initial_krw=1000)],
        flows=[{"month": 1, "essential_krw": 1600}],
    )
    r = run_cells(p)
    assert r["shortfalls"][0]["p50"] == 100
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 500
    assert r["distribution"][-1]["spendable_nominal"]["p50"] == 0
    p = plan(
        engine_version=4,
        tax={"enabled": False},
        buffer_target_krw=500,
        cells=[cell(initial_krw=0, cost_basis_krw=0)],
        flows=[{"month": 1, "income_krw": 1000, "essential_krw": 600}],
    )
    assert run_cells(p)["shortfalls"][0]["p50"] == 100


def test_review_foreign_losses_offset_other_cells_of_same_taxpayer():
    p = tax_plan(
        [
            investment(),
            policy("financial_income", {"foreign_equity_annual_exemption_krw": 100}),
        ],
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "gain",
                asset_class="global_equity",
                initial_krw=1000,
                cost_basis_krw=500,
            ),
            cell(
                "loss", asset_class="global_equity", initial_krw=100, cost_basis_krw=500
            ),
        ],
        events=[
            {"month": 1, "cell_id": "gain", "kind": "sale"},
            {"month": 1, "cell_id": "loss", "kind": "sale"},
        ],
    )
    r = run_cells(p)
    assert r["cumulative_tax_krw"]["p50"] == 0
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 1100


def test_review_isa_internal_trades_preserve_original_tax_basis():
    rules = [
        isa(),
        isa(2025),
        policy("isa_transfer", {"withdrawal_gain_recognition_bps": 10000}),
        policy("isa_transfer", {"withdrawal_gain_recognition_bps": 10000}, 2025),
    ]
    p = tax_plan(
        rules,
        months=24,
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "isa-one",
                wrapper="isa",
                account_id="isa",
                initial_krw=1000,
                cost_basis_krw=500,
                target_weight_bps=0,
                isa_exemption_used_krw=0,
            ),
            cell(
                "isa-two",
                wrapper="isa",
                account_id="isa",
                initial_krw=0,
                cost_basis_krw=0,
                target_weight_bps=10000,
                isa_exemption_used_krw=0,
            ),
        ],
        rebalance="annual_full",
        events=[{"month": 13, "cell_id": "isa-two", "kind": "sale"}],
    )
    r = run_cells(p)
    assert r["cumulative_tax_krw"]["p50"] == 40
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 960


def test_review_partial_tax_sale_reassesses_and_does_not_stop_other_paths():
    p = tax_plan(
        pension_rules(),
        cells=[cell(initial_krw=0, cost_basis_krw=0), pension_cell(650)],
        flows=[{"month": 1, "essential_krw": 600}],
    )
    assert run_cells(p)["unpaid_tax_health_krw"]["p50"] == 80
    p = tax_plan(
        pension_rules(), cells=[cell(initial_krw=0, cost_basis_krw=0), pension_cell()]
    )
    b = TaxBook(p)
    b.plan_cash = 0
    b.opening(1, np.array([[0.0, 1000.0]] * 1000))
    b.sale(1, np.full(1000, 600.0), np.zeros(1000), np.zeros(1000), 1)
    capacity = np.concatenate([np.full(500, 50.0), np.full(500, 200.0)])

    def pay(request, month, track):
        amount = np.minimum(request, capacity)
        capacity[:] -= amount
        b.sale(1, amount, np.zeros(1000), np.zeros(1000), month)
        return request - amount

    from app.simulation_engine import quantiles

    b.finish(2024, np.zeros((1000, 2)), pay, 12, quantiles)
    assert np.all(b.cumulative_unpaid[:500] == 80)
    assert np.all(b.cumulative_unpaid[500:] == 0)


def complete_health():
    return {
        "enabled": True,
        "current_membership": "employee",
        "after_retirement": "regional",
        "retirement_month": 1,
        "property_tax_base_krw": 0,
        "property_points": 0,
        "business_income_krw": 0,
        "business_registered": False,
    }


def test_review_insurance_covers_months_without_flow_records():
    p = tax_plan([health_rule()], cells=[cell(initial_krw=1000)])
    p.tax.health = p.tax.health.model_validate(complete_health())
    sparse = run_cells(p)
    from app.simulation_model import MonthlyFlow

    p.flows = [MonthlyFlow(month=m) for m in range(1, 13)]
    full = run_cells(p)
    assert sparse["cumulative_health_krw"]["p50"] == 132
    assert sparse["cumulative_health_krw"] == full["cumulative_health_krw"]


def test_review_partial_start_does_not_disable_later_annual_limits():
    def pr(year):
        return rule(
            "pension",
            year,
            contribution_limit_krw=100,
            pension_credit_ceiling_krw=100,
            combined_credit_ceiling_krw=100,
            lower_income_threshold_krw=1000,
            lower_income_credit_bps=1000,
            regular_credit_bps=1000,
        )

    p = tax_plan(
        [pr(2024), pr(2025)],
        as_of="2024-07-01",
        months=18,
        cells=[cell(initial_krw=10000, cost_basis_krw=10000), pension_cell(0)],
        flows=[{"month": m, "contributions": {"pension": 100}} for m in range(1, 19)],
    )
    assert run_cells(p)["totals"]["contributions"]["p50"] == 700


def test_review_unclassified_external_income_is_not_treated_as_tax_free():
    p = tax_plan([health_rule()], flows=[{"month": 1, "income_krw": 1000}])
    p.tax.health = p.tax.health.model_validate(complete_health())
    r = run_cells(p)
    assert r["pretax"] and r["annual_settlement"][0]["health_krw"] is None
    assert any(
        "income_components_incomplete" in reason
        for reason in r["annual_settlement"][0]["unknown"]
    )


def test_external_limit_excess_remains_cash_and_accounts_do_not_rebalance_between_people():
    p = tax_plan(
        [isa()],
        contribution_funding="external",
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "isa",
                wrapper="isa",
                account_id="isa",
                initial_krw=0,
                cost_basis_krw=0,
                lifetime_contributed_krw=0,
            ),
        ],
        flows=[{"month": 1, "contributions": {"isa": 500}}],
    )
    r = run_cells(p)
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 500
    assert r["distribution"][-1]["spendable_nominal"]["p50"] == 500
    assert r["contribution_limit_excess"][0]["excess_krw"]["p50"] == 200

    p = tax_plan(
        [],
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "own",
                asset_class="global_equity",
                account_id="own",
                initial_krw=1000,
                cost_basis_krw=500,
                target_weight_bps=10000,
            ),
            cell(
                "spouse",
                account_id="spouse",
                person="spouse",
                initial_krw=0,
                cost_basis_krw=0,
                target_weight_bps=10000,
            ),
        ],
        rebalance="annual_full",
    )
    assert run_cells(p)["totals"]["realized_gains"]["p50"] == 0
