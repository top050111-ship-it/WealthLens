import json
from copy import deepcopy
from pathlib import Path
from uuid import uuid4
import pytest
from fastapi import HTTPException
from app.simulation_model import CellForecast
from app.simulation_engine import run_cells
from app.simulation_variants import Variant, variant_plan
from app.simulation_compile import CompileRequest, compile_plan
from app.ledger_v2 import WorkspaceV2
from test_p4_cells import plan, cell
from test_p3_spending import household, spending
from test_hosted import activate, WRITE
from app.forecast_jobs import run_next


def report_plan(**changes):
    return plan(engine_version=5, tax={"enabled": False}, **changes)


def test_engine4_golden_is_preserved_and_base5_uses_same_market_paths():
    fixture = json.loads(
        (Path(__file__).parent / "fixtures/p4-engine4-golden.json").read_text()
    )
    p = CellForecast.model_validate(fixture["input"])
    r = run_cells(p)
    assert r == fixture["result"]
    p.engine_version = 5
    new = run_cells(p)
    assert new["distribution"] == r["distribution"]
    assert new["fully_funded_paths"] == r["fully_funded_paths"]


def test_shortfall_age_amount_and_component_attribution_are_separate_from_probability():
    p = report_plan(
        cells=[cell(initial_krw=500, cost_basis_krw=500)],
        flows=[
            {
                "month": 1,
                "essential_krw": 700,
                "discretionary_krw": 300,
                "spending_components": {
                    "care": 200,
                    "events": 100,
                    "living_essential": 400,
                },
            }
        ],
        provenance={
            "assumption_version": "synthetic",
            "source_snapshot": {
                "household": {
                    "self_person": {
                        "birth_year": 1964,
                        "retirement_age": 60,
                        "end_age": 95,
                    }
                }
            },
        },
    )
    r = run_cells(p)
    d = r["diagnostics"]
    row = d["shortfall_by_year"][0]
    assert row["self_age"] == 60 and row["affected_krw"]["p50"] == 500
    assert row["components_krw"]["care"]["p50"] == 100
    assert row["components_krw"]["events"]["p50"] == 50
    assert row["components_krw"]["living_or_other"]["p50"] == 350
    assert d["shortfall_probability"] == 1 and d["spendable_zero_probability"] == 1
    assert d["worst_sample_paths"][0]["shortfall_krw"] == 500
    assert d["historical_replay"]["status"] == "input_data_required"


def test_zero_terminal_balance_can_fund_spending_without_a_shortfall():
    r = run_cells(
        report_plan(
            cells=[cell(initial_krw=100, cost_basis_krw=100)],
            flows=[{"month": 12, "essential_krw": 100}],
        )
    )
    assert r["fully_funded_paths"] == 1000
    assert r["diagnostics"]["shortfall_probability"] == 0
    assert r["diagnostics"]["spendable_zero_probability"] == 1


def test_guardrail_only_reduces_discretionary_spending_under_market_drawdown():
    p = report_plan(
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "risk",
                asset_class="global_equity",
                initial_krw=100000,
                cost_basis_krw=100000,
                exposures={"risk": 10000},
            ),
        ],
        markets=[
            {"key": "risk", "annual_return_bps": -9000, "annual_volatility_bps": 0}
        ],
        correlations_bps=[[10000]],
        flows=[
            {"month": m, "essential_krw": 100, "discretionary_krw": 100}
            for m in range(1, 13)
        ],
    )
    base = run_cells(p)
    p.guardrail.enabled = True
    p.guardrail.drawdown_bps = 1000
    changed = run_cells(p)
    assert changed["diagnostics"]["guardrail"]["saved_krw"]["p50"] == 120
    assert (
        base["totals"]["spending"]["p50"] - changed["totals"]["spending"]["p50"] == 120
    )
    assert len(changed["diagnostics"]["guardrail"]["events"]) == 12


def test_stress_is_parallel_reproducible_and_correlation_stays_psd():
    p = report_plan(
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell("one", asset_class="global_equity", exposures={"one": 10000}),
            cell("two", asset_class="kr_bond", exposures={"two": 10000}),
        ],
        markets=[
            {"key": key, "annual_return_bps": 500, "annual_volatility_bps": 2000}
            for key in ("one", "two")
        ],
        correlations_bps=[[10000, 0], [0, 10000]],
    )
    original = p.model_dump()
    base = run_cells(p)
    crisis = variant_plan(p, Variant(change="crisis_correlation"))
    r = run_cells(crisis)
    assert r["diagnostics"]["stress"]["max_correlation_change"] > 0.5
    assert p.model_dump() == original
    student = variant_plan(p, Variant(change="student_t"))
    student.stress.clip_sigma = 3
    r = run_cells(student)
    assert r == run_cells(student)
    assert r["diagnostics"]["stress"]["clipped_innovations"] > 0
    assert r["distribution"] != base["distribution"]


