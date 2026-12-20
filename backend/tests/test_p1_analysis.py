from copy import deepcopy
from datetime import date
import json
import pytest
from pydantic import ValidationError
from app.assumptions import AssumptionSet, default_set, sensitivity, assumption_warnings
from app.ledger_analysis import analyze, liquidity, split_value, tax_slot
from app.ledger_migration import migrate_v1_to_v2
from app.ledger_v2 import WorkspaceV2, Allocation
from app.tax_rules import read_catalog
from test_hosted import activate, workbook, WRITE


def v2():
    data = migrate_v1_to_v2(workbook())[0].model_dump(mode="json")
    data["accounts"][0].update(type="general", wrapper_type="general")
    return data


def test_versioned_assumptions_and_presets():
    base = default_set()
    original = deepcopy(base.model_dump())
    cautious = sensitivity(base, "conservative")
    assert base.model_dump() == original
    values = {r.key: r for r in cautious.sleeves}
    assert values["kr_equity"].annual_return_bps == 500
    assert values["time_deposit"].annual_return_bps == 280
    assert (
        values["global_bond.hedged"].annual_volatility_bps
        != values["global_bond.unhedged"].annual_volatility_bps
    )
    assert cautious.correlations_bps[1][2] == 8500
    for mode in ("reference", "conservative", "optimistic"):
        assert AssumptionSet.model_validate(sensitivity(base, mode).model_dump())
    custom = base.model_dump()
    custom["sleeves"][3]["annual_return_bps"] = 1300
    assert assumption_warnings(AssumptionSet.model_validate(custom))
    for patch in ({"inflation_bps": -100}, {"inflation_bps": 1001}):
        with pytest.raises(ValidationError):
            AssumptionSet.model_validate(base.model_dump() | patch)
    assert AssumptionSet.model_validate(
        base.model_dump() | {"inflation_bps": -100, "advanced_negative_inflation": True}
    )
    for matrix in (
        [[10000, 9000, 9000], [9000, 10000, -9000], [9000, -9000, 10000]],
        [[10000, 0, 0], [1, 10000, 0], [0, 0, 10000]],
    ):
        with pytest.raises(ValidationError):
            AssumptionSet.model_validate(
                base.model_dump()
                | {
                    "correlation_keys": ["cash", "kr_equity", "global_equity"],
                    "sleeves": base.model_dump()["sleeves"][:1],
                    "correlations_bps": matrix,
                }
            )


def test_three_axes_and_lookthrough_reconcile():
    data = v2()
    data["accounts"][0].update(type="irp", wrapper_type="irp")
    data["assets"][1].update(
        asset_class="global_equity", classification_confidence="confirmed"
    )
    book = WorkspaceV2.model_validate(data)
    report = analyze(book, [])
    assert report["net_worth_krw"] == 20_000_000
    assert report["matrix"]["global_equity"]["irp"] == 7_000_000
    assert report["matrix_total_krw"] == 21_000_000
    assert report["retirement_spendable_assets_krw"] == 0
    assert report["rows"][1]["liquidity"] == "L2"
    assert report["rows"][1]["tax"]["status"] == "needs_rule"
    assert report["rows"][1]["tax"]["cost_basis_status"] == "cost_basis_missing"
    data["assets"][1]["lookthrough_allocations"] = [
        {"asset_class": "kr_equity", "weight_bps": 3333},
        {"asset_class": "global_equity", "weight_bps": 6667},
    ]
    split = analyze(WorkspaceV2.model_validate(data), [])
    assert split["matrix_total_krw"] == report["matrix_total_krw"]
    assert (
        sum(
            split_value(
                7,
                [
                    Allocation(asset_class="cash", weight_bps=3333),
                    Allocation(asset_class="kr_bond", weight_bps=6667),
                ],
            )
        )
        == 7
    )


def test_bucket_and_contract_locks_cannot_be_overridden():
    data = v2()
    data["buckets"][0]["purpose"] = "emergency"
    data["assets"][2]["liquidity_override"] = "L0"
    book = WorkspaceV2.model_validate(data)
    report = analyze(book, [])
    assert report["emergency_buffer_krw"] == 4_000_000
    assert report["rows"][2]["liquidity"] == "L2"
    assert "contract_maturity_lock" in report["rows"][2]["reasons"]
    data["buckets"][0]["purpose"] = "primary_residence"
    assert analyze(WorkspaceV2.model_validate(data), [])["rows"][0]["liquidity"] == "LX"
    level, reasons = liquidity(
        book.assets[2], book.accounts[0], None, book.deposits[0], date(2028, 1, 1)
    )
    assert level == "L0" and reasons == ["matured_cash_transition_pending"]


