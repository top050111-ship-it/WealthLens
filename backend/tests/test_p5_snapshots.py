import pytest
from psycopg.errors import RaiseException
from test_hosted import activate, WRITE, PASSWORD, workbook
from test_workspace_recovery import put


def test_snapshot_month_end_corrections_immutable_owner_and_export(hosted_database):
    c = activate(hosted_database, "snapshot-owner@example.org")
    other = activate(hosted_database, "snapshot-other@example.org")
    book = workbook()
    book["as_of"] = "2026-01-31"
    # Journal and valuation dates must belong to the chosen historic reference date.
    book["journal"] = []
    book["deposits"] = []
    for a in book["assets"]:
        a["valuation_date"] = "2026-01-31"
        a.pop("quote", None)
    saved = put(c, None, book).json()
    assert "revision" in saved, saved
    endpoint = "/api/v1/snapshots"
    assert c.get(endpoint).json()["latest_count"] == 0
    assert (
        c.post(
            endpoint,
            headers=WRITE,
            json={"revision": saved["revision"], "month_end": "2026-01-30"},
        ).status_code
        == 422
    )
    first = c.post(
        endpoint,
        headers=WRITE,
        json={"revision": saved["revision"], "month_end": "2026-01-31"},
    )
    assert first.status_code == 201, first.text
    first = first.json()
    assert first["report"]["ledger_revision"] == saved["revision"]
    assert first["report"]["classification_basis"] == "asset_type"
    assert c.get(endpoint).json()["empty_reason"]
    assert other.get(endpoint + "/" + first["id"]).status_code == 404
    assert (
        c.put(endpoint + "/" + first["id"], headers=WRITE, json={}).status_code == 405
    )
    assert (
        c.patch(endpoint + "/" + first["id"], headers=WRITE, json={}).status_code == 405
    )
    revised = put(c, saved["revision"], dict(book, spending_krw=123)).json()
    assert (
        c.post(
            endpoint,
            headers=WRITE,
            json={
                "revision": saved["revision"],
                "month_end": "2026-01-31",
                "corrects": first["id"],
            },
        ).status_code
        == 409
    )
    correction = c.post(
        endpoint,
        headers=WRITE,
        json={
            "revision": revised["revision"],
            "month_end": "2026-01-31",
            "corrects": first["id"],
        },
    )
    assert correction.status_code == 201, correction.text
    records = c.get(endpoint).json()
    assert len(records["entries"]) == 2 and records["latest_count"] == 1
    assert (
        records["entries"][0]["latest"] is False
        and records["entries"][1]["latest"] is True
    )
    assert c.get(endpoint + "/" + first["id"]).json() == first
    with hosted_database.connect() as db:
        with pytest.raises(RaiseException, match="immutable"):
            db.execute(
                "UPDATE wealthlens.monthly_snapshots SET report=%s WHERE id=%s",
                (__import__("psycopg").types.json.Jsonb({}), first["id"]),
            )
        db.rollback()
    assert (
        c.post(
            endpoint + "/export", headers=WRITE, json={"password": "wrong"}
        ).status_code
        == 403
    )
    export = c.post(endpoint + "/export", headers=WRITE, json={"password": PASSWORD})
    assert export.status_code == 200 and len(export.json()["snapshots"]["entries"]) == 2
    assert other.get(endpoint).json()["entries"] == []
    assert (
        c.request(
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
                "SELECT count(*) n FROM wealthlens.monthly_snapshots"
            ).fetchone()["n"]
            == 0
        )


def test_snapshot_two_months_missing_fx_and_basis_change(hosted_database):
    c = activate(hosted_database, "snapshot-trend@example.org")
    book = workbook()
    book["journal"] = []
    book["deposits"] = []
    book["as_of"] = "2026-01-31"
    for a in book["assets"]:
        a["valuation_date"] = "2026-01-31"
        a.pop("quote", None)
    saved = put(c, None, book).json()
    first = c.post(
        "/api/v1/snapshots",
        headers=WRITE,
        json={"revision": saved["revision"], "month_end": book["as_of"]},
    )
    assert first.status_code == 201, first.text
    book["as_of"] = "2026-02-28"
    saved = put(c, saved["revision"], book).json()
    mismatch = c.post(
        "/api/v1/snapshots",
        headers=WRITE,
        json={"revision": saved["revision"], "month_end": "2026-03-31"},
    )
    assert mismatch.status_code == 422
    migration = c.post(
        "/api/v1/workspace/migrate", headers=WRITE, json={"revision": saved["revision"]}
    )
    assert migration.status_code == 200, migration.text
    saved = put(c, saved["revision"], migration.json()["workspace"]).json()
    second = c.post(
        "/api/v1/snapshots",
        headers=WRITE,
        json={"revision": saved["revision"], "month_end": book["as_of"]},
    )
    assert second.status_code == 201, second.text
    listed = c.get("/api/v1/snapshots").json()
    assert listed["latest_count"] == 2 and listed["empty_reason"] is None
    assert listed["entries"][1]["basis_changed"] is True
    assert listed["entries"][0]["report"]["classification_basis"] == "asset_type"
    assert listed["entries"][1]["report"]["classification_basis"] == "asset_class"
    assert listed["entries"][1]["report"]["attribution"]["status"] == "unavailable"
    assert (
        listed["entries"][1]["report"]["valuation_inputs"][0]["valuation_date"]
        == "2026-01-31"
    )


def test_new_measurement_preserves_security_policy_and_optout_bucket_scope():
    from test_p5_review import book
    from app.snapshots import measure

    b = book()
    ids = [str(a.id) for a in b.assets[:2]]
    b.assets[-1].type = "insurance"
    b.assets[-1].asset_class = "insurance_surrender"
    b.assets[-1].details.include_in_net_worth = False
    result = measure(
        b,
        "synthetic",
        {"security_ids": {i: "same" for i in ids}, "single_warn_bps": 2499},
        "settings-revision",
    )
    assert result["schema_version"] == 2
    assert result["summary"]["buckets"][0]["valued_krw"] == 0
    assert result["summary"]["concentrated"][0]["numerator_krw"] == 200
    assert result["concentration_policy"]["security_ids"] == {i: "same" for i in ids}
    assert result["review_settings_revision"] == "settings-revision"
