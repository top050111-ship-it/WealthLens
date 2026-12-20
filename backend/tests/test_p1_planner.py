from copy import deepcopy
from uuid import uuid4
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from app.planner import Quick, Preview, quick_workspace, adapt
from app.assumptions import default_set
from app.ledger_v2 import WorkspaceV2
from app.forecast import run_forecast
from test_p1_analysis import v2
from test_hosted import activate, WRITE


def quick_input():
    return dict(
        as_of="2026-12-20",
        financial_total_krw=100_000_000,
        owns_home=True,
        home_value_krw=50_000_000,
        financial_includes_home=True,
        pension_balance_krw=10_000_000,
        financial_includes_pension=True,
        debt_total_krw=5_000_000,
        allocation_bps=[2000, 3000, 2000, 3000],
        timing=dict(
            retirement_in_years=1,
            retirement_years=1,
            monthly_saving_krw=1000,
            monthly_spending_krw=1000,
        ),
    )


def test_quick_denominator_and_detailed_transition_preserve_values():
    data = Quick.model_validate(quick_input())
    assert data.general_total() == 40_000_000
    book = quick_workspace(data)
    assert sum(a.minor_value for a in book.assets) == 100_000_000
    assert all(a.classification_source == "quick_preset" for a in book.assets)
    assert [
        a.classification_confidence
        for a in book.assets
        if a.asset_class == "unclassified"
    ] == ["needs_review"]
    preview = Preview(workspace=book, timing=data.timing, assumption_set=default_set())
    result = adapt(preview, "quick")
    assert sum(a.initial_krw for a in result["forecast"].assets) == 35_000_000
    assert sum(r["value_krw"] for r in result["excluded"]) == 60_000_000
    assert result["analysis"]["net_worth_krw"] == 95_000_000
    source = deepcopy(book.model_dump())
    detailed = adapt(preview)
    assert (
        detailed["forecast"].assets == result["forecast"].assets
        and book.model_dump() == source
    )
    flows = result["forecast"].cashflows
    assert flows[0].ends == 12 and flows[1].starts == 13
    assert (
        run_forecast(result["forecast"])["input_context"]["ledger_as_of"]
        == "2026-12-20"
    )
    for includes_home, includes_pension, total in [
        (False, False, 160_000_000),
        (True, False, 110_000_000),
        (False, True, 150_000_000),
    ]:
        q = Quick.model_validate(
            quick_input()
            | dict(
                financial_includes_home=includes_home,
                financial_includes_pension=includes_pension,
            )
        )
        assert sum(a.minor_value for a in quick_workspace(q).assets) == total


def test_quick_rejects_double_count_negative_and_bad_weight():
    for patch in (
        {"allocation_bps": [1000] * 4},
        {"financial_total_krw": 1},
        {"debt_total_krw": -1},
        {"owns_home": False},
        {"home_value_krw": None},
    ):
        with pytest.raises(ValidationError):
            Quick.model_validate(quick_input() | patch)


def test_home_only_never_masks_depletion_and_no_auto_save(hosted_database):
    client = activate(hosted_database, "quick@example.org")
    data = quick_input() | dict(
        financial_total_krw=50_000_000,
        pension_balance_krw=0,
        debt_total_krw=0,
        timing=dict(
            retirement_in_years=0, retirement_years=1, monthly_spending_krw=100
        ),
    )
    response = client.post("/api/v1/planner/quick", headers=WRITE, json=data)
    assert response.status_code == 200, response.text
    from app.forecast import Forecast

    forecast = Forecast.model_validate(response.json()["forecast"])
    assert run_forecast(forecast)["fully_funded_paths"] == 0
    assert client.get("/api/v1/workspace").json()["workspace"] is None


def test_missing_assumption_requires_explicit_exclusion_and_early_ack():
    raw = v2()
    raw["deposits"] = []
    raw["liabilities"] = []
    raw["assets"] = raw["assets"][:1]
    raw["assets"][0].update(
        asset_class="alternative",
        subclass="crypto",
        classification_confidence="confirmed",
    )
    request = Preview(
        workspace=WorkspaceV2.model_validate(raw),
        timing=Quick.model_validate(quick_input()).timing,
        assumption_set=default_set(),
    )
    with pytest.raises(HTTPException, match="명시적"):
        adapt(request)
    request.excluded_asset_ids = [request.workspace.assets[0].id]
    assert adapt(request)["excluded"][0]["reasons"] == ["user_excluded"]
    request.early_pension_withdrawal = True
    with pytest.raises(HTTPException, match="명시적"):
        adapt(request)
    request.early_pension_acknowledged = True
    assert adapt(request)["warnings"]
    request.excluded_asset_ids = [uuid4()]
    with pytest.raises(HTTPException):
        adapt(request)


