from copy import deepcopy
import json
from uuid import uuid4
import pytest
from pydantic import ValidationError
from app.ledger import Workspace, ledger_summary
from app.ledger_migration import migrate_v1_to_v2
from app.ledger_v2 import WorkspaceV2
from test_hosted import PASSWORD, WRITE, activate, workbook


@pytest.mark.parametrize(
    "kind",
    [
        "cash",
        "deposit",
        "bond",
        "equity",
        "fund",
        "pension",
        "alternative",
        "property",
        "insurance",
    ],
)
def test_mapping_and_invariants(kind):
    data = workbook()
    data["assets"][0]["type"] = kind
    original = deepcopy(data)
    converted, report = migrate_v1_to_v2(data)
    assert data == original
    old = Workspace.model_validate(data)
    assert ledger_summary(old) == ledger_summary(converted)
    assert (
        old.model_dump(mode="json")["journal"]
        == converted.model_dump(mode="json")["journal"]
    )
    assert [a.id for a in old.assets] == [a.id for a in converted.assets]
    assert [a.bucket_id for a in old.assets] == [a.bucket_id for a in converted.assets]
    assert converted.assets[0].legacy_type == kind
    if kind in ("equity", "fund", "pension", "property", "bond"):
        assert converted.assets[0].asset_class == "unclassified"
        assert converted.assets[0].classification_confidence == "needs_review"
    assert report["net_worth_delta_krw"] == 0 and report["losses"] == []


def test_missing_fx_and_contracts():
    data = workbook()
    data["assets"][1]["quote"] = None
    converted, report = migrate_v1_to_v2(data)
    assert ledger_summary(converted)["net_worth_krw"] is None
    assert report["net_worth_delta_krw"] is None
    assert converted.assets[2].asset_class == "time_deposit"
    data["deposits"][0]["monthly_contribution_krw"] = 1
    assert migrate_v1_to_v2(data)[0].assets[2].asset_class == "installment_savings"
    data["deposits"] = []
    assert (
        migrate_v1_to_v2(data)[0].assets[2].classification_confidence == "needs_review"
    )


def test_new_validation():
    data = migrate_v1_to_v2(workbook())[0].model_dump(mode="json")
    for patch in (
        {"asset_class": "global_equity", "subclass": "crypto"},
        {"linked_liability_id": str(uuid4())},
        {"lookthrough_allocations": [{"asset_class": "cash", "weight_bps": 9000}]},
    ):
        invalid = deepcopy(data)
        invalid["assets"][0].update(patch)
        with pytest.raises(ValidationError):
            WorkspaceV2.model_validate(invalid)


def test_preview_save_raw_and_downgrade(hosted_database):
    client = activate(hosted_database, "v2@example.org")
    other = activate(hosted_database, "v2-other@example.org")
    saved = client.put(
        "/api/v1/workspace",
        headers=WRITE,
        json={"revision": None, "workspace": workbook()},
    ).json()
    assert (
        other.post(
            "/api/v1/workspace/migrate",
            headers=WRITE,
            json={"revision": saved["revision"]},
        ).status_code
        == 409
    )
    response = client.post(
        "/api/v1/workspace/migrate", headers=WRITE, json={"revision": saved["revision"]}
    )
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/workspace").json() == saved
    v2 = response.json()["workspace"]
    v2["assets"][0]["details"]["exchange"] = "synthetic-only"
    response = client.put(
        "/api/v1/workspace",
        headers=WRITE,
        json={"revision": saved["revision"], "workspace": v2},
    )
    assert response.status_code == 200, response.text
    latest = response.json()
    assert latest["workspace"]["assets"][0]["details"]["exchange"] == "synthetic-only"
    assert (
        client.put(
            "/api/v1/workspace",
            headers=WRITE,
            json={"revision": saved["revision"], "workspace": v2},
        ).status_code
        == 409
    )
    assert (
        client.put(
            "/api/v1/workspace",
            headers=WRITE,
            json={"revision": latest["revision"], "workspace": saved["workspace"]},
        ).status_code
        == 409
    )
    raw = client.post(
        "/api/v1/workspace/raw",
        headers=WRITE,
        json={"password": PASSWORD, "revision": saved["revision"]},
    )
    assert raw.json()["workspace"] == saved["workspace"]
    export = client.post(
        "/api/v1/workspace/export",
        headers=WRITE,
        json={"password": PASSWORD, "workspace": v2},
    ).json()
    assert (
        export["metadata"]["schema_version"] == 2 and export["metadata"]["exported_at"]
    )
    assert export["metadata"]["app_version"]


