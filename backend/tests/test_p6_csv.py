from time import perf_counter
from uuid import uuid4
import pytest
from app.strict_csv import CsvError, csv_text, parse_csv
from app.transaction_csv import HEADERS, import_rows, to_csv
from app.transaction_engine import replay
from test_p6_transactions import fixture, trade
from test_hosted import activate, WRITE, PASSWORD
from test_workspace_recovery import put


def csv_for(plan):
    return to_csv(plan)


def test_csv_duplicate_detection_row_errors_and_strict_headers_encoding():
    b, p = fixture()
    p.trades = [trade(b)]
    combined, report = import_rows(csv_for(p), p)
    assert report["accepted"] == 0 and len(report["duplicates"]) == 1
    assert len(combined.trades) == 1
    p.trades = []
    row = {k: "" for k in HEADERS}
    row.update(
        kind="sell",
        account_id=str(b.accounts[0].id),
        cash_asset_id=str(b.assets[-1].id),
        asset_id=str(b.assets[0].id),
        traded_on="2026-02-01",
        quantity="-1",
        unit_price="10",
        amount_minor="10",
        currency="KRW",
    )
    _, report = import_rows(
        csv_text(HEADERS, [[row[k] for k in HEADERS], ["wrong width"]]), p
    )
    assert len(report["errors"]) == 2 and report["errors"][0]["line"] == 2
    assert "quantity" in report["errors"][0]["reason"]
    for invalid in [
        "bad,header\n",
        ",".join(HEADERS) + "\n\ufffd",
        ",".join(HEADERS) + "\n\x00",
        ",".join(HEADERS) + "\n\ud800",
    ]:
        with pytest.raises(CsvError):
            import_rows(invalid, p)
    assert parse_csv("\ufeff" + csv_text(HEADERS, []), HEADERS) == []


def test_five_thousand_trade_csv_roundtrip_and_explicit_size_limits():
    b, p = fixture()
    p.trades = [
        trade(b, "deposit", amount_minor=i + 1, memo='합성, "메모"\n기록')
        for i in range(5000)
    ]
    text = csv_for(p)
    base = p.model_copy(deep=True)
    base.trades = []
    started = perf_counter()
    roundtrip, report = import_rows(text, base)
    result = replay(roundtrip, b)
    assert (
        len(roundtrip.trades) == 5000
        and not report["errors"]
        and not report["duplicates"]
    )
    assert result["cash"][str(b.assets[-1].id)] == 600 + 5000 * 5001 // 2
    assert [t.model_dump(exclude={"source"}) for t in roundtrip.trades] == [
        t.model_dump(exclude={"source"}) for t in p.trades
    ]
    assert (
        perf_counter() - started < 15
    )  # Bounded linear parse/replay, generous for CI.
    with pytest.raises(CsvError, match="5000"):
        import_rows(
            text
            + to_csv(p.model_copy(update={"trades": p.trades[:1]})).split("\n", 1)[1],
            base,
        )
    with pytest.raises(CsvError, match="8MiB"):
        import_rows("x" * (8 * 1024 * 1024 + 1), base)


def setup(hosted_database):
    b, p = fixture()
    c = activate(hosted_database, "p6-csv@example.org")
    root = put(c, None, b.model_dump(mode="json")).json()
    return c, b, p, root


def commit(c, body):
    preview = c.post("/api/v1/transactions/preview", headers=WRITE, json=body)
    assert preview.status_code == 200, preview.text
    body["expected_digest"] = preview.json()["digest"]
    saved = c.post("/api/v1/transactions/commit", headers=WRITE, json=body)
    assert saved.status_code == 200, saved.text
    return saved.json()


def test_csv_preview_commit_backup_and_atomic_first_import_restore(hosted_database):
    c, b, p, root = setup(hosted_database)
    incoming = p.model_copy(deep=True)
    incoming.trades = [trade(b, "deposit", amount_minor=100)]
    p.valuation_choice = "transactions"
    body = {
        "revision": None,
        "ledger_revision": root["revision"],
        "plan": p.model_dump(mode="json"),
        "csv_text": csv_for(incoming),
    }
    preview = c.post("/api/v1/transactions/csv-preview", headers=WRITE, json=body)
    assert preview.status_code == 200, preview.text
    preview = preview.json()
    assert preview["can_import"] and preview["report"]["accepted"] == 1
    assert c.get("/api/v1/transactions").json()["plan"] is None
    saved = commit(
        c,
        {
            "revision": None,
            "ledger_revision": root["revision"],
            "plan": preview["preview"]["plan"],
        },
    )
    assert (
        c.get("/api/v1/workspace").json()["workspace"]["assets"][-1]["minor_value"]
        == 700
    )
    h = c.get("/api/v1/transactions/history").json()["entries"][0]
    restore = {
        "revision": saved["revision"],
        "ledger_revision": saved["ledger_revision"],
        "history_id": h["id"],
    }
    before = c.post("/api/v1/transactions/restore-preview", headers=WRITE, json=restore)
    assert before.status_code == 200, before.text
    assert before.json()["plan"]["trades"][0]["voided"] is True
    assert before.json()["workspace"]["assets"][-1]["minor_value"] == 600
    for password, status in [("wrong", 403), (PASSWORD, 200)]:
        restored = c.post(
            "/api/v1/transactions/restore",
            headers=WRITE,
            json={
                **restore,
                "password": password,
                "expected_digest": before.json()["digest"],
            },
        )
        assert restored.status_code == status, restored.text
    current = c.get("/api/v1/workspace").json()
    assert (
        current["workspace"] == root["workspace"]
        and current["revision"] != root["revision"]
    )
    assert c.get("/api/v1/transactions").json()["plan"]["trades"][0]["voided"]
    assert (
        c.post(
            "/api/v1/transactions/restore",
            headers=WRITE,
            json={
                **restore,
                "password": PASSWORD,
                "expected_digest": before.json()["digest"],
            },
        ).status_code
        == 409
    )


