import hashlib
import json
from datetime import datetime, timedelta, timezone
from starlette.testclient import TestClient
from app.main import app
from test_hosted import activate, WRITE, PASSWORD
from test_p5_review import book
from test_workspace_recovery import put


def setup(cfg):
    owner = activate(cfg, "p7-share-owner@example.org")
    recipient = activate(cfg, "p7-share-recipient@example.org")
    outsider = activate(cfg, "p7-share-outsider@example.org")
    b = book()
    b.buckets[0].name = "비공개 이름 9억원 합성"
    b.assets[0].name = "비공개 합성증권"
    b.accounts[0].institution = "비공개 기관 합성"
    root = put(owner, None, b.model_dump(mode="json")).json()
    return owner, recipient, outsider, b, root


def choices(**changes):
    return {
        "mode": "snapshot",
        "scopes": ["dashboard", "buckets", "review"],
        "hide_amounts": True,
        "recipient_emails": ["p7-share-recipient@example.org"],
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
        **changes,
    }


def create(owner, **changes):
    body = choices(**changes)
    preview = owner.post("/api/v1/shares/preview", headers=WRITE, json=body)
    assert preview.status_code == 200, preview.text
    body["expected_digest"] = preview.json()["digest"]
    response = owner.post("/api/v1/shares", headers=WRITE, json=body)
    assert response.status_code == 201
    return response.json(), preview.json(), body


def open_link(client, token):
    return client.post("/api/v1/shares/open", headers=WRITE, json={"token": token})


def assert_hidden(payload):
    def visit(value):
        if isinstance(value, dict):
            assert not any(
                k.endswith(("_krw", "_minor"))
                or k in ("name", "memo", "account_id", "owner_id", "asset_id", "target")
                for k in value
            )
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(payload)
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "비공개" not in serialized and "9억원" not in serialized


def test_snapshot_hash_only_storage_acl_hide_before_persistence_and_scope_filter(
    hosted_database,
):
    owner, recipient, outsider, b, root = setup(hosted_database)
    share, preview, _ = create(owner)
    assert_hidden(preview["payload"])
    assert share["fragment_path"] == "/shared#" and len(share["token"]) == 43
    with hosted_database.connect() as db:
        row = db.execute(
            "SELECT * FROM wealthlens.shares WHERE id=%s", (share["id"],)
        ).fetchone()
        assert (
            bytes(row["token_hash"]) == hashlib.sha256(share["token"].encode()).digest()
        )
        assert_hidden(row["frozen_payload"])
        assert not any(k in row for k in ("token", "raw_token", "link"))
    viewed = open_link(recipient, share["token"])
    assert viewed.status_code == 200, viewed.text
    assert_hidden(viewed.json()["payload"])
    assert open_link(outsider, share["token"]).status_code == 404
    assert open_link(owner, share["token"]).status_code == 200
    assert (
        TestClient(app)
        .post("/api/v1/shares/open", headers=WRITE, json={"token": share["token"]})
        .status_code
        == 401
    )
    listed = owner.get("/api/v1/shares").json()
    assert share["token"] not in json.dumps(listed) and "token_hash" not in json.dumps(
        listed
    )
    only_review, _, _ = create(owner, scopes=["review"], hide_amounts=False)
    payload = open_link(recipient, only_review["token"]).json()["payload"]
    assert (
        "dashboard" not in payload and "buckets" not in payload and "review" in payload
    )
    assert str(b.accounts[0].id) not in json.dumps(payload)
    assert (
        outsider.request(
            "DELETE", "/api/v1/shares/" + share["id"], headers=WRITE, json={}
        ).status_code
        == 404
    )


def test_snapshot_is_frozen_live_is_reprojected_and_revoke_expiry_block_access(
    hosted_database,
):
    owner, recipient, _, b, root = setup(hosted_database)
    snapshot, _, _ = create(owner, hide_amounts=False, scopes=["dashboard"])
    live, _, _ = create(owner, mode="live", hide_amounts=False, scopes=["dashboard"])
    before = open_link(recipient, snapshot["token"]).json()["payload"]
    b.assets[-1].minor_value = 700
    put(owner, root["revision"], b.model_dump(mode="json"))
    assert open_link(recipient, snapshot["token"]).json()["payload"] == before
    current = open_link(recipient, live["token"])
    assert current.json()["payload"]["dashboard"]["known_assets_krw"] == 900
    expires = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    changed = owner.patch(
        "/api/v1/shares/" + live["id"], headers=WRITE, json={"expires_at": expires}
    )
    assert changed.status_code == 200, changed.text
    assert (
        owner.request(
            "DELETE", "/api/v1/shares/" + live["id"], headers=WRITE, json={}
        ).status_code
        == 200
    )
    assert open_link(recipient, live["token"]).status_code == 404
    with hosted_database.connect() as db:
        db.execute(
            "UPDATE wealthlens.shares SET expires_at=now()-interval '1 minute' WHERE id=%s",
            (snapshot["id"],),
        )
    assert open_link(recipient, snapshot["token"]).status_code == 404
    assert (
        owner.patch(
            "/api/v1/shares/" + snapshot["id"],
            headers=WRITE,
            json={"expires_at": expires},
        ).status_code
        == 404
    )


