from datetime import date
from decimal import Decimal
from uuid import UUID
from app.transaction_model import Mark
from uuid import uuid4
import pytest
from app.transaction_apply import apply_ledger
from app.transaction_engine import replay, TransactionError
from test_p6_transactions import fixture, trade
from test_hosted import activate, WRITE, PASSWORD
from test_workspace_recovery import put


def test_explicit_apply_previews_and_atomically_connects_p1_basis_cash_and_p4(
    hosted_database,
):
    b, p = fixture()
    b.assets[1].cost_basis_krw = 100
    c = activate(hosted_database, "p6-apply@example.org")
    saved = put(c, None, b.model_dump(mode="json")).json()
    p.trades = [trade(b)]
    p.valuation_choice = "transactions"
    body = {
        "revision": None,
        "ledger_revision": saved["revision"],
        "plan": p.model_dump(mode="json"),
    }
    preview = c.post("/api/v1/transactions/preview", headers=WRITE, json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["result"]["ledger_effect"]["changes"]
    assert c.get("/api/v1/workspace").json()["revision"] == saved["revision"]
    body["expected_digest"] = preview.json()["digest"]
    committed = c.post("/api/v1/transactions/commit", headers=WRITE, json=body)
    assert committed.status_code == 200, committed.text
    committed = committed.json()
    assert committed["ledger_applied"]
    current = c.get("/api/v1/workspace").json()
    assert current["revision"] != saved["revision"]
    first = next(
        a for a in current["workspace"]["assets"] if a["id"] == str(b.assets[0].id)
    )
    assert (
        first["minor_value"] == 120
        and first["cost_basis_krw"] == 120
        and "quantity" not in first
    )
    assert c.get("/api/v1/transactions").json()["ledger_changed"] is False
    old = c.post(
        "/api/v1/workspace/raw",
        headers=WRITE,
        json={"password": PASSWORD, "revision": saved["revision"]},
    )
    assert old.json()["workspace"] == saved["workspace"]
    from test_p4_report import source_plan
    from app.income_plan import IncomePlan
    from app.spending_plan import SpendingPlan
    from app.ledger_v2 import WorkspaceV2
    from app.simulation_compile import CompileRequest, compile_plan

    source = source_plan().provenance.source_snapshot
    household = IncomePlan.model_validate(source["original_household"])
    household.as_of = b.as_of
    spending = SpendingPlan.model_validate(source["spending_plan"])
    request = CompileRequest(
        ledger_revision=uuid4(),
        income_revision=uuid4(),
        spending_revision=uuid4(),
        paths=1000,
        tax={"enabled": False},
    )
    forecast = compile_plan(
        request, WorkspaceV2.model_validate(current["workspace"]), household, spending
    )
    assert (
        next(
            cell for cell in forecast.cells if str(b.assets[0].id) in cell.source_ids
        ).cost_basis_krw
        == 120
    )
    h_saved = c.put(
        "/api/v1/income-plan",
        headers=WRITE,
        json={"revision": None, "plan": household.model_dump(mode="json")},
    )
    assert h_saved.status_code == 200, h_saved.text
    spending.income_revision = UUID(h_saved.json()["revision"])
    spending.workspace_revision = UUID(current["revision"])
    sp_saved = c.put(
        "/api/v1/spending-plan",
        headers=WRITE,
        json={"revision": None, "plan": spending.model_dump(mode="json")},
    )
    assert sp_saved.status_code == 200, sp_saved.text
    compiled = c.post(
        "/api/v1/simulation/compile",
        headers=WRITE,
        json={
            "ledger_revision": current["revision"],
            "income_revision": h_saved.json()["revision"],
            "spending_revision": sp_saved.json()["revision"],
            "paths": 1000,
            "tax": {"enabled": False},
        },
    )
    assert compiled.status_code == 200, compiled.text
    pointer = compiled.json()["plan"]["provenance"]["source_snapshot"][
        "transaction_cost_source"
    ]
    assert pointer["transaction_revision"] == committed["revision"]
    assert pointer["historical_income_added_to_forecast"] is False


def test_missing_mark_never_overwrites_manual_and_expired_duplicate_backup_is_repinned(
    hosted_database,
):
    b, p = fixture()
    c = activate(hosted_database, "p6-repin@example.org")
    saved = put(c, None, b.model_dump(mode="json")).json()
    p.trades = [trade(b)]
    body = {
        "revision": None,
        "ledger_revision": saved["revision"],
        "plan": p.model_dump(mode="json"),
    }
    preview = c.post("/api/v1/transactions/preview", headers=WRITE, json=body).json()
    body["expected_digest"] = preview["digest"]
    committed = c.post("/api/v1/transactions/commit", headers=WRITE, json=body).json()
    with hosted_database.connect() as db:
        db.execute(
            "UPDATE wealthlens.workspace_history SET archived_at=now()-interval '31 days'"
        )
    p.marks = []
    p.valuation_choice = "transactions"
    body = {
        "revision": committed["revision"],
        "ledger_revision": saved["revision"],
        "plan": p.model_dump(mode="json"),
    }
    assert (
        c.post("/api/v1/transactions/preview", headers=WRITE, json=body).status_code
        == 422
    )
    assert c.get("/api/v1/workspace").json()["revision"] == saved["revision"]
    p.marks = [Mark(asset_id=b.assets[0].id, unit_price=Decimal("10"))]
    from app.transaction_model import TransactionPlan

    body["plan"] = TransactionPlan.model_validate(p.model_dump(mode="json")).model_dump(
        mode="json"
    )
    preview = c.post("/api/v1/transactions/preview", headers=WRITE, json=body)
    assert preview.status_code == 200, preview.text
    body["expected_digest"] = preview.json()["digest"]
    assert (
        c.post("/api/v1/transactions/commit", headers=WRITE, json=body).status_code
        == 200
    )
    raw = c.post(
        "/api/v1/workspace/raw",
        headers=WRITE,
        json={"password": PASSWORD, "revision": saved["revision"]},
    )
    assert raw.status_code == 200 and raw.json()["workspace"] == saved["workspace"]


def test_complete_maturity_closes_current_contract_without_losing_recorded_cash_flow():
    from app.ledger_v2 import DepositV2

    b, p = fixture()
    a = b.assets[0]
    a.type = "deposit"
    a.asset_class = "time_deposit"
    a.valuation_date = date(2026, 11, 30)
    b.deposits = [
        DepositV2(
            asset_id=a.id,
            opens=date(2025, 1, 1),
            matures=date(2026, 11, 30),
            annual_rate_bps=500,
            interest_payment="maturity",
        )
    ]
    p.positions[0].quantity = Decimal(100)
    p.marks[0].unit_price = Decimal(1)
    p.trades = [
        trade(
            b,
            "deposit_maturity",
            asset_id=a.id,
            amount_minor=100,
            interest_minor=10,
            tax_minor=2,
            traded_on="2026-11-30",
        )
    ]
    result = replay(p, b)
    proposed, changes, _, retired = apply_ledger(p, result, b)
    assert proposed.deposits == [] and proposed.assets[-1].minor_value == 708
    assert any(r["field"] == "completed_contract" for r in changes)
    assert retired[str(a.id)]["matures"] == "2026-11-30"
    p.trades[0].voided = True
    corrected_result = replay(p, proposed)
    corrected_result["retired_deposit_contracts"] = retired
    corrected, corrected_changes, _, remaining = apply_ledger(
        p, corrected_result, proposed
    )
    assert corrected.deposits[0].model_dump() == b.deposits[0].model_dump()
    assert not remaining
    assert any(r["field"] == "restored_contract" for r in corrected_changes)


def test_journal_links_are_owner_ledger_refs_and_legacy_values_still_work():
    from app.ledger import Workspace, Account, Asset, Bucket

    b, p = fixture()
    p.positions[0].journal_ids = [uuid4()]
    with pytest.raises(TransactionError, match="저널"):
        replay(p, b)
    p.positions[0].journal_ids = []
    p.trades = [trade(b)]
    document = b.model_dump(mode="json")
    document["version"] = 1
    document["accounts"] = [
        {k: v for k, v in a.items() if k in Account.model_fields}
        for a in document["accounts"]
    ]
    document["assets"] = [
        {k: v for k, v in a.items() if k in Asset.model_fields}
        for a in document["assets"]
    ]
    document["buckets"] = [
        {k: v for k, v in a.items() if k in Bucket.model_fields}
        for a in document["buckets"]
    ]
    old = Workspace.model_validate(document)
    proposed, _, notes, _ = apply_ledger(p, replay(p, old), old)
    assert proposed.version == 1 and proposed.assets[0].minor_value == 120
    assert any("v1" in n for n in notes)


def test_saved_asset_journal_versions_owner_isolation_and_draft_export(hosted_database):
    from app.ledger import JournalEntry

    b, p = fixture()
    jid = uuid4()
    entry = JournalEntry(
        id=jid,
        version=1,
        title="합성 가설",
        hypothesis="합성 근거",
        revisit_condition="합성 조건",
        as_of=p.as_of,
        conclusion="open",
    )
    b.journal = [entry, entry.model_copy(update={"version": 2, "title": "합성 후속"})]
    p.positions[0].journal_ids = [jid]
    p.trades = [trade(b, journal_ids=[jid])]
    client = activate(hosted_database, "p6-links@example.org")
    other = activate(hosted_database, "p6-other@example.org")
    saved = put(client, None, b.model_dump(mode="json")).json()
    other_book, _ = fixture()
    put(other, None, other_book.model_dump(mode="json"))
    body = {
        "revision": None,
        "ledger_revision": saved["revision"],
        "plan": p.model_dump(mode="json"),
    }
    preview = client.post(
        "/api/v1/transactions/preview", headers=WRITE, json=body
    ).json()
    body["expected_digest"] = preview["digest"]
    commit = client.post("/api/v1/transactions/commit", headers=WRITE, json=body).json()
    detail = client.get(f"/api/v1/transactions/assets/{b.assets[0].id}")
    assert detail.status_code == 200 and len(detail.json()["journals"]) == 2
    assert len(detail.json()["trades"]) == 1
    assert other.get(f"/api/v1/transactions/assets/{b.assets[0].id}").status_code == 404
    body.update(revision=commit["revision"], plan=commit["plan"])
    unchanged = client.post(
        "/api/v1/transactions/preview", headers=WRITE, json=body
    ).json()
    assert unchanged["change_counts"]["edited"] == 0
    assert (
        unchanged["plan"]["trades"][0]["updated_at"]
        == commit["plan"]["trades"][0]["updated_at"]
    )
    for password, status in [("wrong", 403), (PASSWORD, 200)]:
        exported = client.post(
            "/api/v1/transactions/export",
            headers=WRITE,
            json={
                "password": password,
                "basis": "draft",
                "draft": p.model_dump(mode="json"),
            },
        )
        assert exported.status_code == status
        if status == 200:
            assert exported.json()["metadata"]["basis"] == "draft"
            assert exported.json()["transactions"]["revision"] is None


def test_applied_maturity_correction_restores_retained_terms_through_api(
    hosted_database,
):
    from app.ledger_v2 import DepositV2

    b, p = fixture()
    a = b.assets[0]
    a.type = "deposit"
    a.asset_class = "time_deposit"
    a.valuation_date = date(2026, 11, 30)
    b.deposits = [
        DepositV2(
            asset_id=a.id,
            opens=date(2025, 1, 1),
            matures=date(2026, 11, 30),
            annual_rate_bps=500,
            interest_payment="maturity",
        )
    ]
    p.positions[0].quantity = Decimal(100)
    p.marks[0].unit_price = Decimal(1)
    p.valuation_choice = "transactions"
    p.trades = [
        trade(
            b,
            "deposit_maturity",
            asset_id=a.id,
            amount_minor=100,
            traded_on="2026-11-30",
        )
    ]
    c = activate(hosted_database, "p6-contract-correction@example.org")
    saved = put(c, None, b.model_dump(mode="json")).json()
    body = {
        "revision": None,
        "ledger_revision": saved["revision"],
        "plan": p.model_dump(mode="json"),
    }

    def commit():
        preview = c.post("/api/v1/transactions/preview", headers=WRITE, json=body)
        assert preview.status_code == 200, preview.text
        body["expected_digest"] = preview.json()["digest"]
        response = c.post("/api/v1/transactions/commit", headers=WRITE, json=body)
        assert response.status_code == 200, response.text
        return response.json()

    first = commit()
    assert not c.get("/api/v1/workspace").json()["workspace"]["deposits"]
    assert (
        first["result"]["retired_deposit_contracts"][str(a.id)]["annual_rate_bps"]
        == 500
    )
    body.update(
        revision=first["revision"],
        ledger_revision=first["ledger_revision"],
        plan=first["plan"],
    )
    body["plan"]["trades"][0]["voided"] = True
    second = commit()
    assert not second["result"]["retired_deposit_contracts"]
    assert (
        c.get("/api/v1/workspace").json()["workspace"]["deposits"]
        == b.model_dump(mode="json")["deposits"]
    )
