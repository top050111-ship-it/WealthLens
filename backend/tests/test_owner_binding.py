"""Every hosted protected request must match the original tab's account."""
import asyncio
from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from app.hosted_auth import OWNER_HEADER, current_owner
from app.main import app
from test_hosted import ORIGIN, WRITE, PASSWORD, activate, workbook


class SyntheticSession:
    origin = ORIGIN
    session_cookie = "synthetic_session"

    def __init__(self):
        self.owner = uuid4()

    @contextmanager
    def connect(self):
        yield self

    def execute(self, sql, args):
        assert "wealthlens.sessions" in sql
        assert len(args) == 1
        return self

    def fetchone(self):
        return {"owner_id": self.owner}


def scope(cfg, *, method="GET", path="/api/v1/workspace", expected=None):
    headers = [(b"origin", ORIGIN.encode()), (b"x-wealthlens", b"profile" if path == "/api/profile" else b"hosted"),
               (b"content-type", b"application/json"), (b"cookie", f"{cfg.session_cookie}={'a'*43}".encode())]
    headers.extend((OWNER_HEADER.encode(), value.encode()) for value in expected or [])
    return {"type": "http", "method": method, "path": path, "headers": headers}


def test_owner_bound_session_bootstrap_and_reads():
    cfg = SyntheticSession()
    assert current_owner(Request(scope(cfg, path="/api/v1/auth/session")), cfg) == cfg.owner
    assert current_owner(Request(scope(cfg, expected=[str(cfg.owner)])), cfg) == cfg.owner
    for path in ("/api/v1/auth/session", "/api/v1/workspace", "/api/profile", "/api/v1/shares"):
        for expected in ([str(uuid4())], [str(cfg.owner), str(cfg.owner)], [""], [str(cfg.owner)+", " + str(cfg.owner)]):
            with pytest.raises(HTTPException) as denied:
                current_owner(Request(scope(cfg, path=path, expected=expected)), cfg)
            assert denied.value.status_code == 401
    with pytest.raises(HTTPException) as denied:
        current_owner(Request(scope(cfg)), cfg)
    assert denied.value.status_code == 401


def test_mismatch_rejected_before_body_and_quota(monkeypatch):
    import app.hosted_boundary as boundary
    cfg = SyntheticSession()
    monkeypatch.setattr(boundary, "hosted_config", lambda: cfg)
    def never_quota(*_args):
        raise AssertionError("mismatched account charged other account's quota")
    monkeypatch.setattr(boundary, "owner_limit", never_quota)
    async def never(*_args):
        raise AssertionError("mismatched account request reached body or handler")
    async def run(path, method, expected):
        messages = []
        async def send(message):
            messages.append(message)
        await boundary.HostedBoundary(never)(scope(cfg, path=path, method=method, expected=expected), never, send)
        assert messages[0]["status"] == 401
    for method, path in (("PUT", "/api/v1/workspace"), ("POST", "/api/v1/auth/admin/invitations"),
                         ("POST", "/api/v1/workspace/export"), ("DELETE", "/api/profile"),
                         ("POST", "/api/v1/auth/logout"), ("DELETE", "/api/v1/account")):
        for expected in (None, [str(uuid4())], [str(cfg.owner), str(cfg.owner)]):
            asyncio.run(run(path, method, expected))


def test_stale_tab_cannot_read_or_write_switched_account(hosted_database):
    a = activate(hosted_database, "bound-tab-a@example.org")
    b = activate(hosted_database, "bound-tab-b@example.org")
    owner_a, owner_b = a.headers[OWNER_HEADER], b.headers[OWNER_HEADER]
    # Browser tabs share cookies, but not their local owner UUID or draft state.
    stale = TestClient(app, base_url=ORIGIN, cookies=b.cookies,
                       headers={OWNER_HEADER: owner_a})
    legacy = TestClient(app, base_url=ORIGIN, cookies=b.cookies)
    assert legacy.get("/api/v1/auth/session").json()["owner_id"] == owner_b
    assert legacy.get("/api/v1/workspace").status_code == 401
    assert b.get("/api/v1/workspace").json()["workspace"] is None
    draft = workbook()
    assert stale.put("/api/v1/workspace", headers=WRITE, json={"revision": None, "workspace": draft}).status_code == 401
    assert b.get("/api/v1/workspace").json()["workspace"] is None
    b_work = workbook()
    assert b.put("/api/v1/workspace", headers=WRITE, json={"revision": None, "workspace": b_work}).status_code == 200
    for path in ("/api/v1/auth/session", "/api/v1/workspace", "/api/profile", "/api/v1/forecasts"):
        denied = stale.get(path)
        assert denied.status_code == 401 and owner_b not in denied.text
    assert stale.post("/api/v1/workspace/merge-journal", headers=WRITE,
                      json={"revision": None, "workspace": draft}).status_code == 401
    assert stale.post("/api/v1/workspace/export", headers=WRITE,
                      json={"password": PASSWORD, "basis": "saved"}).status_code == 401
    for path in ("/api/v1/auth/admin/invitations", "/api/v1/auth/logout"):
        denied = stale.post(path, headers=WRITE, json={})
        assert denied.status_code == 401 and "set-cookie" not in denied.headers
    anonymous = TestClient(app, base_url=ORIGIN).post("/api/v1/auth/logout", headers=WRITE, json={})
    assert anonymous.status_code == 401 and "set-cookie" not in anonymous.headers
    assert b.get("/api/v1/auth/session").json()["owner_id"] == owner_b
    # Reauthenticate to the original account and retain its own draft.
    login = stale.post("/api/v1/auth/login", headers=WRITE,
                       json={"email": "bound-tab-a@example.org", "password": PASSWORD})
    assert login.status_code == 200 and login.json()["owner_id"] == owner_a
    assert stale.get("/api/v1/auth/session").json()["owner_id"] == owner_a
    assert stale.put("/api/v1/workspace", headers=WRITE,
                     json={"revision": None, "workspace": draft}).status_code == 200
    assert a.get("/api/v1/workspace").json()["workspace"]["accounts"][0]["id"] == draft["accounts"][0]["id"]
    assert b.get("/api/v1/workspace").json()["workspace"]["accounts"][0]["id"] == b_work["accounts"][0]["id"]
