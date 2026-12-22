from copy import deepcopy
from uuid import uuid4
import pytest
from pydantic import ValidationError
from fastapi import HTTPException
from app.income_plan import (
    IncomePlan,
    IncomeStream,
    evaluate_plan,
    national_rate,
    receiving_constraints,
)
from test_p2_registry import synthetic
from test_p1_analysis import v2
from app.ledger_v2 import WorkspaceV2
from test_hosted import activate, WRITE, PASSWORD


def plan(streams=None, **changes):
    return IncomePlan.model_validate(
        dict(
            version=1,
            as_of="2024-01-01",
            self_person=dict(birth_year=1969, retirement_age=55, end_age=95),
            spouse=dict(birth_year=1971, retirement_age=55, end_age=95),
            streams=streams or [],
        )
        | changes
    )


def stream(kind="national", **changes):
    return (
        dict(
            id=str(uuid4()),
            kind=kind,
            person="self",
            enabled=True,
            eligibility="expected",
            monthly_krw=1000,
            start_age=65,
            indexed=True,
        )
        | changes
    )


def test_bridge_55_to_65_unknown_and_disabled_and_inflation():
    p = plan([stream()])
    old = deepcopy(p.model_dump())
    result = evaluate_plan(p, rules=[])
    gaps = [
        r["year"] for r in result["timeline"] if r["income_gap"] and r["year"] < 2034
    ]
    assert gaps == list(range(2024, 2034))
    first = next(r for r in result["timeline"] if r["year"] == 2034)
    assert first["annual_income_krw"] == 12 * round(1000 * 1.02**10)
    assert result["streams"][0]["rule"]["status"] == "needs_rule"
    assert p.model_dump() == old
    unknown_start = evaluate_plan(plan([stream(start_age=None)]), rules=[])
    assert unknown_start["timeline"][0]["potential_gap"] is True
    assert unknown_start["timeline"][0]["annual_income_krw"] is None
    unknown = evaluate_plan(plan([stream(monthly_krw=None)]), rules=[])
    assert (
        next(r for r in unknown["timeline"] if r["year"] == 2034)["annual_income_krw"]
        is None
    )
    assert evaluate_plan(plan([stream(enabled=False)]), rules=[])["streams"] == []


def test_national_boundaries_partial_defer_months_and_rule_missing():
    params = dict(
        normal_age_default=65,
        early_month_bps=50,
        deferred_month_bps=60,
        max_early_months=60,
        max_deferred_months=60,
        partial_defer_min_bps=5000,
        partial_defer_max_bps=9000,
        minimum_contribution_years=10,
    )
    for age, rate in [(60, 7000), (65, 10000), (70, 13600)]:
        s = IncomeStream.model_validate(stream(start_age=age))
        assert national_rate(s, params, 1969)["rate_bps"] == rate
    with pytest.raises(HTTPException):
        national_rate(IncomeStream.model_validate(stream(start_age=71)), params, 1969)
    assert national_rate(IncomeStream.model_validate(stream()), {}, 1969) is None
    rule = synthetic(
        parameters=params,
        year=2024,
        effective_from="2024-01-01",
        effective_to="2024-12-31",
        verified_at="2024-01-01",
    )
    p = plan(
        [
            stream(
                start_age=70,
                amount_basis="normal_start",
                deferred_portion_bps=5000,
                contribution_years=10,
                indexed=False,
            )
        ],
        freeze_current_policy=True,
    )
    rows = evaluate_plan(p, rules=[rule])["timeline"]
    assert next(r for r in rows if r["year"] == 2034)["annual_income_krw"] == 6000
    assert next(r for r in rows if r["year"] == 2039)["annual_income_krw"] == 14160
    missing = evaluate_plan(p, rules=[])["timeline"]
    assert next(r for r in missing if r["year"] == 2039)["annual_income_krw"] is None