def test_maximum_roundtrip():
    from max_ledger import maximal_workbook, conservative_bound
    from app.hosted_boundary import LEDGER_BODY_LIMIT

    converted, _ = migrate_v1_to_v2(maximal_workbook())
    encoded = json.dumps(
        converted.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":")
    )
    assert WorkspaceV2.model_validate_json(encoded) == converted
    bound = (
        conservative_bound() + 200 * 6144 + 100 * 2048 + 200 * 1024 + 100 * 128 + 512
    )
    assert len(encoded.encode()) < bound < LEDGER_BODY_LIMIT


def test_full_optional_fields_fit_additive_budget():
    from app.ledger_v2 import AssetDetails

    base = migrate_v1_to_v2(workbook())[0].model_dump(mode="json")
    asset = base["assets"][0]
    asset.update(
        asset_class="mixed_fund",
        subclass="balanced",
        cost_basis_krw=100_000_000_000,
        acquired_at="2020-01-01",
        income_yield_bps=10000,
        annual_fee_bps=10000,
        sale_cost_bps=10000,
        sale_delay_months=1200,
        liquidity_override="LX",
        lookthrough_allocations=[
            {
                "asset_class": "global_equity",
                "subclass": "equity_fund",
                "weight_bps": 714,
            }
            for _ in range(13)
        ]
        + [
            {
                "asset_class": "global_equity",
                "subclass": "equity_fund",
                "weight_bps": 718,
            }
        ],
    )
    asset["details"] = AssetDetails(
        security_code='"' * 120,
        exchange='"' * 120,
        withholding_country="ZZ",
        bond_maturity="9999-12-31",
        ytm_bps=3000,
        duration_band="intermediate",
        fx_hedged=False,
        tdf_target_year=9999,
        estimated_value_krw=100_000_000_000,
        downsizing_year=9999,
        replacement_housing_krw=100_000_000_000,
        monthly_rent_krw=100_000_000_000,
        vacancy_bps=10000,
        monthly_management_krw=100_000_000_000,
        surrender_value_krw=100_000_000_000,
        premiums_paid_krw=100_000_000_000,
        insurance_maturity="9999-12-31",
    ).model_dump(mode="json")
    WorkspaceV2.model_validate(base)
    legacy = set(Workspace.model_fields["assets"].annotation.__args__[0].model_fields)
    extra = {key: value for key, value in asset.items() if key not in legacy}
    assert (
        len(json.dumps(extra, ensure_ascii=True, separators=(",", ":")).encode()) < 6144
    )


def test_maximum_server_preview_and_v2_roundtrip(hosted_database):
    from max_ledger import maximal_workbook

    client = activate(hosted_database, "v2-max@example.org")
    data = maximal_workbook()
    preview = client.post(
        "/api/v1/workspace/migrate",
        headers=WRITE,
        json={"revision": None, "workspace": data},
    )
    assert preview.status_code == 200, preview.text[:400]
    converted = preview.json()["workspace"]
    assert client.get("/api/v1/workspace").json()["workspace"] is None
    result = client.put(
        "/api/v1/workspace",
        headers=WRITE,
        json={"revision": None, "workspace": converted},
    )
    assert result.status_code == 200, result.text[:400]
    assert client.get("/api/v1/workspace").json()["workspace"] == converted


def test_unknown_bases_are_null_gains_may_be_losses_and_v2_is_not_remigrated():
    converted, _ = migrate_v1_to_v2(workbook())
    assert converted.accounts[0].contribution_basis.credited_principal_krw is None
    document = converted.model_dump(mode="json")
    document["accounts"][0]["contribution_basis"]["estimated_gains_krw"] = -100
    assert (
        WorkspaceV2.model_validate(document)
        .accounts[0]
        .contribution_basis.estimated_gains_krw
        == -100
    )
    document["accounts"][0]["contribution_basis"]["credited_principal_krw"] = -1
    with pytest.raises(ValidationError):
        WorkspaceV2.model_validate(document)
    with pytest.raises(ValueError):
        migrate_v1_to_v2(converted)


def test_deposit_valuation_may_include_interest_beyond_paid_principal():
    converted, _ = migrate_v1_to_v2(workbook())
    document = converted.model_dump(mode="json")
    document["deposits"][0].update(
        principal_krw=9_999_999, accumulated_contributions_krw=9_999_999
    )
    assert WorkspaceV2.model_validate(document).assets[2].minor_value == 10_000_000
