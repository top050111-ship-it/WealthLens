from copy import deepcopy
from datetime import date
from decimal import Decimal
from uuid import uuid4
import pytest
from pydantic import ValidationError
from app.transaction_model import TransactionPlan, Trade
from app.transaction_engine import replay, TransactionError
from test_p5_review import book
from test_hosted import activate, WRITE, PASSWORD
from test_workspace_recovery import put


def fixture():
    b = book()
    cash = b.assets[-1]
    stock = b.assets[0]
    p = TransactionPlan(
        opening_date=date(2026, 1, 1),
        as_of=date(2026, 12, 20),
        opening_balances_confirmed=True,
        valuation_choice="manual",
        positions=[{"asset_id": stock.id, "quantity": "10", "cost_basis_krw": 100}],
        cash=[{"cash_asset_id": cash.id, "balance_minor": 600}],
        marks=[{"asset_id": stock.id, "unit_price": "10"}],
    )
    return b, p


def trade(b, kind="buy", **changes):
    stock = b.assets[0]
    cash = b.assets[-1]
    data = {
        "id": uuid4(),
        "kind": kind,
        "account_id": cash.account_id,
        "cash_asset_id": cash.id,
        "traded_on": "2026-02-01",
        "amount_minor": 20,
        "currency": "KRW",
    }
    if kind in ("buy", "sell"):
        data.update(asset_id=stock.id, quantity="2", unit_price="10")
    data.update(changes)
    return Trade.model_validate(data)


def test_average_cost_buy_sell_full_close_and_fee_policy():
    b, p = fixture()
    p.trades = [
        trade(b, fee_minor=2, tax_minor=1),
        trade(
            b,
            "sell",
            quantity="3",
            unit_price="15",
            amount_minor=45,
            fee_minor=1,
            tax_minor=2,
            traded_on="2026-02-02",
        ),
    ]
    r = replay(p, b)
    pos = r["positions"][0]
    assert r["cash"][str(b.assets[-1].id)] == 619
    assert pos["quantity"] == "9" and pos["cost_basis_krw"] == 92
    assert (
        r["realized_gain_known_krw"] == 11 and r["rows"][1]["realized_gain_krw"] == 11
    )
    p.trades.append(
        trade(b, "sell", quantity="9", amount_minor=90, traded_on="2026-02-03")
    )
    r = replay(p, b)
    assert (
        r["positions"][0]["quantity"] == "0"
        and r["positions"][0]["cost_basis_krw"] == 0
    )
    assert r["realized_gain_known_krw"] == 9 and r["fees_krw"] == 3


def test_income_fees_cash_and_void_are_separate_from_price_gains():
    b, p = fixture()
    p.trades = [
        trade(b, "deposit", amount_minor=100),
        trade(b, "withdraw", amount_minor=10),
        trade(b, "dividend", asset_id=b.assets[0].id, amount_minor=20, tax_minor=3),
        trade(b, "interest", amount_minor=10, tax_minor=2),
        trade(b, "fee", amount_minor=5),
    ]
    r = replay(p, b)
    assert r["cash"][str(b.assets[-1].id)] == 710
    assert [i["gross_krw"] for i in r["income_tax_events"]] == [20, 10]
    assert [i["withheld_krw"] for i in r["income_tax_events"]] == [3, 2]
    assert r["realized_gain_known_krw"] == 0
    p.trades[-1].voided = True
    assert replay(p, b)["cash"][str(b.assets[-1].id)] == 715


def test_currency_quantity_cash_and_oversell_fail_closed():
    b, p = fixture()
    with pytest.raises(ValidationError):
        trade(b, quantity="-1")
    with pytest.raises(ValidationError):
        trade(b, amount_minor=21)
    with pytest.raises(ValidationError):
        trade(b, currency="USD")
    p.trades = [trade(b, "sell", quantity="11", amount_minor=110)]
    with pytest.raises(TransactionError, match="초과 매도"):
        replay(p, b)
    p.trades = [trade(b, quantity="100", amount_minor=1000)]
    with pytest.raises(TransactionError, match="현금 부족"):
        replay(p, b)
    p.trades = [trade(b, account_id=b.accounts[1].id)]
    with pytest.raises(TransactionError):
        replay(p, b)