def test_account_link_prevents_income_double_count_and_exposes_basis():
    raw = v2()
    raw["accounts"][0].update(type="irp", wrapper_type="irp")
    book = WorkspaceV2.model_validate(raw)
    s = stream(
        "irp",
        monthly_krw=None,
        linked_account_id=str(book.accounts[0].id),
        annual_target_krw=100,
        annual_return_bps=500,
        annual_contribution_krw=100,
    )
    result = evaluate_plan(plan([s]), book, rules=[])
    assert result["constraints"][0]["balance_krw"] == 21_000_000
    assert all(r["composition_krw"]["irp"] == 0 for r in result["timeline"])
    assert (
        result["constraints"][0]["contribution_basis"]["credited_principal_krw"] is None
    )
    with pytest.raises(ValidationError):
        plan([s, s | {"id": str(uuid4())}])
    with pytest.raises(ValidationError):
        plan([s | {"monthly_krw": 100}])
    with pytest.raises(HTTPException):
        evaluate_plan(plan([s | {"linked_account_id": str(uuid4())}]), book, rules=[])


def test_receipt_limit_threshold_age_brackets_and_lump_sum():
    s = IncomeStream.model_validate(
        stream("personal", monthly_krw=None, annual_target_krw=15000001, start_age=55)
    )
    rule = {
        "parameters": {
            "limit_denominator_base": 11,
            "limit_multiplier_bps": 12000,
            "private_income_threshold_krw": 15000000,
            "tax_rate_age_le_69_bps": 550,
            "tax_rate_age_le_79_bps": 440,
            "tax_rate_age_le_120_bps": 330,
            "retirement_reduction_from_year_1_bps": 3000,
            "retirement_reduction_from_year_11_bps": 4000,
            "lump_sum_reduction_bps": 0,
        },
        "basis_year": 2024,
        "status": "available",
        "assumption": None,
    }
    p = plan().self_person
    initial = receiving_constraints(s, 2024, p, 100000, rule)
    assert (
        initial["limit_krw"] == 12000
        and initial["above_threshold"] is True
        and initial["age_tax_rate_bps"] == 550
    )
    assert receiving_constraints(s, 2039, p, 100000, rule)["age_tax_rate_bps"] == 440
    assert receiving_constraints(s, 2049, p, 100000, rule)["age_tax_rate_bps"] == 330
    s.payout = "lump_sum"
    assert (
        receiving_constraints(s, 2024, p, 100000, rule)["retirement_tax_reduction_bps"]
        == 0
    )
    assert (
        receiving_constraints(s, 2024, p, 100000, rule | {"parameters": {}})[
            "after_tax_krw"
        ]
        is None
    )


def test_db_lump_work_survival_and_housing_slot():
    raw = v2()
    raw["assets"][0].update(asset_class="real_estate_primary")
    book = WorkspaceV2.model_validate(raw)
    p = plan(
        [
            stream(
                "db",
                monthly_krw=None,
                payout="lump_sum",
                lump_sum_krw=10000,
                start_age=55,
            ),
            stream(
                "work",
                monthly_krw=100,
                start_age=55,
                end_age=56,
                annual_decline_bps=1000,
                indexed=False,
            ),
            stream(
                "housing",
                monthly_krw=200,
                start_age=55,
                linked_home_asset_id=str(book.assets[0].id),
            ),
        ]
    )
    result = evaluate_plan(p, book, rules=[])
    assert result["timeline"][0]["composition_krw"]["db"] == 10000
    assert result["timeline"][1]["composition_krw"]["db"] == 0
    assert result["timeline"][1]["composition_krw"]["work"] == 1080
    assert result["timeline"][0]["composition_krw"]["housing"] == 2400
    assert result["housing_equity_execution"] == "P4_pending"


def test_storage_owner_scope_cas_export_and_account_delete(hosted_database):
    a = activate(hosted_database, "income@example.org")
    b = activate(hosted_database, "income-other@example.org")
    data = plan([stream()]).model_dump(mode="json")
    saved = a.put(
        "/api/v1/income-plan", headers=WRITE, json={"revision": None, "plan": data}
    )
    assert saved.status_code == 200, saved.text
    revision = saved.json()["revision"]
    assert b.get("/api/v1/income-plan").json() == {"revision": None, "plan": None}
    assert (
        b.put(
            "/api/v1/income-plan",
            headers=WRITE,
            json={"revision": revision, "plan": data},
        ).status_code
        == 409
    )
    assert (
        a.put(
            "/api/v1/income-plan", headers=WRITE, json={"revision": None, "plan": data}
        ).status_code
        == 409
    )
    assert a.get("/api/v1/income-plan/export").json()["plan"] == saved.json()["plan"]
    assert (
        a.post("/api/v1/income-plan/preview", headers=WRITE, json=data).status_code
        == 200
    )
    assert (
        a.request(
            "DELETE",
            "/api/v1/account",
            headers=WRITE,
            json={"password": PASSWORD, "confirmation": "DELETE"},
        ).status_code
        == 204
    )
    with hosted_database.connect() as db:
        assert (
            db.execute("SELECT count(*) AS n FROM wealthlens.income_plans").fetchone()[
                "n"
            ]
            == 0
        )