def test_explicit_modes_active_recipients_and_exact_preview_are_required(
    hosted_database,
):
    owner, _, _, b, root = setup(hosted_database)
    for body in [
        {k: v for k, v in choices().items() if k != "mode"},
        choices(recipient_emails=["not-activated@example.org"]),
        choices(scopes=[]),
        choices(scopes=["dashboard", "dashboard"]),
        choices(recipient_emails=["p7-share-owner@example.org"]),
        choices(
            expires_at=(datetime.now(timezone.utc) + timedelta(days=31)).isoformat()
        ),
    ]:
        assert (
            owner.post("/api/v1/shares/preview", headers=WRITE, json=body).status_code
            == 422
        )
    body = choices()
    preview = owner.post("/api/v1/shares/preview", headers=WRITE, json=body).json()
    assert owner.post("/api/v1/shares", headers=WRITE, json=body).status_code == 409
    b.assets[-1].minor_value = 800
    put(owner, root["revision"], b.model_dump(mode="json"))
    assert (
        owner.post(
            "/api/v1/shares",
            headers=WRITE,
            json={**body, "expected_digest": preview["digest"]},
        ).status_code
        == 409
    )


def test_audit_export_metadata_only_and_account_deletion_remove_owner_scope(
    hosted_database, caplog
):
    owner, recipient, outsider, b, _ = setup(hosted_database)
    share, _, _ = create(owner)
    assert open_link(recipient, share["token"]).status_code == 200
    assert open_link(outsider, share["token"]).status_code == 404
    assert (
        owner.post(
            "/api/v1/shares/export", headers=WRITE, json={"password": "wrong"}
        ).status_code
        == 403
    )
    exported = owner.post(
        "/api/v1/shares/export", headers=WRITE, json={"password": PASSWORD}
    )
    assert exported.status_code == 200
    text = exported.text
    assert (
        share["token"] not in text
        and "token_hash" not in text
        and "frozen_payload" not in text
    )
    assert owner.get("/api/v1/income-plan/export").status_code == 200
    events = owner.get("/api/v1/audit").json()["events"]
    assert {"login", "share_create", "share_access", "data_export"} <= {
        e["kind"] for e in events
    }
    for event in events:
        assert set(event) == {"id", "kind", "outcome", "share_id", "created_at"}
    owner_id = owner.get("/api/v1/auth/session").json()["owner_id"]
    assert (
        owner.request(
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
                "SELECT count(*) n FROM wealthlens.shares WHERE owner_id=%s",
                (owner_id,),
            ).fetchone()["n"]
            == 0
        )
        assert (
            db.execute(
                "SELECT count(*) n FROM wealthlens.security_audit WHERE owner_id=%s",
                (owner_id,),
            ).fetchone()["n"]
            == 0
        )
        anonymous = db.execute(
            "SELECT * FROM wealthlens.security_audit WHERE owner_id IS NULL"
        ).fetchall()
        assert (
            len(anonymous) == 1
            and anonymous[0]["kind"] == "account_delete"
            and anonymous[0]["share_id"] is None
        )
    assert open_link(recipient, share["token"]).status_code == 404
    assert (
        share["token"] not in caplog.text
        and b.buckets[0].name not in caplog.text
        and b.assets[0].name not in caplog.text
    )


def test_recipient_account_deletion_removes_acl_and_shared_page_has_private_headers(
    hosted_database, monkeypatch, tmp_path
):
    from app import hosted_web

    owner, recipient, _, _, _ = setup(hosted_database)
    share, _, _ = create(owner)
    recipient_id = recipient.get("/api/v1/auth/session").json()["owner_id"]
    assert (
        recipient.request(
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
                "SELECT count(*) n FROM wealthlens.share_recipients WHERE recipient_id=%s",
                (recipient_id,),
            ).fetchone()["n"]
            == 0
        )
    tmp_path.joinpath("index.html").write_text(
        "<html><head></head><body>synthetic</body></html>"
    )
    monkeypatch.setattr(hosted_web, "dist", tmp_path)
    response = TestClient(app).get("/shared")
    assert (
        response.status_code == 200
        and response.headers["referrer-policy"] == "no-referrer"
    )
    assert (
        "noindex" in response.headers["x-robots-tag"]
        and 'name="robots"' in response.text
    )
    opened = open_link(owner, share["token"])
    assert opened.headers["cache-control"] == "private, no-store"
    assert (
        opened.headers["referrer-policy"] == "no-referrer"
        and "noindex" in opened.headers["x-robots-tag"]
    )


