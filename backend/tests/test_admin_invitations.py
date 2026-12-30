from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.hosted_auth import digest
from app.main import app
from test_hosted import ORIGIN, PASSWORD, WRITE, activate

INVITE = "/api/v1/auth/admin/invitations"
SESSION = "/api/v1/auth/session"
CONFIG = "WEALTHLENS_HOSTED_INVITE_ADMIN_ACCOUNT_ID"


def issue(client, email="recipient@example.org", password=PASSWORD, headers=WRITE):
    return client.post(INVITE, headers=headers, json={"email": email, "password": password})


def redeem(client, code):
    return client.post("/api/v1/auth/activate", headers=WRITE, json={"code": code, "password": PASSWORD})


def admin_client(hosted_database, monkeypatch):
    admin = activate(hosted_database, "owner@example.org")
    assert admin.get(SESSION).json()["can_issue_invites"] is False
    monkeypatch.setenv(CONFIG, admin.get(SESSION).json()["owner_id"])
    return admin


def test_invite_permission_is_explicit_and_writes_require_origin(hosted_database, monkeypatch):
    monkeypatch.setenv(CONFIG, "owner@example.org")
    anonymous = TestClient(app, base_url=ORIGIN)
    admin = admin_client(hosted_database, monkeypatch)
    guest = activate(hosted_database, "guest@example.org")
    assert admin.get(SESSION).json()["can_issue_invites"] is True
    assert guest.get(SESSION).json()["can_issue_invites"] is False
    assert issue(anonymous).status_code == 401
    assert issue(guest).status_code == 403
    assert issue(admin, headers={**WRITE, "Origin": "https://outside.example.org"}).status_code == 403
    assert issue(admin, password="incorrect synthetic password").status_code == 403
    assert issue(admin, email="guest@example.org").status_code == 409
    assert admin.get(INVITE).status_code == 405
    with hosted_database.connect() as db:
        assert db.execute("SELECT count(*) AS copies FROM wealthlens.access_codes").fetchone()["copies"] == 0
    monkeypatch.delenv(CONFIG)
    assert issue(admin).status_code == 403


def test_reissue_expiry_digest_and_exact_recipient(hosted_database, monkeypatch):
    admin = admin_client(hosted_database, monkeypatch)
    first = issue(admin, "RECIPIENT@example.org")
    assert first.status_code == 201
    assert first.headers["cache-control"] == "private, no-store"
    assert first.headers["referrer-policy"] == "no-referrer"
    assert set(first.json()) == {"code", "expires_at"} and PASSWORD not in first.text
    expires = datetime.fromisoformat(first.json()["expires_at"])
    assert timedelta(hours=23, minutes=59) < expires - datetime.now(timezone.utc) <= timedelta(hours=24)
    first_code = first.json()["code"]
    second = issue(admin, "recipient@example.org")
    assert second.status_code == 201
    code = second.json()["code"]
    assert len(code) == 43 and first_code != code
    with hosted_database.connect() as db:
        rows = db.execute("SELECT digest, email, purpose FROM wealthlens.access_codes").fetchall()
        assert rows == [{"digest": digest(code), "email": "recipient@example.org", "purpose": "invite"}]
    guest = TestClient(app, base_url=ORIGIN)
    assert redeem(guest, first_code).status_code == 400
    result = redeem(guest, code)
    assert result.status_code == 201 and result.json()["email"] == "recipient@example.org"
    guest.headers["X-WealthLens-Owner"] = result.json()["owner_id"]
    assert guest.get(SESSION).json()["can_issue_invites"] is False
    assert redeem(guest, code).status_code == 400
    assert issue(guest, "other@example.org").status_code == 403
    assert first_code not in admin.get(SESSION).text and code not in admin.get(SESSION).text
    pending = issue(admin, "expired@example.org").json()["code"]
    with hosted_database.connect() as db:
        db.execute("UPDATE wealthlens.access_codes SET expires_at = now() - interval '1 second' WHERE digest = %s", (digest(pending),))
    assert redeem(guest, pending).status_code == 400


def test_quota_charges_even_malformed_admin_requests(hosted_database, monkeypatch):
    admin = admin_client(hosted_database, monkeypatch)
    for _ in range(5):
        response = issue(admin, email="not-an-email", password="synthetic password never reflected")
        assert response.status_code == 422
        assert "synthetic password never reflected" not in response.text
    limited = issue(admin)
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0
    with hosted_database.connect() as db:
        assert db.execute("SELECT count(*) AS copies FROM wealthlens.access_codes").fetchone()["copies"] == 0