def test_home_only_and_missing_fx_do_not_fund_retirement():
    data = v2()
    data["deposits"] = []
    data["assets"] = data["assets"][:1]
    data["assets"][0].update(
        asset_class="real_estate_primary", classification_confidence="confirmed"
    )
    report = analyze(WorkspaceV2.model_validate(data), [])
    assert report["net_worth_krw"] == 3_000_000
    assert report["retirement_spendable_assets_krw"] == 0
    assert report["liquid_financial_assets_krw"] == 0
    data = v2()
    data["assets"][1]["quote"] = None
    assert analyze(WorkspaceV2.model_validate(data), [])["net_worth_krw"] is None


def test_existing_tax_catalog_expands_by_scope(tmp_path, monkeypatch):
    common = dict(
        kind="investment",
        id="test-only",
        version="synthetic",
        year=2026,
        effective_from="2026-01-01",
        effective_to="2026-12-31",
        official_source="https://synthetic.go.kr/test",
        legal_basis="Synthetic only",
        verified_at="2026-01-01",
        income_tax_bps=1,
        realized_gain_tax_bps=2,
        asset_class="cash",
        wrapper_type="general",
    )
    records = [common, common | {"id": "test-irp", "wrapper_type": "irp"}]
    file = tmp_path / "tax.json"
    file.write_text(json.dumps(records))
    monkeypatch.setenv("WEALTHLENS_TAX_CATALOG", str(file))
    assert len(read_catalog()["rules"]) == 2
    book = WorkspaceV2.model_validate(v2())
    slot = tax_slot(
        book.assets[0], book.accounts[0], book.as_of, read_catalog()["rules"]
    )
    assert slot["status"] == "available" and slot["after_tax_result"] is None
    assert slot["cost_basis_status"] == "cost_basis_missing"
    file.write_text(json.dumps(records + [common | {"id": "conflict"}]))
    assert read_catalog()["rejected"] == 2


def test_analysis_owner_scope_and_snapshot_storage(hosted_database):
    a = activate(hosted_database, "analysis@example.org")
    b = activate(hosted_database, "analysis-other@example.org")
    saved = a.put(
        "/api/v1/workspace", headers=WRITE, json={"revision": None, "workspace": v2()}
    ).json()
    result = a.get("/api/v1/workspace/analysis")
    assert result.status_code == 200 and result.json()["revision"] == saved["revision"]
    assert b.get("/api/v1/workspace/analysis").status_code == 409
    assert a.get("/api/v1/assumptions").status_code == 200
    invalid = default_set().model_dump(mode="json") | {"inflation_bps": 1001}
    assert (
        a.post("/api/v1/assumptions/validate", headers=WRITE, json=invalid).status_code
        == 422
    )


def test_assumption_snapshot_cache_export_and_delete(hosted_database):
    from test_forecast import example
    from test_hosted import PASSWORD
    from app.forecast_jobs import run_next

    client = activate(hosted_database, "snapshot@example.org")
    data = example() | {"assumption_set": default_set().model_dump(mode="json")}
    first = client.post("/api/v1/forecasts", headers=WRITE, json=data).json()
    assert run_next(hosted_database)
    assert (
        client.get("/api/v1/forecasts/" + first["id"]).json()["result"][
            "assumption_set_version"
        ]
        == data["assumption_set"]["version"]
    )
    data["assumption_set"]["version"] = "synthetic-next"
    second = client.post("/api/v1/forecasts", headers=WRITE, json=data).json()
    assert second["id"] != first["id"]
    original = client.get("/api/v1/forecasts/" + first["id"]).json()
    assert original["input"]["assumption_set"]["version"] != "synthetic-next"
    assert (
        client.request(
            "DELETE",
            "/api/v1/account",
            headers=WRITE,
            json={"password": PASSWORD, "confirmation": "DELETE"},
        ).status_code
        == 204
    )
    with hosted_database.connect() as db:
        assert (
            db.execute("SELECT count(*) AS n FROM wealthlens.forecasts").fetchone()["n"]
            == 0
        )