def test_existing_book_restore_preserves_later_rows_and_journal_prefix_and_owner_scope(
    hosted_database,
):
    from app.ledger import JournalEntry

    c, b, p, root = setup(hosted_database)
    p.trades = [trade(b, "deposit", amount_minor=100)]
    first = commit(
        c,
        {
            "revision": None,
            "ledger_revision": root["revision"],
            "plan": p.model_dump(mode="json"),
        },
    )
    p.trades.append(trade(b, "withdraw", amount_minor=50))
    second = commit(
        c,
        {
            "revision": first["revision"],
            "ledger_revision": root["revision"],
            "plan": p.model_dump(mode="json"),
        },
    )
    entry = c.get("/api/v1/transactions/history").json()["entries"][0]
    b.journal = [
        JournalEntry(
            id=uuid4(),
            version=1,
            title="합성 후속",
            hypothesis="보존",
            revisit_condition="조건",
            as_of=b.as_of,
            conclusion="open",
        )
    ]
    current = put(c, root["revision"], b.model_dump(mode="json")).json()
    payload = {
        "revision": second["revision"],
        "ledger_revision": current["revision"],
        "history_id": entry["id"],
    }
    other = activate(hosted_database, "p6-csv-other@example.org")
    ob, op = fixture()
    osaved = put(other, None, ob.model_dump(mode="json")).json()
    otherfirst = commit(
        other,
        {
            "revision": None,
            "ledger_revision": osaved["revision"],
            "plan": op.model_dump(mode="json"),
        },
    )
    assert (
        other.post(
            "/api/v1/transactions/restore-preview",
            headers=WRITE,
            json={
                **payload,
                "revision": otherfirst["revision"],
                "ledger_revision": osaved["revision"],
            },
        ).status_code
        == 404
    )
    preview = c.post(
        "/api/v1/transactions/restore-preview", headers=WRITE, json=payload
    )
    assert preview.status_code == 200, preview.text
    assert (
        preview.json()["workspace"]["journal"] == b.model_dump(mode="json")["journal"]
    )
    assert [t["voided"] for t in preview.json()["plan"]["trades"]] == [False, True]
    assert (
        c.post(
            "/api/v1/transactions/restore",
            headers=WRITE,
            json={**payload, "password": PASSWORD, "expected_digest": "0" * 64},
        ).status_code
        == 409
    )
    committed = c.post(
        "/api/v1/transactions/restore",
        headers=WRITE,
        json={
            **payload,
            "password": PASSWORD,
            "expected_digest": preview.json()["digest"],
        },
    )
    assert committed.status_code == 200, committed.text
    assert (
        c.get("/api/v1/transactions").json()["result"]["cash"][str(b.assets[-1].id)]
        == 700
    )


def test_csv_aggregate_invalidity_and_expired_backup_never_mutate(hosted_database):
    c, b, p, root = setup(hosted_database)
    p.trades = [trade(b, "sell", quantity="20", amount_minor=200)]
    incoming = csv_for(p)
    p.trades = []
    payload = {
        "revision": None,
        "ledger_revision": root["revision"],
        "plan": p.model_dump(mode="json"),
        "csv_text": incoming,
    }
    response = c.post("/api/v1/transactions/csv-preview", headers=WRITE, json=payload)
    assert response.status_code == 200 and not response.json()["can_import"]
    assert response.json()["report"]["errors"][0]["line"] == 2
    first = commit(c, {k: v for k, v in payload.items() if k != "csv_text"})
    entry = c.get("/api/v1/transactions/history").json()["entries"][0]
    with hosted_database.connect() as db:
        db.execute(
            "UPDATE wealthlens.workspace_history SET archived_at=now()-interval '31 days'"
        )
    restore = {
        "revision": first["revision"],
        "ledger_revision": first["ledger_revision"],
        "history_id": entry["id"],
    }
    assert (
        c.post(
            "/api/v1/transactions/restore-preview", headers=WRITE, json=restore
        ).status_code
        == 409
    )
    assert c.get("/api/v1/transactions").json()["revision"] == first["revision"]
