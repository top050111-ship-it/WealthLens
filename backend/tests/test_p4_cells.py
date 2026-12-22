from copy import deepcopy
from time import monotonic
from uuid import uuid4
import pytest
from pydantic import ValidationError
from fastapi import HTTPException
from app.simulation_model import CellForecast, MAX_CELL_WORK
from app.simulation_engine import run_cells
from app.simulation_compile import CompileRequest, compile_plan
from test_p3_spending import spending, household, debt_book
from test_hosted import activate, WRITE
from app.forecast_jobs import run_next


def cell(ident="cash", **changes):
    return (
        dict(
            id=ident,
            asset_class="cash",
            wrapper="general",
            account_id="a",
            liquidity_lock="L0",
            initial_krw=1000,
            cost_basis_krw=1000,
            annual_fee_bps=0,
            income_yield_bps=0,
            unlock_month=0,
        )
        | changes
    )


def plan(**changes):
    return CellForecast.model_validate(
        dict(
            version=2,
            engine_version=3,
            as_of="2024-01-01",
            months=12,
            paths=1000,
            seed=7,
            inflation_bps=0,
            markets=[],
            correlations_bps=[],
            cells=[cell()],
            provenance={"assumption_version": "synthetic"},
            flows=[],
        )
        | changes
    )


def test_same_class_shocks_and_market_conservation_reproducibility():
    p = plan(
        cells=[
            cell(initial_krw=0),
            cell(
                "equity",
                asset_class="global_equity",
                liquidity_lock="L1",
                exposures={"equity": 10000},
            ),
            cell(
                "irp",
                asset_class="global_equity",
                wrapper="irp",
                liquidity_lock="L2",
                unlock_month=None,
                exposures={"equity": 10000},
            ),
        ],
        markets=[
            {"key": "equity", "annual_return_bps": 600, "annual_volatility_bps": 2000}
        ],
        correlations_bps=[[10000]],
    )
    first = run_cells(p)
    assert run_cells(p) == first
    assert (
        first["totals"]["market_return"]["p50"]
        == first["distribution"][-1]["net_worth_nominal"]["p50"] - 2000
    )
    assert first["return_assumptions"][0]["geometric_median_bps"] < 600
    # Identical exposures have identical return factors, regardless of wrapper.
    point = first["distribution"][-1]
    assert abs(point["net_worth_nominal"]["p50"] - 2 * point["pension_median_krw"]) <= 1


def test_waterfall_buffer_locked_pension_and_house_do_not_hide_depletion():
    p = plan(
        cells=[
            cell(reserve_krw=900),
            cell("bond", asset_class="kr_bond", liquidity_lock="L1", initial_krw=200),
            cell(
                "irp",
                wrapper="irp",
                liquidity_lock="L2",
                unlock_month=None,
                initial_krw=10000,
            ),
            cell(
                "home",
                asset_class="real_estate_primary",
                primary_home=True,
                liquidity_lock="LX",
                initial_krw=100000,
            ),
        ],
        flows=[{"month": 1, "essential_krw": 400}],
    )
    r = run_cells(p)
    assert r["fully_funded_paths"] == 0 and r["shortfalls"][0]["p50"] == 100
    assert r["withdrawal_sources"]["cash"]["p50"] == 100
    assert r["withdrawal_sources"]["general_sales"]["p50"] == 200
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 110900
    assert r["distribution"][-1]["spendable_nominal"]["p50"] == 0


def test_maturity_principal_is_not_new_wealth_and_contribution_is_not_minted():
    p = plan(
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell("deposit", deterministic=True, liquidity_lock="L2", initial_krw=1000),
        ],
        events=[
            {
                "month": 6,
                "cell_id": "deposit",
                "kind": "maturity",
                "interest_krw": 100,
                "amount_krw": 1000,
                "target_cell_id": "cash",
            }
        ],
        flows=[{"month": 1, "essential_krw": 10}, {"month": 7, "essential_krw": 100}],
    )
    r = run_cells(p)
    assert r["shortfalls"][0]["month"] == 1
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 1000
    p = plan(
        cells=[cell(initial_krw=100)],
        flows=[{"month": 1, "contributions": {"cash": 200}}],
    )
    r = run_cells(p)
    assert r["totals"]["contributions"]["p50"] == 100
    assert r["fully_funded_paths"] == 0
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 100


def test_rebalance_stays_inside_wrapper_and_excludes_home_contracts():
    p = plan(
        cells=[
            cell(initial_krw=0),
            cell("a", asset_class="kr_bond", initial_krw=1000, target_weight_bps=5000),
            cell(
                "b", asset_class="global_equity", initial_krw=0, target_weight_bps=5000
            ),
            cell("irp", wrapper="irp", initial_krw=5000, target_weight_bps=10000),
            cell(
                "home",
                asset_class="real_estate_primary",
                primary_home=True,
                initial_krw=9999,
            ),
        ],
        rebalance="annual_full",
    )
    r = run_cells(p)
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 15999
    assert r["distribution"][-1]["pension_median_krw"] == 5000
    assert r["distribution"][-1]["home_equity_median_krw"] == 9999
    assert r["totals"]["realized_gains"]["p50"] == 0