def test_basic_couple_reduction_is_year_specific_and_toggle_removes_it():
    rules = []
    for year in (2024, 2025, 2026):
        rules.append(
            synthetic(
                policy="basic_pension",
                id="basic-" + str(year),
                year=year,
                effective_from=f"{year}-01-01",
                effective_to=f"{year}-12-31",
                verified_at="2024-01-01",
                parameters={
                    "maximum_monthly_krw": 1000,
                    "couple_reduction_bps": 2000,
                    "start_age": 65,
                },
            )
        )
    data = plan(
        [
            stream("basic", monthly_krw=None),
            stream("basic", monthly_krw=None, person="spouse"),
        ],
        self_person={"birth_year": 1959, "retirement_age": 55, "end_age": 95},
        spouse={"birth_year": 1961, "retirement_age": 55, "end_age": 95},
    )
    result = evaluate_plan(data, rules=rules)
    assert result["timeline"][0]["composition_krw"]["basic"] == 12000
    assert result["timeline"][2]["composition_krw"]["basic"] == 19200
    assert result["timeline"][3]["annual_income_krw"] is None
    data.streams[1].enabled = False
    assert (
        evaluate_plan(data, rules=rules)["timeline"][2]["composition_krw"]["basic"]
        == 12000
    )


def test_survivor_requires_explicit_reduction_and_user_amount_is_not_statutory():
    data = plan(
        [stream("work", start_age=55, indexed=False, survivor_conversion=True)],
        self_person={
            "birth_year": 1969,
            "retirement_age": 55,
            "end_age": 95,
            "death_age_scenario": 56,
            "survivor_reduction_bps": 6000,
        },
    )
    rows = evaluate_plan(data, rules=[])["timeline"]
    assert (
        rows[0]["annual_income_krw"] == 12000 and rows[1]["annual_income_krw"] == 4800
    )
    with pytest.raises(ValidationError):
        plan(
            self_person={
                "birth_year": 1969,
                "retirement_age": 55,
                "death_age_scenario": 56,
            }
        )
    with pytest.raises(ValidationError):
        plan([stream(), stream()])


def test_future_income_plan_cannot_be_overwritten_and_raw_export_survives(
    hosted_database,
):
    from psycopg.types.json import Jsonb

    a = activate(hosted_database, "future-income@example.org")
    data = plan([stream()]).model_dump(mode="json")
    saved = a.put(
        "/api/v1/income-plan", headers=WRITE, json={"revision": None, "plan": data}
    ).json()
    with hosted_database.connect() as db:
        db.execute(
            "UPDATE wealthlens.income_plans SET document=%s",
            (Jsonb(hosted_database.plans_codec.seal(data | {"version": 2}, a.get("/api/v1/auth/session").json()["owner_id"], saved["revision"], "income_plans")),),
        )
    assert a.get("/api/v1/income-plan").status_code == 409
    assert a.get("/api/v1/income-plan/export").json()["plan"]["version"] == 2
    assert (
        a.put(
            "/api/v1/income-plan",
            headers=WRITE,
            json={"revision": saved["revision"], "plan": data},
        ).status_code
        == 409
    )


def test_national_break_even_is_explicit_pretax_fixed_policy_scenario():
    from app.income_plan import national_break_even

    p = plan(freeze_current_policy=True)
    s = IncomeStream.model_validate(
        stream(start_age=60, amount_basis="normal_start", indexed=False)
    )
    estimate = national_break_even(
        s, p.self_person, {"normal_age": 65, "shift_months": -60, "rate_bps": 7000}, p
    )
    assert estimate["status"] == "scenario_estimate"
    assert (estimate["age_years"], estimate["age_months"]) == (76, 8)
    assert estimate["assumptions"]["pretax"] is True
    s.eligibility = "unknown"
    assert (
        national_break_even(
            s,
            p.self_person,
            {"normal_age": 65, "shift_months": -60, "rate_bps": 7000},
            p,
        )["status"]
        == "needs_rule_or_baseline"
    )
    s.eligibility = "expected"
    p.freeze_current_policy = False
    assert (
        national_break_even(
            s,
            p.self_person,
            {"normal_age": 65, "shift_months": -60, "rate_bps": 7000},
            p,
        )["status"]
        == "needs_rule_or_baseline"
    )


