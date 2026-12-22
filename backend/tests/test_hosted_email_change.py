from fastapi.testclient import TestClient

from app.hosted_auth import digest, issue_code
from app.main import app
from test_admin_invitations import CONFIG, SESSION, admin_client
from test_hosted import ORIGIN, PASSWORD, WRITE, activate, workbook

ISSUE = "/api/v1/auth/admin/email-changes"
REDEEM = "/api/v1/auth/email-change"


def issue(client, current, new, password=PASSWORD, headers=WRITE):
    return client.post(ISSUE, headers=headers, json={"current_email": current, "new_email": new, "password": password})


def redeem(client, code, password=PASSWORD):
    return client.post(REDEEM, headers=WRITE, json={"code": code, "password": password})


def login(client, email):
    return client.post("/api/v1/auth/login", headers=WRITE, json={"email": email, "password": PASSWORD})


def test_email_change_preserves_account_and_revokes_sessions_and_stale_codes(hosted_database, monkeypatch):
    admin = admin_client(hosted_database, monkeypatch)
    guest = activate(hosted_database, "guest@example.org")
    alias = "new@example.org"
    cookie = guest.cookies.get("__Host-wealthlens_session")
    other_device = TestClient(app, base_url=ORIGIN, cookies={"__Host-wealthlens_session": cookie})
    baseline = guest.get(SESSION).json()["owner_id"]
    ledger = guest.put("/api/v1/workspace", headers=WRITE, json={"revision": None, "workspace": workbook()})
    assert ledger.status_code == 200
    stale_reset = issue_code(hosted_database, "guest@example.org", "reset")
    stale_invite = issue_code(hosted_database, alias, "invite")

    issued = issue(admin, "guest@example.org", "NEW@example.org")
    assert issued.status_code == 201 and issued.headers["cache-control"] == "private, no-store"
    assert PASSWORD not in issued.text and set(issued.json()) == {"code", "expires_at"}
    code = issued.json()["code"]
    with hosted_database.connect() as db:
        assert db.execute("SELECT digest,new_email FROM wealthlens.email_change_codes").fetchone() == {
            "digest": digest(code), "new_email": alias,
        }
    assert guest.get(SESSION).json()["email"] == "guest@example.org"
    assert redeem(admin, code).status_code == 400  # Not the account for which it was issued.
    assert redeem(guest, code, "incorrect synthetic phrase").status_code == 403
    assert redeem(guest, code).status_code == 204
    assert guest.get(SESSION).status_code == other_device.get(SESSION).status_code == 401
    assert guest.post("/api/v1/auth/reset", headers=WRITE, json={"code": stale_reset, "password": PASSWORD}).status_code == 400
    assert guest.post("/api/v1/auth/activate", headers=WRITE, json={"code": stale_invite, "password": PASSWORD}).status_code == 400
    assert login(guest, "guest@example.org").status_code == 401
    assert login(guest, alias).status_code == 200
    assert guest.get(SESSION).json()["owner_id"] == baseline
    assert guest.get("/api/v1/workspace").json() == ledger.json()
    assert redeem(guest, code).status_code == 400


def test_administrator_email_can_change_without_granting_or_losing_role(hosted_database, monkeypatch):
    admin = admin_client(hosted_database, monkeypatch)
    current, new = "owner@example.org", "owner-new@example.org"
    assert issue(admin, current, current).status_code == 422
    assert issue(admin, current, new, headers={**WRITE, "Origin": "https://elsewhere.example.org"}).status_code == 403
    issued = issue(admin, current, new)
    assert issued.status_code == 201
    assert redeem(admin, issued.json()["code"]).status_code == 204
    assert login(admin, new).status_code == 200
    assert admin.get(SESSION).json()["can_issue_invites"] is True
    assert issue(admin, current, "unused@example.org").status_code == 404
    monkeypatch.delenv(CONFIG)
    assert issue(admin, new, "unused@example.org").status_code == 403


def test_reissue_expiry_and_collision_do_not_modify_account(hosted_database, monkeypatch):
    admin = admin_client(hosted_database, monkeypatch)
    guest = activate(hosted_database, "guest@example.org")
    target = "target@example.org"
    assert issue(guest, "guest@example.org", target).status_code == 403
    first = issue(admin, "guest@example.org", target).json()["code"]
    second = issue(admin, "guest@example.org", target).json()["code"]
    assert redeem(guest, first).status_code == 400
    with hosted_database.connect() as db:
        db.execute("UPDATE wealthlens.email_change_codes SET expires_at = now() - interval '1 second'")
    assert redeem(guest, second).status_code == 400
    third = issue(admin, "guest@example.org", target).json()["code"]
    occupied = activate(hosted_database, target)
    assert redeem(guest, third).status_code == 409
    assert guest.get(SESSION).json()["email"] == "guest@example.org"
    assert occupied.get(SESSION).json()["email"] == target


def test_email_change_serializes_with_standard_invite_activation(hosted_database, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    admin = admin_client(hosted_database, monkeypatch)
    guest = activate(hosted_database, "guest@example.org")
    current, new = "guest@example.org", "race@example.org"
    uid = guest.get(SESSION).json()["owner_id"]
    email_code = issue(admin, current, new).json()["code"]
    invite_code = issue_code(hosted_database, new, "invite")
    applicant = TestClient(app, base_url=ORIGIN)
    start = Barrier(2)

    def change_email():
        start.wait(timeout=3)
        return redeem(guest, email_code).status_code

    def accept_invite():
        start.wait(timeout=3)
        return applicant.post("/api/v1/auth/activate", headers=WRITE,
                              json={"code": invite_code, "password": PASSWORD}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        change, invitation = pool.submit(change_email), pool.submit(accept_invite)
        outcome = (change.result(timeout=12), invitation.result(timeout=12))
    assert outcome in {(204, 400), (409, 201)}
    with hosted_database.connect() as db:
        rows = db.execute("SELECT id, email FROM wealthlens.accounts WHERE email IN (%s, %s)", (current, new)).fetchall()
        assert len([r for r in rows if r["email"] == new]) == 1
        assert str(next(r["id"] for r in rows if r["email"] == (new if outcome[0] == 204 else current))) == uid


def test_email_change_rate_origin_and_private_response(hosted_database, monkeypatch):
    admin = admin_client(hosted_database, monkeypatch)
    current, new = "owner@example.org", "owner-new@example.org"
    code = issue(admin, current, new).json()["code"]
    denied = admin.post(REDEEM, headers={**WRITE, "Origin": "https://outside.example.org"},
                        json={"code": code, "password": PASSWORD})
    assert denied.status_code == 403 and code not in denied.text
    for _ in range(5):
        response = redeem(admin, code, "incorrect synthetic pass")
        assert response.status_code == 403 and code not in response.text
        assert response.headers["cache-control"] == "private, no-store"
    denied = redeem(admin, code)
    assert denied.status_code == 429 and int(denied.headers["retry-after"]) > 0
    assert admin.get(SESSION).json()["email"] == current