def test_compile_keeps_event_month_and_rejects_unknown_flow_and_source_dates():
    book = debt_book()
    book.liabilities = []
    p = spending(
        events=[{"id": str(uuid4()), "year": 2024, "month": 7, "amount_krw": 123}]
    )
    h = household()
    r = CompileRequest(
        ledger_revision=uuid4(),
        income_revision=uuid4(),
        spending_revision=uuid4(),
        paths=1000,
    )
    compiled = compile_plan(r, book, h, p)
    assert compiled.flows[6].spending_components["events"] == 123
    assert sum(f.spending_components["events"] for f in compiled.flows) == 123
    assert compiled.provenance.assumption_version == p.assumption_set.version
    assert compiled.cells[0].initial_krw == 0
    p.living.monthly_total_krw = None
    with pytest.raises(HTTPException):
        compile_plan(r, book, h, p)
    book.as_of = book.as_of.replace(year=2023)
    with pytest.raises(HTTPException):
        compile_plan(r, book, h, spending())


def test_v2_queue_cache_owner_isolation_and_engine_key(hosted_database):
    a = activate(hosted_database, "cells-a@example.org")
    b = activate(hosted_database, "cells-b@example.org")
    body = plan().model_dump(mode="json")
    saved = a.post("/api/v1/forecasts", headers=WRITE, json=body)
    assert saved.status_code == 202, saved.text
    ident = saved.json()["id"]
    assert b.get("/api/v1/forecasts/" + ident).status_code == 404
    assert run_next(hosted_database)
    done = a.get("/api/v1/forecasts/" + ident).json()
    assert done["state"] == "completed", done
    assert a.post("/api/v1/forecasts", headers=WRITE, json=body).json()["cached"]
    assert a.get("/api/v1/forecasts").json()[0]["input_version"] == "2"
    assert (
        a.request(
            "DELETE", "/api/v1/forecasts/" + ident, headers=WRITE, json={}
        ).status_code
        == 204
    )


def test_limits_psd_and_performance_at_work_boundary():
    markets = [
        {"key": str(i), "annual_return_bps": 500, "annual_volatility_bps": 2000}
        for i in range(12)
    ]
    cells = [cell()] + [
        cell(str(i), exposures={str(i % 12): 10000}, asset_class="global_equity")
        for i in range(23)
    ]
    months = MAX_CELL_WORK // (1000 * (24 * 2 + 144))
    p = plan(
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
    assert elapsed < 15 and r["fully_funded_paths"] == 1000
    print(
        "P4 boundary 12markets/24cells/", months, "months, seconds:", round(elapsed, 3)
    )
    with pytest.raises(ValidationError):
        plan(**(p.model_dump() | {"months": months + 1}))
    with pytest.raises(ValidationError):
        plan(
            markets=markets[:3],
            correlations_bps=[
                [10000, 9000, 9000],
                [9000, 10000, -9000],
                [9000, -9000, 10000],
            ],
        )
    assert deepcopy(p).model_dump() == p.model_dump()


def test_compiler_preserves_p2_start_month_partial_year_and_p3_debt_month():
    from app.income_plan import IncomeStream

    book = debt_book()
    h = household()
    h.spouse = None
    h.streams = [
        IncomeStream(
            id=uuid4(),
            kind="national",
            eligibility="expected",
            monthly_krw=1000,
            start_age=60,
            timing_shift_months=6,
        )
    ]
    request = CompileRequest(
        ledger_revision=uuid4(),
        income_revision=uuid4(),
        spending_revision=uuid4(),
        paths=1000,
    )
    compiled = compile_plan(request, book, h, spending())
    assert compiled.flows[0].spending_components["debt_principal"] == 980
    assert compiled.flows[0].spending_components["debt_interest"] == 120
    assert compiled.flows[0].income_krw == 0 and compiled.flows[6].income_krw == 1000
    book.liabilities = []
    book.as_of = book.as_of.replace(month=7)
    h.as_of = book.as_of
    compiled = compile_plan(request, book, h, spending())
    assert compiled.flows[0].income_krw == 1000
    assert len([f for f in compiled.flows if f.month <= 6]) == 6


def test_unlock_preserves_reserve_and_rent_is_split_from_total_return():
    p = plan(
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "refund",
                deterministic=True,
                liquidity_lock="L2",
                unlock_month=1,
                reserve_krw=900,
            ),
        ],
        events=[
            {
                "cell_id": "refund",
                "month": 1,
                "kind": "unlock",
                "target_cell_id": "cash",
            }
        ],
        flows=[{"month": 1, "essential_krw": 200}],
    )
    r = run_cells(p)
    assert r["shortfalls"][0]["p50"] == 100
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 900
    p = plan(
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "rental",
                asset_class="real_estate_investment",
                liquidity_lock="L3",
                monthly_income_krw=10,
                initial_krw=1000,
            ),
        ],
        flows=[],
    )
    r = run_cells(p)
    assert r["totals"]["income_return"]["p50"] == 120
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 1000
    assert r["withdrawal_sources"]["rental"]["p50"] == 120