def test_backdated_temporary_gap_requires_explicit_mode_and_final_nonnegative():
    b, p = fixture()
    p.positions[0].quantity = Decimal(0)
    p.positions[0].cost_basis_krw = 0
    p.trades = [
        trade(b, "sell", quantity="2", amount_minor=20, traded_on="2026-02-01"),
        trade(b, quantity="2", amount_minor=20, traded_on="2026-02-02"),
    ]
    with pytest.raises(TransactionError):
        replay(p, b)
    p.allow_backdated_gaps = True
    r = replay(p, b)
    assert r["gaps"] and r["warnings"] and r["positions"][0]["cost_basis_krw"] is None
    p.trades.pop()
    with pytest.raises(TransactionError, match="최종"):
        replay(p, b)


def test_missing_basis_and_unentered_prices_are_not_inferred_from_manual_values():
    b, p = fixture()
    p.positions[0].cost_basis_krw = None
    p.marks = []
    p.trades = [trade(b, "sell")]
    r = replay(p, b)
    assert r["positions"][0]["cost_basis_krw"] is None
    assert r["positions"][0]["calculated_minor_value"] is None
    assert r["rows"][0]["realized_gain_krw"] is None
    assert r["positions"][0]["xirr"] is None and r["positions"][0]["twr"] is None
    assert r["requires_valuation_choice"]
    assert b.assets[0].minor_value == 100


def test_transfer_contract_principal_and_debt_interest():
    from app.ledger_v2 import LiabilityV2

    b, p = fixture()
    other = deepcopy(b.assets[-1])
    other.id = uuid4()
    other.account_id = b.accounts[1].id
    other.minor_value = 0
    b.assets.append(other)
    deposit = deepcopy(b.assets[0])
    deposit.id = uuid4()
    deposit.type = "deposit"
    deposit.asset_class = "time_deposit"
    deposit.minor_value = 100
    b.assets.append(deposit)
    debt = LiabilityV2(
        id=uuid4(),
        name="합성",
        balance_krw=200,
        annual_rate_bps=0,
        monthly_payment_krw=10,
    )
    b.liabilities = [debt]
    # Revalidate explicit typed rows after extending the synthetic fixture.
    p = TransactionPlan.model_validate(
        p.model_dump(mode="json")
        | {
            "cash": [
                {"cash_asset_id": str(b.assets[2].id), "balance_minor": 600},
                {"cash_asset_id": str(other.id), "balance_minor": 0},
            ],
            "positions": [
                p.positions[0].model_dump(mode="json"),
                {"asset_id": str(deposit.id), "quantity": "100", "cost_basis_krw": 100},
            ],
            "liability_balances": {str(debt.id): 200},
        }
    )
    common = {"account_id": b.assets[2].account_id, "cash_asset_id": b.assets[2].id}
    p.trades = [
        trade(b, "transfer", to_cash_asset_id=other.id, amount_minor=50, **common),
        trade(
            b, "deposit_contribution", asset_id=deposit.id, amount_minor=20, **common
        ),
        trade(
            b,
            "deposit_maturity",
            asset_id=deposit.id,
            amount_minor=120,
            interest_minor=10,
            tax_minor=2,
            **common,
        ),
        trade(
            b,
            "debt_repayment",
            liability_id=debt.id,
            amount_minor=100,
            interest_minor=5,
            **common,
        ),
    ]
    r = replay(p, b)
    assert r["cash"][str(b.assets[2].id)] == 553 and r["cash"][str(other.id)] == 50
    assert r["liability_balances"][str(debt.id)] == 100
    assert r["positions"][1]["quantity"] == "0"


