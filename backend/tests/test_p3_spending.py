from copy import deepcopy
from uuid import uuid4
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from app.assumptions import default_set
from app.spending_plan import SpendingPlan, evaluate_spending
from app.tax_rules import read_catalog, read_rules
from test_p2_income import plan as household_plan
from test_hosted import activate, WRITE, PASSWORD


def spending(**changes):
    return SpendingPlan.model_validate(
        dict(
            version=1,
            income_revision=str(uuid4()),
            workspace_revision=None,
            assumption_set=default_set().model_dump(mode="json"),
            living=dict(
                monthly_total_krw=1000,
                monthly_essential_krw=700,
                shape="smile",
                slow_age=75,
                late_age=85,
                slow_change_bps=-100,
                late_change_bps=0,
                survivor_ratio_bps=6600,
            ),
        )
        | changes
    )


def household():
    return household_plan(
        as_of="2024-01-01",
        self_person={"birth_year": 1964, "retirement_age": 60, "end_age": 95},
        spouse={"birth_year": 1966, "retirement_age": 60, "end_age": 95},
    )


def test_smile_boundaries_real_nominal_and_single_inflation_source():
    p = spending()
    source = household()
    before = deepcopy(source.model_dump())
    result = evaluate_spending(p, source)
    rows = result["scenarios"][0]["rows"]
    first = rows[0]
    assert first["total_real_krw"] == 12000 and first["total_nominal_krw"] == 12000
    age75 = next(r for r in rows if r["self_age"] == 75)
    assert age75["stage"] == "slow_go" and age75["total_real_krw"] == 12000
    age76 = next(r for r in rows if r["self_age"] == 76)
    assert age76["total_real_krw"] == 11880
    assert age76["total_nominal_krw"] == round(11880 * 1.02**16)
    assert result["inflation"]["source"] == "P1_assumption_snapshot"
    p.inflation_override_bps = 300
    override = evaluate_spending(p, source)
    assert override["inflation"]["effective_bps"] == 300
    assert override["inflation"]["p2_combined_override_bps"] == 300
    assert source.model_dump() == before


def test_survival_and_longevity_share_p2_without_mutation():
    source = household()
    source.spouse.death_age_scenario = 65
    source.spouse.survivor_reduction_bps = 5000
    p = spending(
        living={
            "monthly_total_krw": 1000,
            "monthly_essential_krw": 700,
            "shape": "flat",
            "survivor_ratio_bps": 6600,
        }
    )
    result = evaluate_spending(p, source)
    assert (
        next(r for r in result["scenarios"][0]["rows"] if r["year"] == 2031)[
            "total_real_krw"
        ]
        == 7920
    )
    assert [s["end_year"] for s in result["scenarios"]] == [2061, 2056, 2061, 2066]
    assert source.self_person.end_age == 95
    p.living.survivor_ratio_bps = None
    assert (
        next(
            r
            for r in evaluate_spending(p, source)["scenarios"][0]["rows"]
            if r["year"] == 2031
        )["total_real_krw"]
        is None
    )
    p.living.death_order = "self_first"
    with pytest.raises(HTTPException):
        evaluate_spending(p, source)


def test_unknown_values_and_itemized_validation():
    p = spending(living={"shape": "flat"})
    assert (
        evaluate_spending(p, household())["scenarios"][0]["rows"][0]["total_real_krw"]
        is None
    )
    with pytest.raises(ValidationError):
        spending(living={"monthly_total_krw": 100, "monthly_essential_krw": 101})
    p = spending(
        living={
            "mode": "items",
            "shape": "flat",
            "items": [
                {"kind": "food", "monthly_krw": 700},
                {"kind": "travel", "monthly_krw": 300},
            ],
        }
    )
    assert (
        evaluate_spending(p, household())["scenarios"][0]["rows"][0][
            "real_discretionary_krw"
        ]
        == 3600
    )
    with pytest.raises(ValidationError):
        SpendingPlan.model_validate(p.model_dump() | {"version": True})


def test_proposals_are_in_registry_but_never_activated(monkeypatch):
    monkeypatch.delenv("WEALTHLENS_TAX_CATALOG", raising=False)
    catalog = read_catalog()
    assert catalog["status"] == "missing_catalog" and read_rules() == []
    assert all(p.status == "needs_rule" for p in catalog["proposals"])
    assert any(p.year == 2024 for p in catalog["proposals"])


def test_spending_storage_owner_revisions_and_delete(hosted_database):
    a = activate(hosted_database, "spending@example.org")
    b = activate(hosted_database, "spending-other@example.org")
    saved = a.put(
        "/api/v1/income-plan",
        headers=WRITE,
        json={"revision": None, "plan": household().model_dump(mode="json")},
    ).json()
    p = spending(income_revision=saved["revision"])
    body = p.model_dump(mode="json")
    assert (
        b.post("/api/v1/spending-plan/preview", headers=WRITE, json=body).status_code
        == 409
    )
    preview = a.post("/api/v1/spending-plan/preview", headers=WRITE, json=body)
    assert preview.status_code == 200, preview.text
    assert a.get("/api/v1/spending-plan").json()["plan"] is None
    written = a.put(
        "/api/v1/spending-plan", headers=WRITE, json={"revision": None, "plan": body}
    )
    assert written.status_code == 200, written.text
    assert (
        a.put(
            "/api/v1/spending-plan",
            headers=WRITE,
            json={"revision": None, "plan": body},
        ).status_code
        == 409
    )
    assert (
        a.get("/api/v1/spending-plan/export").json()["plan"] == written.json()["plan"]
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
            db.execute(
                "SELECT count(*) AS n FROM wealthlens.spending_plans"
            ).fetchone()["n"]
            == 0
        )


