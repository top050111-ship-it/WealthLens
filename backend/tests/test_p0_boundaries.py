"""A5/A6 regressions using synthetic identities and bounded ASGI streams."""
import asyncio
from time import perf_counter

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.hosted_auth import digest
from app.main import app
from app.password_policy import BoundedPasswords
from test_hosted import ORIGIN, PASSWORD, WRITE, activate


def test_shared_ip_successes_do_not_spend_failure_budget(hosted_database):
    activate(hosted_database, 'shared-a@example.org')
    activate(hosted_database, 'shared-b@example.org')
    client = TestClient(app, base_url=ORIGIN)
    for i in range(45):
        email = 'shared-a@example.org' if i % 2 else 'shared-b@example.org'
        response = client.post('/api/v1/auth/login', headers=WRITE, json={'email': email, 'password': PASSWORD})
        assert response.status_code == 200, (i, response.text)
    assert client.post('/api/v1/auth/login', headers=WRITE,
                       json={'email': email, 'password': 'synthetic wrong password'}).status_code == 401
    assert client.post('/api/v1/auth/login', headers=WRITE, json={'email': email, 'password': PASSWORD}).status_code == 200
    with hosted_database.connect() as db:
        row = db.execute('SELECT attempts FROM wealthlens.auth_limits WHERE key = %s',
                         (digest('network:login:testclient'),)).fetchone()
        assert row['attempts'] == 1  # success refunds only its own attempt, not earlier failures


def test_exhausted_argon_slot_has_no_unbounded_wait():
    passwords = BoundedPasswords(slots=1)
    assert passwords.slots.acquire(blocking=False)
    started = perf_counter()
    try:
        with pytest.raises(HTTPException) as failure:
            passwords.verify('synthetic unused password', 'unused hash')
        assert failure.value.status_code == 429
        assert perf_counter() - started < .5
    finally:
        passwords.slots.release()


def test_invalid_bodies_consume_owner_quota_before_validation(hosted_database):
    client = activate(hosted_database, 'invalid-quota@example.org')
    owner = client.get('/api/v1/auth/session').json()['owner_id']
    with hosted_database.connect() as db:
        db.execute('INSERT INTO wealthlens.auth_limits(key, attempts) VALUES (%s, 29)',
                   (digest(f'owner:workspace-write:{owner}'),))
    invalid = client.put('/api/v1/workspace', headers=WRITE | {'Content-Type': 'application/json'}, content=b'{invalid-json')
    assert invalid.status_code == 422
    invalid = client.put('/api/v1/workspace', headers=WRITE, json={'revision': None, 'workspace': {'assets': [None]}})
    assert invalid.status_code == 429


def test_unauthenticated_ledger_is_rejected_before_receiving_body(hosted_database):
    from app.hosted_boundary import HostedBoundary
    messages = []
    async def receive():
        raise AssertionError('unauthenticated ledger body must not be received')
    async def send(message):
        messages.append(message)
    async def never(*_args):
        raise AssertionError('unauthenticated request reached application')
    scope = {'type': 'http', 'method': 'PUT', 'path': '/api/v1/workspace', 'headers': [
        (b'origin', ORIGIN.encode()), (b'x-wealthlens', b'hosted'), (b'content-type', b'application/json')],
        'client': ('198.51.100.1', 1234)}
    asyncio.run(HostedBoundary(never)(scope, receive, send))
    assert messages[0]['status'] == 401


def test_public_auth_body_has_timeout_and_small_cap(hosted_database, monkeypatch):
    import app.hosted_boundary as boundary
    monkeypatch.setattr(boundary, 'BODY_TIMEOUT_SECONDS', .01)
    async def run(body):
        messages = []
        async def receive():
            if body is None:
                await asyncio.Event().wait()
            return {'type': 'http.request', 'body': body, 'more_body': False}
        async def send(message):
            messages.append(message)
        async def never(*_args):
            raise AssertionError('invalid buffer reached application')
        scope = {'type': 'http', 'method': 'POST', 'path': '/api/v1/auth/login', 'headers': [
            (b'origin', ORIGIN.encode()), (b'x-wealthlens', b'hosted'), (b'content-type', b'application/json')]}
        await boundary.HostedBoundary(never)(scope, receive, send)
        return messages[0]['status']
    assert asyncio.run(run(None)) == 408
    assert asyncio.run(run(b' ' * 16_385)) == 413


def test_readiness_probe_is_cached_for_a_few_seconds(hosted_database, monkeypatch):
    import app.main as main
    calls = []
    monkeypatch.setattr(main, 'hosted_schema_ready', lambda cfg: calls.append(cfg) or True)
    client = TestClient(app, base_url=ORIGIN)
    assert client.get('/api/v1/ready').status_code == 200
    assert client.get('/api/v1/ready').status_code == 200
    assert len(calls) == 1


def test_authenticated_write_cannot_wait_unbounded_for_body(hosted_database, monkeypatch):
    from test_hosted import activate
    import app.hosted_boundary as boundary

    monkeypatch.setattr(boundary, "AUTHENTICATED_BODY_TIMEOUT_SECONDS", 0.01)
    account = activate(hosted_database, "synthetic-slow-form@example.org")
    token = account.cookies.get(hosted_database.session_cookie)
    cookie_header = (hosted_database.session_cookie + "=" + token).encode()
    messages = []

    async def receive():
        await asyncio.Event().wait()

    async def send(message):
        messages.append(message)

    async def never(*_args):
        raise AssertionError("timed out write reached application")

    scope = {
        "type": "http", "method": "PUT", "path": "/api/v1/workspace",
        "headers": [
            (b"origin", ORIGIN.encode()), (b"x-wealthlens", b"hosted"),
            (b"content-type", b"application/json"), (b"cookie", cookie_header),
            (b"x-wealthlens-owner", account.headers["X-WealthLens-Owner"].encode()),
        ],
    }
    asyncio.run(boundary.HostedBoundary(never)(scope, receive, send))
    assert messages[0]["status"] == 408
    assert (b"cache-control", b"private, no-store") in messages[0]["headers"]