def test_foreign_currency_conversion_uses_recorded_quote():
    b, p = fixture()
    b.assets[0].currency = b.assets[-1].currency = "USD"
    p = TransactionPlan.model_validate(
        p.model_dump(mode="json")
        | {
            "cash": [{"cash_asset_id": str(b.assets[-1].id), "balance_minor": 10000}],
            "positions": [
                {"asset_id": str(b.assets[0].id), "quantity": "0", "cost_basis_krw": 0}
            ],
            "marks": [],
        }
    )
    p.trades = [
        trade(
            b,
            quantity="2",
            unit_price="10",
            amount_minor=2000,
            currency="USD",
            quote={
                "krw_per_usd": "1300",
                "as_of": "2026-02-01",
                "source": "https://example.org/synthetic-fx",
                "observed_at": "2026-02-01T06:00:00+00:00",
            },
        )
    ]
    r = replay(p, b)
    assert (
        r["positions"][0]["cost_basis_krw"] == 26000
        and r["cash"][str(b.assets[-1].id)] == 8000
    )


def test_owner_revision_preview_confirmation_backup_and_void_history(hosted_database):
    b, p = fixture()
    client = activate(hosted_database, "p6-owner@example.org")
    other = activate(hosted_database, "p6-other@example.org")
    saved = put(client, None, b.model_dump(mode="json")).json()
    assert client.get("/api/v1/transactions").json()["plan"] is None
    p.trades = [trade(b)]
    request = {
        "revision": None,
        "ledger_revision": saved["revision"],
        "plan": p.model_dump(mode="json"),
    }
    preview = client.post("/api/v1/transactions/preview", headers=WRITE, json=request)
    assert preview.status_code == 200, preview.text
    assert (
        client.post(
            "/api/v1/transactions/commit", headers=WRITE, json=request
        ).status_code
        == 409
    )
    request["expected_digest"] = preview.json()["digest"]
    committed = client.post("/api/v1/transactions/commit", headers=WRITE, json=request)
    assert committed.status_code == 200, committed.text
    result = committed.json()
    assert result["plan"]["trades"][0]["created_at"]
    assert client.get("/api/v1/workspace").json()["workspace"] == saved["workspace"]
    assert client.get("/api/v1/workspace/history").json()["entries"]
    assert (
        client.post(
            "/api/v1/transactions/commit", headers=WRITE, json=request
        ).status_code
        == 409
    )
    put(other, None, book().model_dump(mode="json"))
    assert other.get("/api/v1/transactions").json()["plan"] is None
    assert other.get("/api/v1/transactions/history").json()["entries"] == []
    update = {
        "revision": result["revision"],
        "ledger_revision": saved["revision"],
        "plan": deepcopy(result["plan"]),
    }
    update["plan"]["trades"] = []
    assert (
        client.post(
            "/api/v1/transactions/preview", headers=WRITE, json=update
        ).status_code
        == 422
    )
    update["plan"] = deepcopy(result["plan"])
    update["plan"]["trades"][0]["voided"] = True
    v = client.post("/api/v1/transactions/preview", headers=WRITE, json=update).json()
    update["expected_digest"] = v["digest"]
    assert (
        client.post(
            "/api/v1/transactions/commit", headers=WRITE, json=update
        ).status_code
        == 200
    )
    assert len(client.get("/api/v1/transactions/history").json()["entries"]) == 2
    assert (
        client.post(
            "/api/v1/transactions/export", headers=WRITE, json={"password": "wrong"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/transactions/export", headers=WRITE, json={"password": PASSWORD}
        ).status_code
        == 200
    )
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
            db.execute(
                "SELECT count(*) n FROM wealthlens.transaction_history"
            ).fetchone()["n"]
            == 0
        )


def test_calculated_valuation_overflow_is_not_returned_as_an_inexact_ui_number():
    b, p = fixture()
    p.positions[0].quantity = Decimal("1000000000000000")
    p.marks[0].unit_price = Decimal("1000000000000000")
    with pytest.raises(TransactionError, match="정수 상한"):
        replay(p, b)