def national_test_rule(year, deferred=60):
    return synthetic(
        id="synthetic-np-" + str(year),
        year=year,
        effective_from=f"{year}-01-01",
        effective_to=f"{year}-12-31",
        verified_at="2024-01-01",
        parameters={
            "normal_age_default": 65,
            "early_month_bps": 50,
            "deferred_month_bps": deferred,
            "max_early_months": 60,
            "max_deferred_months": 60,
            "partial_defer_min_bps": 5000,
            "partial_defer_max_bps": 9000,
            "minimum_contribution_years": 10,
        },
    )


def test_negative_national_month_shift_includes_previous_calendar_year():
    data = plan(
        [
            stream(
                start_age=65,
                timing_shift_months=-6,
                amount_basis="normal_start",
                contribution_years=10,
                indexed=False,
            )
        ],
        self_person={"birth_year": 1960, "retirement_age": 55, "end_age": 95},
        spouse=None,
    )
    rows = evaluate_plan(
        data, rules=[national_test_rule(2024), national_test_rule(2025)]
    )["timeline"]
    assert rows[0]["composition_krw"]["national"] == 5820
    assert rows[1]["composition_krw"]["national"] == 11640


def test_basic_pension_later_rule_resolves_missing_reference_start():
    data = plan(
        [stream("basic", monthly_krw=None, start_age=None)],
        self_person={"birth_year": 1960, "retirement_age": 55, "end_age": 95},
        spouse=None,
    )
    later = synthetic(
        id="future-basic",
        policy="basic_pension",
        year=2025,
        effective_from="2025-01-01",
        effective_to="2025-12-31",
        verified_at="2024-01-01",
        parameters={
            "maximum_monthly_krw": 1000,
            "couple_reduction_bps": 2000,
            "start_age": 65,
        },
    )
    result = evaluate_plan(data, rules=[later])
    assert result["timeline"][0]["annual_income_krw"] is None
    assert result["timeline"][1]["composition_krw"]["basic"] == 12000
    assert result["streams"][0]["schedule"][1]["start_year"] == 2025
    assert result["streams"][0]["start_year"] == 2025


def test_national_payments_use_the_applicable_year_adjustment():
    data = plan(
        [
            stream(
                monthly_krw=10000,
                start_age=66,
                amount_basis="normal_start",
                contribution_years=10,
                indexed=False,
            )
        ],
        self_person={"birth_year": 1959, "retirement_age": 55, "end_age": 95},
        spouse=None,
    )
    result = evaluate_plan(
        data, rules=[national_test_rule(2024, 60), national_test_rule(2025, 100)]
    )
    assert result["timeline"][1]["composition_krw"]["national"] == 134400
    schedule = result["streams"][0]["schedule"][1]
    assert (
        schedule["basis_year"] == 2025 and schedule["adjustment"]["rate_bps"] == 11200
    )


def test_full_work_income_decline_keeps_first_year_then_zero():
    data = plan(
        [
            stream(
                "work",
                start_age=55,
                monthly_krw=100,
                indexed=False,
                annual_decline_bps=10000,
            )
        ]
    )
    rows = evaluate_plan(data, rules=[])["timeline"]
    assert rows[0]["composition_krw"]["work"] == 1200
    assert rows[1]["composition_krw"]["work"] == 0


def test_break_even_stops_with_stream_end_age():
    from app.income_plan import national_break_even

    data = plan(freeze_current_policy=True)
    source = IncomeStream.model_validate(
        stream(start_age=60, end_age=70, amount_basis="normal_start", indexed=False)
    )
    result = national_break_even(
        source,
        data.self_person,
        {"normal_age": 65, "shift_months": -60, "rate_bps": 7000},
        data,
    )
    assert result["status"] == "not_reached_in_horizon"
    assert result["assumptions"]["horizon_age"] == 70
