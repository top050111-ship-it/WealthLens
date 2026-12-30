"""Administrator step-up checks use public RFC vectors or disposable test seeds."""

import base64
import secrets
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import admin_mfa
from app.main import app
from test_admin_invitations import INVITE, SESSION, admin_client
from test_hosted import ORIGIN, PASSWORD, WRITE, activate

EMAIL_CHANGE = "/api/v1/auth/admin/email-changes"
TEST_TIME = 1_700_000_010


@pytest.mark.parametrize(
    ("timestamp", "expected"),
    [(59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"),
     (1234567890, "89005924"), (2000000000, "69279037"), (20000000000, "65353130")],
)
def test_rfc_6238_sha1_vectors(timestamp, expected):
    assert admin_mfa.hotp(b"12345678901234567890", timestamp // 30, digits=8) == expected


@pytest.fixture
def enabled(monkeypatch):
    seed = secrets.token_bytes(20)
    clock = [TEST_TIME]
    monkeypatch.setenv(admin_mfa.MODE_ENV, "totp")
    monkeypatch.setenv(admin_mfa.SEED_ENV, base64.b32encode(seed).decode().rstrip("="))
    monkeypatch.setattr(admin_mfa, "unix_time", lambda: clock[0])
    return seed, clock


def issue(client, email, code=None, path=INVITE, password=PASSWORD, headers=WRITE):
    data = {"email": email} if path == INVITE else {"current_email": "target@example.org", "new_email": email}
    data["password"] = password
    if code is not None:
        data["totp"] = code
    return client.post(path, json=data, headers=headers)


def test_optional_mfa_ignores_default_and_fails_closed_on_partial_configuration(hosted_database, monkeypatch):
    admin = admin_client(hosted_database, monkeypatch)
    assert admin.get(SESSION).json()["admin_totp_required"] is False
    assert issue(admin, "before@example.org").status_code == 201
    monkeypatch.setenv(admin_mfa.MODE_ENV, "totp")
    assert admin.get(SESSION).json()["admin_totp_required"] is True
    assert issue(admin, "partial@example.org", "123456").status_code == 503
    monkeypatch.setenv(admin_mfa.SEED_ENV, "not-a-base32-seed")
    assert issue(admin, "invalid@example.org", "123456").status_code == 503
    monkeypatch.delenv(admin_mfa.MODE_ENV)
    assert issue(admin, "seed-without-mode@example.org", "123456").status_code == 503


def test_required_for_both_actions_and_transaction_replay_state(hosted_database, monkeypatch, enabled):
    admin = admin_client(hosted_database, monkeypatch)
    ordinary = activate(hosted_database, "target@example.org")
    assert admin.get(SESSION).json()["admin_totp_required"] is True
    assert ordinary.get(SESSION).json()["admin_totp_required"] is False
    seed, clock = enabled
    code = admin_mfa.hotp(seed, clock[0] // 30)
    assert issue(ordinary, "other@example.org", code).status_code == 403
    assert issue(admin, "other@example.org", headers={**WRITE, "Origin": "https://other.example.org"}).status_code == 403
    assert issue(admin, "old@example.org").status_code == 403
    first = issue(admin, "first@example.org", code)
    assert first.status_code == 201 and first.headers["cache-control"] == "private, no-store"
    assert set(first.json()) == {"code", "expires_at"} and code != first.json()["code"]
    reused = issue(admin, "rename@example.org", code, path=EMAIL_CHANGE)
    assert reused.status_code == 403 and code not in reused.text
    clock[0] += 30
    newer = admin_mfa.hotp(seed, clock[0] // 30)
    assert issue(admin, "rename@example.org", newer, path=EMAIL_CHANGE).status_code == 201
    with hosted_database.connect() as db:
        rows = db.execute("SELECT seed_id,last_counter FROM wealthlens.admin_totp_uses").fetchall()
        assert len(rows) == 1 and len(rows[0]["seed_id"]) == 32
        assert rows[0]["seed_id"] != seed and rows[0]["last_counter"] == clock[0] // 30


def test_replay_serializes_simultaneous_authorized_requests(hosted_database, monkeypatch, enabled):
    admin = admin_client(hosted_database, monkeypatch)
    seed, clock = enabled
    code = admin_mfa.hotp(seed, clock[0] // 30)
    token = admin.cookies.get(hosted_database.session_cookie)

    def attempt(i):
        separate = TestClient(app, base_url=ORIGIN, cookies={hosted_database.session_cookie: token},
                              headers={"X-WealthLens-Owner": admin.headers["X-WealthLens-Owner"]})
        return issue(separate, f"simultaneous-{i}@example.org", code).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, range(2))) == [201, 403]
    with hosted_database.connect() as db:
        assert db.execute("SELECT count(*) AS n FROM wealthlens.access_codes").fetchone()["n"] == 1


def test_combined_quota_counts_expired_and_missing_codes(hosted_database, monkeypatch, enabled):
    admin = admin_client(hosted_database, monkeypatch)
    seed, clock = enabled
    valid = admin_mfa.hotp(seed, clock[0] // 30)
    current = clock[0] // 30
    accepted = {admin_mfa.hotp(seed, slot) for slot in (current - 1, current, current + 1)}
    for slot in range(current - 2, current - 8, -1):
        expired = admin_mfa.hotp(seed, slot)
        if expired not in accepted:
            break
    assert issue(admin, "one@example.org", expired).status_code == 403
    for i in range(4):
        route = EMAIL_CHANGE if i % 2 else INVITE
        assert issue(admin, "one@example.org", path=route).status_code == 403
    denied = issue(admin, "one@example.org", valid)
    assert denied.status_code == 429 and int(denied.headers["retry-after"]) > 0
    with hosted_database.connect() as db:
        assert not db.execute("SELECT 1 FROM wealthlens.admin_totp_uses").fetchone()


def test_fresh_factor_still_requires_password_and_account_session(hosted_database, monkeypatch, enabled):
    admin = admin_client(hosted_database, monkeypatch)
    seed, clock = enabled
    code = admin_mfa.hotp(seed, clock[0] // 30)
    assert issue(TestClient(app, base_url=ORIGIN), "anonymous@example.org", code).status_code == 401
    assert issue(admin, "wrong@example.org", code, password="wrong synthetic password").status_code == 403
    assert issue(admin, "right@example.org", code).status_code == 201