@pytest.mark.parametrize("deposit_mode", [False, True])
def test_gap_invalidated_basis_does_not_restart_after_quantity_returns_to_zero(
    deposit_mode,
):
    b, p = fixture()
    p.positions[0].quantity = Decimal(0)
    p.positions[0].cost_basis_krw = 0
    p.allow_backdated_gaps = True
    if deposit_mode:
        b.assets[0].type = "deposit"
        b.assets[0].asset_class = "time_deposit"
        p.trades = [
            trade(b, "deposit_maturity", asset_id=b.assets[0].id, amount_minor=2),
            trade(
                b,
                "deposit_contribution",
                asset_id=b.assets[0].id,
                amount_minor=2,
                traded_on="2026-02-02",
            ),
            trade(
                b,
                "deposit_contribution",
                asset_id=b.assets[0].id,
                amount_minor=1,
                traded_on="2026-02-03",
            ),
        ]
    else:
        p.trades = [
            trade(b, "sell"),
            trade(b, traded_on="2026-02-02"),
            trade(b, quantity="1", amount_minor=10, traded_on="2026-02-03"),
            trade(b, "sell", quantity="1", amount_minor=10, traded_on="2026-02-04"),
        ]
    result = replay(p, b)
    assert result["positions"][0]["cost_basis_krw"] is None
    assert result["missing_cost_basis_assets"] == [str(b.assets[0].id)]
    assert all(
        r["realized_gain_krw"] is None for r in result["rows"] if r["kind"] == "sell"
    )


def test_deposit_buy_and_legacy_type_mismatch_cannot_bypass_class_validation():
    b, p = fixture()
    b.assets[0].asset_class = "time_deposit"
    b.assets[0].type = "deposit"
    p.trades = [trade(b, quantity=".5", unit_price="2", amount_minor=1)]
    with pytest.raises(TransactionError, match="예적금"):
        replay(p, b)
    b, p = fixture()
    b.assets[-1].type = "equity"
    b.assets[0].type = "cash"
    p.trades = [trade(b)]
    assert replay(p, b)["cash"][str(b.assets[-1].id)] == 580


def test_stamped_size_budget_and_expired_history_enforced_without_new_commits(
    hosted_database, monkeypatch
):
    import app.transactions as transactions

    b, p = fixture()
    p.trades = [trade(b)]
    client = activate(hosted_database, "p6-size-retention@example.org")
    saved = put(client, None, b.model_dump(mode="json")).json()
    # Leave less room than the server timestamps add to the accepted document.
    monkeypatch.setattr(
        transactions,
        "MAX_TRANSACTION_BYTES",
        len(transactions.canonical(p.model_dump(mode="json")).encode()) + 5,
    )
    body = {
        "revision": None,
        "ledger_revision": saved["revision"],
        "plan": p.model_dump(mode="json"),
    }
    preview = client.post("/api/v1/transactions/preview", headers=WRITE, json=body)
    assert preview.status_code == 200, preview.text
    body["expected_digest"] = preview.json()["digest"]
    committed = client.post("/api/v1/transactions/commit", headers=WRITE, json=body)
    assert committed.status_code == 200, committed.text
    body = {
        "revision": committed.json()["revision"],
        "ledger_revision": saved["revision"],
        "plan": committed.json()["plan"],
    }
    assert (
        client.post(
            "/api/v1/transactions/preview", headers=WRITE, json=body
        ).status_code
        == 200
    )
    monkeypatch.setattr(transactions, "HISTORY_RETENTION_DAYS", 0)
    assert client.get("/api/v1/transactions/history").json()["entries"] == []
    assert (
        client.post(
            "/api/v1/transactions/export",
            headers=WRITE,
            json={"password": PASSWORD, "include_history": True},
        ).json()["history"]
        == []
    )
    with hosted_database.connect() as db:
        transactions.purge_expired_transaction_history(db)
    assert client.get("/api/v1/transactions").json()["pruned_count"] == 1
    with hosted_database.connect() as db:
        assert (
            db.execute(
                "SELECT count(*) n FROM wealthlens.transaction_history"
            ).fetchone()["n"]
            == 0
        )
