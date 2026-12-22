"""Defensive behavior checks with synthetic accounts and disposable databases only."""
import threading
from concurrent.futures import ThreadPoolExecutor
import unicodedata

import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.hosted_auth import digest, issue_code, passwords
from app.hosted_db import validate_dsn
from app.main import app
from test_hosted import ORIGIN, PASSWORD, VAULT_WRITE, WRITE, activate, workbook


def test_production_docs_disabled_and_security_headers(hosted_database):
    client = activate(hosted_database, "headers@example.org")
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
    response = client.get("/api/v1/auth/session")
    assert response.headers["strict-transport-security"] == "max-age=31536000"
    assert "camera=()" in response.headers["permissions-policy"]


def test_pair_limit_success_reset_expiry_cleanup_and_real_retry(hosted_database):
    activate(hosted_database, "limit@example.org")
    attacker = TestClient(app, base_url=ORIGIN, client=("198.51.100.11", 1234))
    for _ in range(11):
        result = attacker.post("/api/v1/auth/login", headers=WRITE, json={"email": "limit@example.org", "password": "synthetic wrong phrase"})
    assert result.status_code == 429
    with hosted_database.connect() as db:
        db.execute("UPDATE wealthlens.auth_limits SET started_at = now() - interval '14 minutes' WHERE key = %s",
                   (digest("pair:login:198.51.100.11:limit@example.org"),))
        db.execute("INSERT INTO wealthlens.auth_limits(key, started_at, attempts) VALUES (%s, now() - interval '1 day', 1)", (digest("synthetic expired limit"),))
    result = attacker.post("/api/v1/auth/login", headers=WRITE, json={"email": "limit@example.org", "password": PASSWORD})
    assert result.status_code == 429 and 1 <= int(result.headers["retry-after"]) <= 60
    victim = TestClient(app, base_url=ORIGIN, client=("198.51.100.12", 1234))
    assert victim.post("/api/v1/auth/login", headers=WRITE, json={"email": "limit@example.org", "password": PASSWORD}).status_code == 200
    with hosted_database.connect() as db:
        assert db.execute("SELECT key FROM wealthlens.auth_limits WHERE key = %s", (digest("pair:login:198.51.100.12:limit@example.org"),)).fetchone() is None
        assert db.execute("SELECT key FROM wealthlens.auth_limits WHERE key = %s", (digest("synthetic expired limit"),)).fetchone() is None


def test_login_burst_respects_argon_slots(hosted_database, monkeypatch):
    activate(hosted_database, "burst@example.org")
    entered, release, mutex = threading.Event(), threading.Event(), threading.Lock()
    active, peak = 0, 0
    class SlowEngine:
        def verify_and_update(self, *_args):
            nonlocal active, peak
            with mutex:
                active += 1
                peak = max(peak, active)
                if active == 2:
                    entered.set()
            release.wait(5)
            with mutex:
                active -= 1
            return False, None
    monkeypatch.setattr(passwords, "engine", SlowEngine())
    def login(_):
        return TestClient(app, base_url=ORIGIN).post("/api/v1/auth/login", headers=WRITE, json={"email": "burst@example.org", "password": "synthetic wrong phrase"}).status_code
    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(login, i) for i in range(6)]
        try:
            assert entered.wait(4)
        finally:
            release.set()
        statuses = [future.result() for future in futures]
    assert peak <= 2 and set(statuses) <= {401, 429}


def test_password_policy_nfc_and_password_change_revokes_all_sessions(hosted_database):
    client = activate(hosted_database, "password@example.org")
    other = TestClient(app, base_url=ORIGIN)
    other.post("/api/v1/auth/login", headers=WRITE, json={"email": "password@example.org", "password": PASSWORD})
    assert client.post("/api/v1/auth/password", headers=WRITE, json={"password": PASSWORD, "new_password": "passwordpassword"}).status_code == 422
    normalized = "synthetic caf\u00e9 passphrase"
    assert client.post("/api/v1/auth/password", headers=WRITE, json={"password": PASSWORD, "new_password": unicodedata.normalize("NFD", normalized)}).status_code == 204
    assert other.get("/api/v1/auth/session").status_code == 401
    assert client.get("/api/v1/auth/session").status_code == 401
    for phrase in (normalized, unicodedata.normalize("NFD", normalized)):
        assert client.post("/api/v1/auth/login", headers=WRITE, json={"email": "password@example.org", "password": phrase}).status_code == 200