def source_plan():
    account = str(uuid4())
    book = WorkspaceV2.model_validate(
        {
            "version": 2,
            "as_of": "2024-01-01",
            "accounts": [
                {
                    "id": account,
                    "name": "합성",
                    "institution": "합성",
                    "type": "general",
                    "wrapper_type": "general",
                    "opened": "2020-01-01",
                }
            ],
            "assets": [
                {
                    "id": str(uuid4()),
                    "name": "합성 현금",
                    "account_id": account,
                    "type": "cash",
                    "asset_class": "cash",
                    "currency": "KRW",
                    "minor_value": 100000,
                    "valuation_date": "2024-01-01",
                    "classification_confidence": "confirmed",
                    "cost_basis_krw": 100000,
                    "income_yield_bps": 0,
                    "annual_fee_bps": 0,
                }
            ],
        }
    )
    h = household()
    h.spouse = None
    from app.income_plan import IncomeStream

    h.streams = [
        IncomeStream(
            id=uuid4(),
            kind="national",
            eligibility="expected",
            monthly_krw=1000,
            start_age=65,
            indexed=True,
        )
    ]
    request = CompileRequest(
        ledger_revision=uuid4(),
        income_revision=uuid4(),
        spending_revision=uuid4(),
        paths=1000,
        account_contributions={account: 1000},
        tax={"enabled": False},
    )
    return compile_plan(
        request,
        book,
        h,
        spending(
            living={
                "shape": "flat",
                "monthly_total_krw": 1000,
                "monthly_essential_krw": 700,
            }
        ),
    )


def test_variants_chain_without_losing_previous_overlays_and_original_stays_immutable():
    p = source_plan()
    original = deepcopy(p.model_dump())
    first = variant_plan(p, Variant(change="return", value=100))
    second = variant_plan(first, Variant(change="inflation", value=50))
    assert second.inflation_bps == p.inflation_bps + 50
    assert second.markets[0].annual_return_bps == first.markets[0].annual_return_bps
    assert second.flows[12].essential_krw > p.flows[12].essential_krw
    life = variant_plan(second, Variant(change="end_age", value=100))
    assert life.months > second.months and life.inflation_bps == second.inflation_bps
    assert p.model_dump() == original
    changed = variant_plan(p, Variant(change="national_benefit", value=-1000))
    assert sum(f.income_krw for f in changed.flows) < sum(f.income_krw for f in p.flows)
    manual = p.model_copy(deep=True)
    manual.cells[-1].initial_krw += 1
    with pytest.raises(HTTPException):
        variant_plan(manual, Variant(change="inflation", value=50))
    manual = p.model_copy(deep=True)
    manual.initial_debt_krw += 100
    with pytest.raises(HTTPException):
        variant_plan(manual, Variant(change="end_age", value=100))


def test_owner_variant_uses_frozen_rules_and_rejects_idor(hosted_database):
    a = activate(hosted_database, "report-a@example.org")
    b = activate(hosted_database, "report-b@example.org")
    p = report_plan()
    job = a.post(
        "/api/v1/forecasts", headers=WRITE, json=p.model_dump(mode="json")
    ).json()
    response = b.post(
        "/api/v1/simulation/jobs/" + job["id"] + "/variant",
        headers=WRITE,
        json={"change": "return", "value": 100},
    )
    assert response.status_code == 404
    response = a.post(
        "/api/v1/simulation/jobs/" + job["id"] + "/variant",
        headers=WRITE,
        json={"change": "clone"},
    )
    assert response.status_code == 202, response.text
    assert (
        response.json()["input"]["tax"]["bound_at"] == job["input"]["tax"]["bound_at"]
    )
    assert run_next(hosted_database)