def test_adapter_fees_contracts_lookthrough_and_sales():
    raw = v2()
    raw["liabilities"] = []
    raw["deposits"] = []
    raw["assets"] = raw["assets"][:1]
    raw["assets"][0].update(
        asset_class="mixed_fund",
        classification_confidence="confirmed",
        annual_fee_bps=50,
        lookthrough_allocations=[
            {"asset_class": "kr_equity", "weight_bps": 6000},
            {"asset_class": "kr_bond", "subclass": "long", "weight_bps": 4000},
        ],
    )
    request = Preview(
        workspace=WorkspaceV2.model_validate(raw),
        timing=Quick.model_validate(quick_input()).timing,
        assumption_set=default_set(),
    )
    plan = adapt(request)["forecast"]
    assert [a.initial_krw for a in plan.assets] == [2_400_000, 1_600_000]
    assert [a.annual_return_bps for a in plan.assets] == [600, 330]
    request.workspace.assets[0].details.downsizing_year = 2027
    request.workspace.assets[0].asset_class = "real_estate_primary"
    assert any("대체 주거" in s for s in adapt(request)["warnings"])
    request.workspace.assets[0].details.downsizing_year = 2099
    with pytest.raises(HTTPException, match="매각 연도"):
        adapt(request)


def test_revision_owner_scoping_snapshot_and_limits(hosted_database):
    a = activate(hosted_database, "connect@example.org")
    b = activate(hosted_database, "connect-other@example.org")
    book = quick_workspace(Quick.model_validate(quick_input())).model_dump(mode="json")
    saved = a.put(
        "/api/v1/workspace", headers=WRITE, json={"revision": None, "workspace": book}
    ).json()
    body = dict(
        workspace=book,
        revision=saved["revision"],
        timing=quick_input()["timing"],
        assumption_set=default_set().model_dump(mode="json"),
    )
    assert (
        b.post("/api/v1/planner/preview", headers=WRITE, json=body).status_code == 409
    )
    response = a.post("/api/v1/planner/preview", headers=WRITE, json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    job = a.post("/api/v1/forecasts", headers=WRITE, json=result["forecast"])
    assert job.status_code == 202, job.text
    assert b.get("/api/v1/forecasts/" + job.json()["id"]).status_code == 404
    saved2 = a.put(
        "/api/v1/workspace",
        headers=WRITE,
        json={"revision": saved["revision"], "workspace": book},
    )
    assert saved2.status_code == 200
    assert (
        a.post("/api/v1/planner/preview", headers=WRITE, json=body).status_code == 409
    )
    assert (
        a.get("/api/v1/forecasts/" + job.json()["id"]).json()["input"]["input_context"][
            "ledger_revision"
        ]
        == saved["revision"]
    )
    # Full ledger above 256KiB reaches the bounded preview route rather than hitting the default body limit.
    from max_ledger import maximal_workbook
    from app.ledger_migration import migrate_v1_to_v2

    maximum = migrate_v1_to_v2(maximal_workbook())[0].model_dump(mode="json")
    response = a.post(
        "/api/v1/planner/analyze", headers=WRITE, json={"workspace": maximum}
    )
    assert response.status_code == 422 and "정수 상한" in response.text
    for asset in maximum["assets"]:
        if asset["quote"]:
            asset["quote"]["krw_per_usd"] = "1400"
    response = a.post(
        "/api/v1/planner/analyze", headers=WRITE, json={"workspace": maximum}
    )
    assert response.status_code == 200, response.text[:200]
    assert response.json()["analysis"]["reconciliation"]["balanced"] is True


def test_v2_payment_day_controls_due_contributions():
    data = v2()
    data["as_of"] = "2026-03-15"
    data["journal"] = []
    data["assets"] = [
        data["assets"][2] | {"valuation_date": "2026-03-15", "minor_value": 200}
    ]
    data["deposits"][0].update(
        opens="2026-01-31",
        matures="2026-04-30",
        monthly_contribution_krw=100,
        payment_day=20,
        principal_krw=200,
    )
    book = WorkspaceV2.model_validate(data)
    assert list(book.deposits[0].payment_dates()) == [
        __import__("datetime").date(2026, 2, 20),
        __import__("datetime").date(2026, 3, 20),
        __import__("datetime").date(2026, 4, 20),
    ]
    data["deposits"][0]["payment_day"] = 10
    with pytest.raises(ValidationError):
        WorkspaceV2.model_validate(data)


def test_transient_detail_validation_does_not_require_stored_journal_prefix(
    hosted_database,
):
    client = activate(hosted_database, "transient@example.org")
    stored = client.put(
        "/api/v1/workspace", headers=WRITE, json={"revision": None, "workspace": v2()}
    ).json()
    transient = quick_workspace(Quick.model_validate(quick_input())).model_dump(
        mode="json"
    )
    response = client.post(
        "/api/v1/planner/validate", headers=WRITE, json={"workspace": transient}
    )
    assert response.status_code == 200 and response.json()["journal_conflict"] is False
    assert client.get("/api/v1/workspace").json()["revision"] == stored["revision"]
    assert (
        client.put(
            "/api/v1/workspace",
            headers=WRITE,
            json={"revision": stored["revision"], "workspace": transient},
        ).status_code
        == 409
    )


def test_adapter_refuses_more_than_eight_distinct_sleeves():
    raw = v2()
    original = raw["assets"][0]
    raw["deposits"] = []
    raw["liabilities"] = []
    raw["assets"] = [
        original
        | {
            "id": str(uuid4()),
            "bucket_id": None,
            "asset_class": "kr_equity",
            "classification_confidence": "confirmed",
            "annual_fee_bps": i,
        }
        for i in range(9)
    ]
    request = Preview(
        workspace=WorkspaceV2.model_validate(raw),
        timing=Quick.model_validate(quick_input()).timing,
        assumption_set=default_set(),
    )
    with pytest.raises(HTTPException, match="8개 슬리브"):
        adapt(request)
