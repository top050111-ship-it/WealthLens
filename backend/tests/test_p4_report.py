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