def test_session_revocation_and_owner_boundary(hosted_database):
    a = activate(hosted_database, "session-a@example.org")
    b = activate(hosted_database, "session-b@example.org")
    current = a.get("/api/v1/auth/sessions").json()[0]
    assert current["current"] and "digest" not in current
    assert b.delete("/api/v1/auth/sessions/" + current["id"], headers=WRITE).status_code == 403  # JSON boundary remains mandatory.
    assert b.request("DELETE", "/api/v1/auth/sessions/" + current["id"], headers=WRITE, json={}).status_code == 404
    assert a.request("DELETE", "/api/v1/auth/sessions/" + current["id"], headers=WRITE, json={}).status_code == 204
    assert a.get("/api/v1/auth/session").status_code == 401


def test_export_and_vault_delete_require_reauthentication(hosted_database):
    client = activate(hosted_database, "reauth@example.org")
    assert client.post("/api/v1/workspace/export", headers=WRITE, json={"workspace": workbook()}).status_code == 422
    assert client.post("/api/v1/workspace/export", headers=WRITE, json={"workspace": workbook(), "password": "synthetic wrong password"}).status_code == 403
    assert client.post("/api/v1/workspace/export", headers=WRITE, json={"workspace": workbook(), "password": PASSWORD}).status_code == 404
    assert client.post("/api/v1/workspace/export", headers=WRITE, json={"workspace": workbook(), "password": PASSWORD, "basis": "draft"}).status_code == 200
    vault = client.post("/api/profile", headers=VAULT_WRITE, json={"consentVersion": 1}).json()["profile"]
    assert client.request("DELETE", "/api/profile", headers=VAULT_WRITE, json={"revision": vault["revision"]}).status_code == 422
    assert client.request("DELETE", "/api/profile", headers=VAULT_WRITE, json={"revision": vault["revision"], "password": PASSWORD}).status_code == 200


def test_remote_dsn_requires_verified_tls_and_lock_timeout(hosted_database):
    with pytest.raises(ValueError, match="verify-full"):
        validate_dsn("postgresql://synthetic@db.example.org/synthetic")
    validate_dsn("postgresql://synthetic@db.example.org/synthetic?sslmode=verify-full")
    validate_dsn("postgresql://synthetic@127.0.0.1/synthetic")
    with hosted_database.connect() as first, hosted_database.connect() as second:
        assert int(first.execute("SHOW statement_timeout").fetchone()["statement_timeout"].rstrip('s')) == 15
        first.execute("SELECT pg_advisory_xact_lock(197211)")
        second.execute("SET lock_timeout = '30ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            second.execute("SELECT pg_advisory_xact_lock(197211)")
        second.rollback()


def test_spoofed_forwarded_header_does_not_change_limiter_key(hosted_database):
    client = activate(hosted_database, "xff@example.org")
    client.post("/api/v1/auth/login", headers=WRITE | {"X-Forwarded-For": "198.51.100.200"}, json={"email": "xff@example.org", "password": "synthetic wrong phrase"})
    with hosted_database.connect() as db:
        assert db.execute("SELECT key FROM wealthlens.auth_limits WHERE key = %s", (digest("pair:login:testclient:xff@example.org"),)).fetchone()
        assert not db.execute("SELECT key FROM wealthlens.auth_limits WHERE key = %s", (digest("pair:login:198.51.100.200:xff@example.org"),)).fetchone()


def test_origin_canonicalization_and_invalid_startup(hosted_database, monkeypatch):
    from app.hosted_db import hosted_config
    monkeypatch.setenv("WEALTHLENS_HOSTED_ORIGIN", "HTTPS://WEALTHLENS.EXAMPLE.ORG:443/")
    assert hosted_config().origin == ORIGIN
    monkeypatch.setenv("WEALTHLENS_HOSTED_ORIGIN", ORIGIN + "/unexpected-path")
    with pytest.raises(RuntimeError, match="Origin"):
        with TestClient(app):
            pass


def test_unexpected_errors_do_not_expose_exception_values(hosted_database, caplog):
    def broken():
        raise RuntimeError("synthetic-private-value-that-must-not-leave")
    app.add_api_route("/api/v1/synthetic-error", broken)
    try:
        response = TestClient(app, base_url=ORIGIN).get("/api/v1/synthetic-error")
        assert response.status_code == 500
        assert "synthetic-private" not in response.text and "synthetic-private" not in caplog.text
        assert "request_failed" in caplog.text
    finally:
        app.router.routes[:] = [route for route in app.router.routes if getattr(route, "path", None) != "/api/v1/synthetic-error"]


def test_owner_quota_is_separate_and_catalog_cache_tracks_mtime(hosted_database, tmp_path, monkeypatch):
    import json
    import os
    from uuid import UUID
    from pathlib import Path
    from app.hosted_auth import owner_limit
    from app.tax_rules import cached_catalog, read_catalog
    from test_tax_rules import synthetic_isa
    a = activate(hosted_database, "quota-a@example.org")
    b = activate(hosted_database, "quota-b@example.org")
    owner_a = UUID(a.get("/api/v1/auth/session").json()["owner_id"])
    owner_b = UUID(b.get("/api/v1/auth/session").json()["owner_id"])
    owner_limit(hosted_database, owner_a, "synthetic-quota", 1)
    with pytest.raises(HTTPException) as limited:
        owner_limit(hosted_database, owner_a, "synthetic-quota", 1)
    assert limited.value.status_code == 429
    owner_limit(hosted_database, owner_b, "synthetic-quota", 1)
    path = tmp_path / "synthetic-cache.json"
    path.write_text(json.dumps([synthetic_isa().model_dump(mode="json")]))
    monkeypatch.setenv("WEALTHLENS_TAX_CATALOG", str(path))
    cached_catalog.cache_clear()
    original, reads = Path.open, []
    def counted(self, *args, **kwargs):
        if self == path:
            reads.append(1)
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, "open", counted)
    assert read_catalog()["rules"] and read_catalog()["rules"]
    assert len(reads) == 1
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1000))
    assert read_catalog()["rules"]
    assert len(reads) == 2