def test_locked_wrapper_income_does_not_escape_to_general_cash():
    p = plan(
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "pension",
                wrapper="irp",
                liquidity_lock="L2",
                unlock_month=None,
                income_yield_bps=1200,
            ),
        ],
        flows=[{"month": 12, "essential_krw": 1}],
    )
    r = run_cells(p)
    assert r["fully_funded_paths"] == 0
    assert r["distribution"][-1]["pension_median_krw"] == 1000
    assert r["distribution"][-1]["spendable_nominal"]["p50"] == 0


def test_contract_last_installment_precedes_same_month_maturity():
    p = plan(
        cells=[
            cell(initial_krw=100, cost_basis_krw=100),
            cell(
                "deposit",
                deterministic=True,
                liquidity_lock="L2",
                initial_krw=100,
                cost_basis_krw=100,
            ),
        ],
        events=[
            {
                "month": 1,
                "cell_id": "deposit",
                "kind": "maturity",
                "amount_krw": 200,
                "interest_krw": 20,
                "target_cell_id": "cash",
            }
        ],
        flows=[{"month": 1, "contract_contributions": {"deposit": 100}}],
    )
    r = run_cells(p)
    assert r["fully_funded_paths"] == 1000
    assert r["totals"]["income_return"]["p50"] == 20
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 220
    assert r["distribution"][-1]["spendable_nominal"]["p50"] == 220


def test_signed_contribution_gains_and_sparse_terminal_debt():
    p = plan(
        cells=[cell(contribution_basis={"estimated_gains_krw": -100})],
        initial_debt_krw=2000,
    )
    assert p.cells[0].contribution_basis.estimated_gains_krw == -100
    r = run_cells(p)
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == -1000
    assert r["goal_reached_paths"] == 0
    p = plan(initial_debt_krw=2000, flows=[{"month": 1, "debt_balance_krw": 500}])
    r = run_cells(p)
    assert r["distribution"][-1]["net_worth_nominal"]["p50"] == 500
    assert r["goal_reached_paths"] == 1000


def test_explicit_in_place_unlock_and_gross_property_sale():
    p = plan(
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell("locked", liquidity_lock="L2", unlock_month=None),
        ],
        events=[{"month": 2, "cell_id": "locked", "kind": "unlock"}],
        flows=[{"month": 2, "essential_krw": 1000}],
    )
    assert run_cells(p)["fully_funded_paths"] == 1000
    p = plan(
        cells=[
            cell(initial_krw=0, cost_basis_krw=0),
            cell(
                "home",
                asset_class="real_estate_primary",
                primary_home=True,
                liquidity_lock="LX",
                sale_cost_bps=1000,
            ),
        ],
        events=[{"month": 1, "cell_id": "home", "kind": "sale", "fraction_bps": 5000}],
    )
    r = run_cells(p)
    assert r["distribution"][-1]["home_equity_median_krw"] == 500
    assert r["distribution"][-1]["spendable_nominal"]["p50"] == 450
    assert r["totals"]["fees"]["p50"] == 50


def test_compile_small_account_contribution_splits_without_negative_cell():
    from app.ledger_v2 import AssetV2

    book = debt_book()
    book.liabilities = []
    account = book.accounts[0]
    assert account.wrapper_type == "general"
    book.assets = [
        AssetV2(
            id=uuid4(),
            name=f"합성 자산 {i}",
            account_id=account.id,
            type=asset_type,
            asset_class=asset_class,
            currency="KRW",
            minor_value=100000,
            valuation_date=book.as_of,
            classification_confidence="confirmed",
            cost_basis_krw=100000,
            annual_fee_bps=0,
            income_yield_bps=0,
        )
        for i, (asset_type, asset_class) in enumerate(
            [
                ("cash", "cash"),
                ("equity", "kr_equity"),
                ("equity", "global_equity"),
                ("bond", "kr_bond"),
                ("fund", "mixed_fund"),
            ]
        )
    ]
    request = CompileRequest(
        ledger_revision=uuid4(),
        income_revision=uuid4(),
        spending_revision=uuid4(),
        paths=1000,
        account_contributions={str(account.id): 3},
    )
    compiled = compile_plan(request, book, household(), spending())
    assert len(compiled.cells) == 6
    assert all(
        sorted(flow.contributions.values()) == [0, 0, 1, 1, 1]
        for flow in compiled.flows
    )