def test_share_attempt_quota_and_existing_authentication_are_preserved(hosted_database):
    owner, recipient, _, _, _ = setup(hosted_database)
    share, _, _ = create(owner)
    for _ in range(30):
        assert open_link(recipient, "x" * 43).status_code == 404
    limited = open_link(recipient, share["token"])
    assert limited.status_code == 429 and "retry-after" in limited.headers
    assert owner.get("/api/v1/auth/sessions").status_code == 200


def test_share_payload_cannot_change_ledger_and_export_is_owner_only(hosted_database):
    owner, recipient, _, _, root = setup(hosted_database)
    share, _, _ = create(owner, hide_amounts=False)
    body = open_link(recipient, share["token"]).json()
    assert "accounts" not in body and "owner_id" not in body
    assert (
        recipient.patch(
            "/api/v1/shares/" + share["id"],
            headers=WRITE,
            json={
                "expires_at": (
                    datetime.now(timezone.utc) + timedelta(days=2)
                ).isoformat()
            },
        ).status_code
        == 404
    )
    denied = recipient.put(
        "/api/v1/workspace",
        headers=WRITE,
        json={"revision": root["revision"], "workspace": root["workspace"]},
    )
    assert denied.status_code == 409
    assert owner.get("/api/v1/workspace").json()["revision"] == root["revision"]
    own_export = recipient.post(
        "/api/v1/shares/export", headers=WRITE, json={"password": PASSWORD}
    ).json()
    assert own_export["shares"] == []


def test_active_share_limit_and_audit_retention_are_bounded(
    hosted_database, monkeypatch
):
    from app import shares, security_audit

    owner, recipient, _, _, _ = setup(hosted_database)
    monkeypatch.setattr(shares, "MAX_ACTIVE", 1)
    first, _, _ = create(owner)
    body = choices()
    preview = owner.post("/api/v1/shares/preview", headers=WRITE, json=body).json()
    assert (
        owner.post(
            "/api/v1/shares",
            headers=WRITE,
            json={**body, "expected_digest": preview["digest"]},
        ).status_code
        == 409
    )
    assert (
        owner.request(
            "DELETE", "/api/v1/shares/" + first["id"], headers=WRITE, json={}
        ).status_code
        == 200
    )
    monkeypatch.setattr(security_audit, "MAX_EVENTS", 2)
    second, _, _ = create(owner)
    assert open_link(recipient, second["token"]).status_code == 200
    assert len(owner.get("/api/v1/audit").json()["events"]) == 2
    monkeypatch.setattr(security_audit, "RETENTION_DAYS", 0)
    assert owner.get("/api/v1/audit").json()["events"] == []
    with hosted_database.connect() as db:
        security_audit.purge_expired_audit(db)
        assert (
            db.execute("SELECT count(*) n FROM wealthlens.security_audit").fetchone()[
                "n"
            ]
            == 0
        )


def test_older_active_share_remains_manageable_and_exported(
    hosted_database, monkeypatch
):
    from app import shares

    monkeypatch.setattr(shares, "MAX_ENTRIES", 2)
    owner, recipient, _, _, _ = setup(hosted_database)
    oldest, _, _ = create(owner)
    for _ in range(3):
        recent, _, _ = create(owner)
        assert (
            owner.request(
                "DELETE", "/api/v1/shares/" + recent["id"], headers=WRITE, json={}
            ).status_code
            == 200
        )
    entries = owner.get("/api/v1/shares").json()["entries"]
    assert len(entries) == 3 and oldest["id"] in {e["id"] for e in entries}
    exported = owner.post(
        "/api/v1/shares/export", headers=WRITE, json={"password": PASSWORD}
    ).json()
    assert oldest["id"] in {e["id"] for e in exported["shares"]}
    assert (
        owner.request(
            "DELETE", "/api/v1/shares/" + oldest["id"], headers=WRITE, json={}
        ).status_code
        == 200
    )
    assert open_link(recipient, oldest["token"]).status_code == 404