def test_password_rotation_revokes_outstanding_account_proofs(hosted_database, monkeypatch):
    from test_admin_invitations import admin_client

    admin = admin_client(hosted_database, monkeypatch)
    email = "rotation@example.org"
    owner = activate(hosted_database, email)
    uid = owner.get("/api/v1/auth/session").json()["owner_id"]
    issue_code(hosted_database, email, "reset")
    issue_email_change = admin.post(
        "/api/v1/auth/admin/email-changes", headers=WRITE,
        json={"current_email": email, "new_email": "rotation-next@example.org", "password": PASSWORD},
    )
    assert issue_email_change.status_code == 201
    changed = owner.post(
        "/api/v1/auth/password", headers=WRITE,
        json={"password": PASSWORD, "new_password": "disposable new secret phrase"},
    )
    assert changed.status_code == 204
    assert owner.get("/api/v1/auth/session").status_code == 401
    with hosted_database.connect() as db:
        assert not db.execute("SELECT 1 FROM wealthlens.access_codes WHERE email = %s", (email,)).fetchone()
        assert not db.execute("SELECT 1 FROM wealthlens.email_change_codes WHERE owner_id = %s", (uid,)).fetchone()


def test_account_deletion_clears_cookie_and_pending_proofs(hosted_database):
    email = "permanent-deletion@example.org"
    owner = activate(hosted_database, email)
    issue_code(hosted_database, email, "reset")
    removed = owner.request(
        "DELETE", "/api/v1/account", headers=WRITE, json={"password": PASSWORD, "confirmation": "DELETE"}
    )
    assert removed.status_code == 204 and "Max-Age=0" in removed.headers["set-cookie"]
    with hosted_database.connect() as db:
        assert not db.execute("SELECT 1 FROM wealthlens.access_codes WHERE email = %s", (email,)).fetchone()
        assert not db.execute("SELECT 1 FROM wealthlens.accounts WHERE email = %s", (email,)).fetchone()


def test_password_recovery_preserves_account_and_clears_email_change_proof(hosted_database, monkeypatch):
    from test_admin_invitations import admin_client

    admin = admin_client(hosted_database, monkeypatch)
    email = "recover-password@example.org"
    owner = activate(hosted_database, email)
    uid = owner.get("/api/v1/auth/session").json()["owner_id"]
    assert admin.post(
        "/api/v1/auth/admin/email-changes", headers=WRITE,
        json={"current_email": email, "new_email": "rotate-proposed@example.org", "password": PASSWORD},
    ).status_code == 201
    reset = issue_code(hosted_database, email, "reset")
    recovery = TestClient(app, base_url=ORIGIN)
    assert recovery.post("/api/v1/auth/reset", headers=WRITE, json={
        "code": reset, "password": "synthetic recovered passphrase",
    }).status_code == 200
    assert recovery.get("/api/v1/auth/session").json()["owner_id"] == uid
    assert owner.get("/api/v1/auth/session").status_code == 401
    with hosted_database.connect() as db:
        assert not db.execute("SELECT 1 FROM wealthlens.email_change_codes WHERE owner_id = %s", (uid,)).fetchone()