def test_medical_growth_care_duration_and_toggle():
    p = spending(
        living={
            "monthly_total_krw": 1000,
            "monthly_essential_krw": 700,
            "shape": "flat",
        },
        health={
            "enabled": True,
            "medical_spread_bps": 100,
            "bands": [
                {
                    "person": "household",
                    "from_age": 0,
                    "until_age": 120,
                    "monthly_krw": 100,
                }
            ],
            "care_events": [
                {
                    "id": str(uuid4()),
                    "enabled": True,
                    "person": "self",
                    "kind": "facility",
                    "start_age": 61,
                    "duration_months": 15,
                    "monthly_copay_krw": 200,
                    "monthly_noncovered_krw": 50,
                }
            ],
        },
    )
    rows = evaluate_spending(p, household())["scenarios"][0]["rows"]
    assert rows[0]["nominal_components_krw"]["medical"] == 1200
    assert rows[1]["nominal_components_krw"]["medical"] == 1236
    assert rows[1]["nominal_components_krw"]["care"] == 3090
    assert rows[2]["nominal_components_krw"]["care"] == round(250 * 3 * 1.03**2)
    assert rows[3]["nominal_components_krw"]["care"] == 0
    p.health.care_events[0].enabled = False
    assert (
        evaluate_spending(p, household())["scenarios"][0]["rows"][1][
            "nominal_components_krw"
        ]["care"]
        == 0
    )


def test_housing_separation_and_jeonse_deposit_is_not_added():
    from test_p1_analysis import v2
    from app.ledger_v2 import WorkspaceV2

    raw = v2()
    raw["as_of"] = "2024-01-01"
    raw["journal"] = []
    raw["deposits"] = []
    raw["assets"] = raw["assets"][:1]
    raw["assets"][0].update(
        asset_class="real_estate_primary", valuation_date="2024-01-01"
    )
    book = WorkspaceV2.model_validate(raw)
    p = spending(
        living={
            "monthly_total_krw": 1000,
            "monthly_essential_krw": 700,
            "included_housing_krw": 400,
            "shape": "flat",
        },
        housing={
            "enabled": True,
            "mode": "own",
            "home_asset_id": str(book.assets[0].id),
            "annual_property_tax_krw": 0,
            "annual_comprehensive_tax_krw": 0,
            "monthly_management_krw": 400,
            "annual_repairs_krw": 0,
        },
    )
    result = evaluate_spending(p, household(), book)
    assert result["scenarios"][0]["rows"][0]["total_real_krw"] == 12000
    assert (
        result["scenarios"][0]["rows"][0]["nominal_components_krw"]["housing"] == 4800
    )
    p.living.included_housing_is_rent = True
    with pytest.raises(HTTPException):
        evaluate_spending(p, household(), book)
    raw["assets"][0]["asset_class"] = "alternative"
    book = WorkspaceV2.model_validate(raw)
    p = spending(
        living={
            "monthly_total_krw": 1000,
            "monthly_essential_krw": 700,
            "shape": "flat",
        },
        housing={
            "enabled": True,
            "mode": "jeonse",
            "deposit_asset_id": str(book.assets[0].id),
            "opportunity_rate_bps": 200,
            "monthly_management_krw": 0,
        },
    )
    result = evaluate_spending(p, household(), book)
    assert result["housing_reference"]["added_assets_krw"] == 0
    assert result["scenarios"][0]["rows"][0]["housing_opportunity_cost_krw"] == 80000
    assert result["scenarios"][0]["rows"][0]["total_nominal_krw"] == 12000


def test_rent_inflates_premiums_expire_and_unbudgeted_medical_is_unknown():
    p = spending(
        living={
            "monthly_total_krw": 1000,
            "monthly_essential_krw": 700,
            "shape": "flat",
        },
        housing={
            "enabled": True,
            "mode": "rent",
            "monthly_rent_krw": 100,
            "monthly_management_krw": 0,
            "deposit_krw": 0,
        },
        health={
            "premiums": [
                {
                    "id": str(uuid4()),
                    "name": "합성 보험",
                    "from_year": 2024,
                    "until_year": 2024,
                    "monthly_krw": 20,
                }
            ]
        },
    )
    rows = evaluate_spending(p, household())["scenarios"][0]["rows"]
    assert rows[0]["nominal_components_krw"]["insurance"] == 240
    assert rows[1]["nominal_components_krw"]["insurance"] == 0
    assert rows[1]["nominal_components_krw"]["housing"] == 1224
    p.health.enabled = True
    p.health.medical_spread_bps = 100
    assert (
        evaluate_spending(p, household())["scenarios"][0]["rows"][0][
            "total_nominal_krw"
        ]
        is None
    )