def test_legacy_mapping_keeps_free_names_and_replays_original_engine(hosted_database):
    from test_forecast import example
    from app.forecast import run_forecast, Forecast

    # Source input names never imply asset-class classification.
    original = Forecast.model_validate(example())
    original.assets[0].label = "알 수 없는 자유 이름"
    a = activate(hosted_database, "legacy-report@example.org")
    body = {"forecast": original.model_dump(mode="json")}
    preview = a.post("/api/v1/simulation/legacy-preview", headers=WRITE, json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["cells"][0]["asset_class"] == "custom_sleeve"
    assert preview.json()["cells"][0]["label"] == "알 수 없는 자유 이름"
    job = a.post("/api/v1/simulation/legacy-replay", headers=WRITE, json=body).json()
    assert run_next(hosted_database)
    result = a.get("/api/v1/forecasts/" + job["id"]).json()["result"]
    assert result == run_forecast(original)


def test_spending_sources_conserve_spend_without_double_counting_cash_receipts():
    p = report_plan(
        cells=[
            cell(initial_krw=100, cost_basis_krw=100),
            cell(
                "deposit",
                asset_class="time_deposit",
                deterministic=True,
                initial_krw=500,
                cost_basis_krw=500,
            ),
            cell(
                "home",
                asset_class="real_estate_investment",
                initial_krw=1000,
                cost_basis_krw=1000,
                liquidity_lock="LX",
                monthly_income_krw=10,
            ),
        ],
        events=[
            {
                "month": 1,
                "kind": "maturity",
                "cell_id": "deposit",
                "target_cell_id": "cash",
                "interest_krw": 50,
            },
            {"month": 1, "kind": "sale", "cell_id": "home", "amount_krw": 200},
        ],
        flows=[{"month": 1, "income_krw": 100, "essential_krw": 500}],
    )
    r = run_cells(p)
    funding = r["diagnostics"]["funding_sources"]
    assert r["totals"]["spending"]["p50"] == 500
    # Each source is independently rounded to whole won.
    assert sum(v["amount_krw"]["p50"] for v in funding.values()) == pytest.approx(
        500, abs=len(funding) / 2
    )
    assert sum(v["mean_share_bps"] for v in funding.values()) == pytest.approx(
        10000, abs=len(funding)
    )
    assert funding["property_sales"]["amount_krw"]["p50"] > 0
    assert funding["deposit_maturity"]["amount_krw"]["p50"] > 0
    assert funding["rental"]["amount_krw"]["p50"] > 0
    assert funding["P2_income"]["amount_krw"]["p50"] > 0


def test_unknown_manual_demographics_are_explicit_and_saving_uses_existing_cash():
    p = report_plan(
        provenance={
            "assumption_version": "synthetic",
            "source_snapshot": {"household": {"self_person": None}},
        },
        flows=[{"month": 1, "essential_krw": 2000, "contributions": {"cash": 100}}],
    )
    r = run_cells(p)
    assert r["diagnostics"]["shortfall_by_year"][0]["self_age"] is None
    p = report_plan(flows=[{"month": 1, "contributions": {"cash": 100}}])
    changed = variant_plan(p, Variant(change="saving", value=200))
    assert run_cells(changed)["distribution"][-1]["net_worth_nominal"]["p50"] == 1000
    assert p.flows[0].contributions["cash"] == 100
    with pytest.raises(HTTPException):
        variant_plan(report_plan(), Variant(change="saving", value=100000))


def test_engine5_report_and_tax_counterfactual_performance():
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
    p = plan(
        engine_version=5,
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
    assert elapsed < 20 and "diagnostics" in r and "pretax_distribution" in r
    print(
        "P4 engine5 report+tax 12markets/24cells/1000paths/",
        months,
        "months seconds",
        round(elapsed, 3),
    )


def test_saving_sensitivity_preserves_multi_cell_allocation_and_total_floor():
    p = report_plan(
        cells=[cell(), cell("other")],
        flows=[{"month": 1, "contributions": {"cash": 40000, "other": 160000}}],
    )
    changed = variant_plan(p, Variant(change="saving", value=-100000))
    assert changed.flows[0].contributions == {"cash": 20000, "other": 80000}
    assert p.flows[0].contributions == {"cash": 40000, "other": 160000}
    p.flows[0].contributions = {"cash": 0, "other": 200000}
    changed = variant_plan(p, Variant(change="saving", value=-100000))
    assert changed.flows[0].contributions == {"cash": 0, "other": 100000}


def test_saved_engine4_variants_keep_nonempty_overlays_for_chained_comparisons(
    hosted_database,
):
    client = activate(hosted_database, "report-v4-chain@example.org")
    p = source_plan()
    p.engine_version = 4
    original = client.post(
        "/api/v1/forecasts", headers=WRITE, json=p.model_dump(mode="json")
    ).json()
    assert "scenario_changes" not in original["input"]
    assert run_next(hosted_database)
    first = client.post(
        "/api/v1/simulation/jobs/" + original["id"] + "/variant",
        headers=WRITE,
        json={"change": "return", "value": 100},
    )
    assert first.status_code == 202, first.text
    assert first.json()["input"]["scenario_changes"] == {"return": 100}
    assert run_next(hosted_database)
    second = client.post(
        "/api/v1/simulation/jobs/" + first.json()["id"] + "/variant",
        headers=WRITE,
        json={"change": "inflation", "value": 50},
    )
    assert second.status_code == 202, second.text
    assert second.json()["input"]["scenario_changes"] == {
        "return": 100,
        "inflation": 50,
    }
    assert second.json()["input"]["markets"] == first.json()["input"]["markets"]


def test_national_schedule_comparison_requires_selected_start_payment_basis():
    p = source_plan()
    shifted = variant_plan(p, Variant(change="national_start", value=1))
    first = next(f for f in p.flows if f.income_components.get("national", 0) > 0)
    later = next(f for f in shifted.flows if f.income_components.get("national", 0) > 0)
    assert later.month == first.month + 12
    assert (
        later.income_components["national"]
        == p.flows[later.month - 1].income_components["national"]
    )
    # Even verified normal-start adjustment rules would change both timing and amount.
    p.provenance.source_snapshot["original_household"]["streams"][0]["amount_basis"] = (
        "normal_start"
    )
    from app.simulation_variants import _source_build

    with pytest.raises(HTTPException, match="selected_start"):
        _source_build(p, {"national_start": 1})


@pytest.mark.parametrize("tax", [
    {"enabled": False},
    {"enabled": True, "health": {"enabled": False}, "rule_snapshot": []},
    {"enabled": True, "health": {"enabled": False}, "cap_private_threshold": False},
])
def test_pension_target_is_account_annual_and_independent_of_tax(tax):
    p = plan(
        engine_version=6,
        tax=tax,
        as_of="2024-12-01",
        months=3,
        cells=[
            cell(initial_krw=10, cost_basis_krw=10, account_id="cash"),
            cell("p1", wrapper="pension", account_id="p", asset_class="kr_bond",
                 liquidity_lock="L2", initial_krw=60, cost_basis_krw=60,
                 annual_withdrawal_cap_krw=100),
            cell("p2", wrapper="pension", account_id="p", asset_class="global_equity",
                 liquidity_lock="L2", initial_krw=500, cost_basis_krw=500,
                 annual_withdrawal_cap_krw=100),
            cell("p3", wrapper="irp", account_id="q", liquidity_lock="L2",
                 initial_krw=500, cost_basis_krw=500, annual_withdrawal_cap_krw=50),
            cell("p0", wrapper="dc", account_id="z", liquidity_lock="L2",
                 initial_krw=500, cost_basis_krw=500, annual_withdrawal_cap_krw=0),
        ],
        flows=[{"month": m, "essential_krw": 200} for m in (1, 2, 3)],
    )
    r = run_cells(p)
    assert r["pension_payout_target_policy"] == "account_calendar_year_gross_v1"
    assert r["withdrawal_sources"]["cash"]["p50"] == 10
    assert r["withdrawal_sources"]["pension"]["p50"] == 300
    assert [row["p50"] for row in r["shortfalls"]] == [40, 50, 200]
    assert r["fully_funded_paths"] == 0
    # Other strategy semantics remain legacy/explicit.
    p.strategy = "user_order"
    p.user_order = [c.id for c in p.cells]
    assert run_cells(p)["fully_funded_paths"] == 1000


def test_pension_target_not_used_for_internal_rebalance_and_explicit_sales_count():
    p = plan(
        engine_version=6,
        tax={"enabled": False},
        cells=[
            cell(initial_krw=0, cost_basis_krw=0, account_id="cash"),
            cell("p1", wrapper="pension", account_id="p", asset_class="kr_bond",
                 liquidity_lock="L2", initial_krw=1000, cost_basis_krw=1000,
                 annual_withdrawal_cap_krw=100, target_weight_bps=0),
            cell("p2", wrapper="pension", account_id="p", asset_class="global_equity",
                 liquidity_lock="L2", initial_krw=0, cost_basis_krw=0,
                 annual_withdrawal_cap_krw=100, target_weight_bps=10000,
                 exposures={"stock":10000}),
        ],
        markets=[{"key":"stock","annual_return_bps":10000,"annual_volatility_bps":0}],
        correlations_bps=[[10000]],
        events=[{"month":1,"cell_id":"p1","kind":"sale","amount_krw":80}],
        flows=[{"month":2,"essential_krw":180}],
        rebalance="annual_full",
        months=24,
    )
    r = run_cells(p)
    assert r["withdrawal_sources"]["pension"]["p50"] == 20
    assert r["shortfalls"][0]["p50"] == 80
    # The remaining 900 is rebalanced into stock and doubles over year two.
    assert r["distribution"][-1]["pension_median_krw"] == 1800
    bad = p.model_dump(mode="json")
    bad["cells"][2]["annual_withdrawal_cap_krw"] = 50
    with pytest.raises(ValueError, match="연간 수령 목표액"):
        CellForecast.model_validate(bad)


def test_compile_rejects_stale_installment_due_and_accepts_reconciled_inputs():
    account, asset = str(uuid4()), str(uuid4())
    document = dict(
        version=2, as_of="2024-01-01",
        accounts=[dict(id=account,name="합성",institution="합성",type="general",
                       wrapper_type="general",opened="2020-01-01")],
        assets=[dict(id=asset,name="합성 적금",account_id=account,type="deposit",
                     asset_class="installment_savings",currency="KRW",minor_value=100,
                     valuation_date="2023-10-01",classification_confidence="confirmed",
                     cost_basis_krw=100)],
        deposits=[dict(asset_id=asset,opens="2023-10-01",matures="2024-07-01",
                       annual_rate_bps=1200,monthly_contribution_krw=100,
                       interest_payment="maturity")],
    )
    request = CompileRequest(ledger_revision=uuid4(),income_revision=uuid4(),
                             spending_revision=uuid4(),paths=1000,tax={"enabled":False})
    p = spending(living={"shape":"flat","monthly_total_krw":0,"monthly_essential_krw":0})
    h = household()
    with pytest.raises(HTTPException) as err:
        compile_plan(request, WorkspaceV2.model_validate(document), h, p)
    assert err.value.status_code == 422 and "실제 납입·수령" in err.value.detail

    # Reconciled to book date with all due payments confirmed, future schedule stays intact.
    fresh = deepcopy(document)
    fresh["assets"][0].update(valuation_date="2024-01-01",minor_value=400,cost_basis_krw=400)
    compiled = compile_plan(request, WorkspaceV2.model_validate(fresh), h, p)
    assert sum(c.initial_krw for c in compiled.cells) == 400
    assert sum(sum(f.contract_contributions.values()) for f in compiled.flows) == 500
    assert compiled.events[0].amount_krw == 900
    assert compiled.engine_version == 6
    old = compile_plan(request, WorkspaceV2.model_validate(document), h, p, engine_version=5)
    assert old.engine_version == 5 and old.cells[1].initial_krw == 100

    # A stale date is allowed if no installment falls through the snapshot gap.
    no_due = deepcopy(document)
    no_due["assets"][0].update(valuation_date="2023-12-20",minor_value=300,cost_basis_krw=300)
    no_due["deposits"][0]["payment_day"] = 15
    compiled = compile_plan(request, WorkspaceV2.model_validate(no_due), h, p)
    assert compiled.cells[1].initial_krw == 300
    assert compiled.flows[0].contract_contributions == {compiled.cells[1].id:100}

    # An unreflected maturity or opening contribution is not invented.
    matured = deepcopy(document)
    matured["deposits"][0].update(matures="2023-12-01", monthly_contribution_krw=0)
    with pytest.raises(HTTPException):
        compile_plan(request, WorkspaceV2.model_validate(matured), h, p)
    opening = deepcopy(document)
    opening["deposits"][0].update(opens="2024-01-01", opening_contribution_included=False)
    opening["assets"][0].update(valuation_date="2024-01-01",minor_value=0,cost_basis_krw=0)
    with pytest.raises(HTTPException):
        compile_plan(request, WorkspaceV2.model_validate(opening), h, p)


def test_pension_target_engine6_and_known_rule_cap_both_apply():
    from test_p4_tax import pension_cell, pension_rules

    rules = pension_rules()
    rules[0]["parameters"]["private_income_threshold_krw"] = 50
    p = plan(
        engine_version=6,
        tax={"enabled":True,"rule_snapshot":rules,"health":{"enabled":False}},
        cells=[cell(initial_krw=0,cost_basis_krw=0),pension_cell()],
        flows=[{"month":1,"essential_krw":100}],
    )
    p.cells[1].annual_withdrawal_cap_krw = 100
    r = run_cells(p)
    assert r["withdrawal_sources"]["pension"]["p50"] == 50
    assert r["shortfalls"][0]["p50"] == 50
    p.tax.enabled = False
    p.flows[0].essential_krw = 200
    r = run_cells(p)
    assert r["shortfalls"][0]["p50"] == 100
    # Existing engine5 stored/replayed input keeps its original arithmetic.
    old = p.model_copy(deep=True)
    old.engine_version = 5
    assert run_cells(old)["fully_funded_paths"] == 1000
    assert run_cells(old)["version"] == 5
    assert r["version"] == 6