def test_maintenance_waits_for_account_without_holding_workspace_lock(hosted_database):
    from concurrent.futures import ThreadPoolExecutor
    from time import monotonic, sleep
    from app.hosted_cli import purge_owner_documents
    from app.workspace import archive_document
    from app.ledger_storage import open_row

    owner, _, _, _, _ = setup(hosted_database)
    owner_id = owner.get("/api/v1/auth/session").json()["owner_id"]
    with hosted_database.connect() as db:
        row = db.execute(
            "SELECT revision,document,updated_at FROM wealthlens.workspaces WHERE owner_id=%s",
            (owner_id,),
        ).fetchone()
        archive_document(db, hosted_database, owner_id, open_row(hosted_database, owner_id, row))
        db.execute(
            "UPDATE wealthlens.workspace_history SET archived_at=now()-interval '31 days' WHERE owner_id=%s",
            (owner_id,),
        )
        db.execute(
            "UPDATE wealthlens.security_audit SET created_at=now()-interval '366 days' WHERE owner_id=%s",
            (owner_id,),
        )

    def purge():
        with hosted_database.connect(maintenance=True) as db:
            purge_owner_documents(db)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with hosted_database.connect() as writer:
            writer.execute(
                "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE", (owner_id,)
            )
            pending = pool.submit(purge)
            with hosted_database.connect() as probe:
                deadline = monotonic() + 2
                while monotonic() < deadline:
                    probe.execute("SELECT pg_stat_clear_snapshot()")
                    waiting = probe.execute(
                        "SELECT count(*) n FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'"
                    ).fetchone()["n"]
                    if waiting:
                        break
                    sleep(0.01)
                assert waiting, "Synthetic maintenance should wait on the account lock"
                # A reversed purge would already own this row and fail NOWAIT here.
                probe.execute(
                    "SELECT owner_id FROM wealthlens.workspaces WHERE owner_id=%s FOR UPDATE NOWAIT",
                    (owner_id,),
                )
        pending.result(timeout=5)
    assert owner.get("/api/v1/workspace/history").json()["entries"] == []


def test_recipient_email_change_does_not_disclose_new_login_to_existing_grantor(hosted_database, monkeypatch):
    from app.shares import PRIVATE_RECIPIENT
    from test_admin_invitations import admin_client

    grantor, recipient, _, _, _ = setup(hosted_database)
    admin = admin_client(hosted_database, monkeypatch)
    previous = "p7-share-recipient@example.org"
    replacement = "private-updated-login@example.org"
    share, _, _ = create(grantor)
    assert grantor.get("/api/v1/shares").json()["entries"][0]["recipients"] == [previous]
    # Simulate an existing, unmigratable grant with no creation-time email generation.
    legacy, _, _ = create(grantor)
    with hosted_database.connect() as db:
        db.execute("UPDATE wealthlens.share_recipients SET granted_email_generation=NULL WHERE share_id=%s", (legacy["id"],))
    rows = {s["id"]: s for s in grantor.get("/api/v1/shares").json()["entries"]}
    assert rows[legacy["id"]]["recipients"] == [PRIVATE_RECIPIENT]

    issued = admin.post("/api/v1/auth/admin/email-changes", headers=WRITE, json={
        "current_email": previous, "new_email": replacement, "password": PASSWORD,
    })
    assert issued.status_code == 201
    assert recipient.post("/api/v1/auth/email-change", headers=WRITE, json={
        "code": issued.json()["code"], "password": PASSWORD,
    }).status_code == 204
    for response, key in (
        (grantor.get("/api/v1/shares"), "entries"),
        (grantor.post("/api/v1/shares/export", headers=WRITE, json={"password": PASSWORD}), "shares"),
    ):
        assert response.status_code == 200
        assert replacement not in response.text
        assert all(row["recipients"] == [PRIVATE_RECIPIENT] for row in response.json()[key])
    assert recipient.post("/api/v1/auth/login", headers=WRITE, json={
        "email": replacement, "password": PASSWORD,
    }).status_code == 200
    assert open_link(recipient, share["token"]).status_code == 200
    assert grantor.request("DELETE", "/api/v1/shares/" + share["id"], headers=WRITE, json={}).status_code == 200
    assert open_link(recipient, share["token"]).status_code == 404
    new, _, _ = create(grantor, recipient_emails=[replacement])
    rows = {s["id"]: s for s in grantor.get("/api/v1/shares").json()["entries"]}
    assert rows[new["id"]]["recipients"] == [replacement]
    assert rows[legacy["id"]]["recipients"] == [PRIVATE_RECIPIENT]
    # An older app or vetted operator writes the email without knowledge of
    # generation metadata; the database must still redact historical grants.
    directly_updated = "private-operator-update@example.org"
    with hosted_database.connect() as db:
        db.execute("UPDATE wealthlens.accounts SET email=%s WHERE email=%s", (directly_updated, replacement))
    managed = grantor.get("/api/v1/shares")
    assert managed.status_code == 200 and directly_updated not in managed.text
    assert all(entry["recipients"] == [PRIVATE_RECIPIENT] for entry in managed.json()["entries"])
