"""Defense regression against real WealthLens tables in a disposable PostgreSQL database."""

from pathlib import Path
import secrets
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import conninfo, sql
from psycopg.types.json import Jsonb

from app.ledger_rls import OWNER_SETTING, RUNTIME_ROLE, connect_ledger
from test_hosted import WRITE, activate, workbook
from test_p7_sharing import create, open_link, setup

LAB = Path(__file__).resolve().parents[1] / "labs" / "ledger_rls"
ENV = "WEALTHLENS_LEDGER_RLS_DATABASE_URL"


def sql_file(cfg, name):
    with psycopg.connect(cfg.database_url, autocommit=True) as db:
        db.execute((LAB / name).read_text(encoding="utf-8"))


@pytest.fixture
def ledger_pilot(hosted_database, monkeypatch):
    password = secrets.token_urlsafe(32)
    with hosted_database.connect() as db:
        db.execute(
            """DO $$ BEGIN
                 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wealthlens_ledger_runtime') THEN
                    CREATE ROLE wealthlens_ledger_runtime LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS
                        NOCREATEDB NOCREATEROLE NOREPLICATION;
                 END IF;
               END $$"""
        )
        db.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(RUNTIME_ROLE), sql.Literal(password)))
    sql_file(hosted_database, "install.sql")
    runtime = conninfo.make_conninfo(hosted_database.database_url, user=RUNTIME_ROLE, password=password)
    monkeypatch.setenv(ENV, runtime)
    return hosted_database, runtime


def identity(client):
    return UUID(client.get("/api/v1/auth/session").json()["owner_id"])


def put(client, revision=None, spending=2_000_000):
    data = workbook()
    data["spending_krw"] = spending
    return client.put("/api/v1/workspace", headers=WRITE, json={"revision": revision, "workspace": data})


def test_direct_ledger_and_history_routes_use_restricted_tenant(ledger_pilot):
    cfg, _ = ledger_pilot
    a = activate(cfg, "ledger-a@example.org")
    b = activate(cfg, "ledger-b@example.org")
    first = put(a)
    assert first.status_code == 200, first.text
    other = put(b, spending=333_333)
    assert other.status_code == 200, other.text
    rev = first.json()["revision"]
    # Use the same workspace (including its append-only journal) for a normal revision.
    data = first.json()["workspace"]
    data["spending_krw"] = 1_234_567
    updated = a.put("/api/v1/workspace", headers=WRITE, json={"revision": rev, "workspace": data})
    assert updated.status_code == 200, updated.text
    history = a.get("/api/v1/workspace/history")
    assert history.status_code == 200 and history.json()["entries"][0]["revision"] == rev
    assert b.get("/api/v1/workspace/history").json()["entries"] == []
    assert b.get("/api/v1/workspace").json()["workspace"]["spending_krw"] == 333_333


def test_policy_without_app_predicate_and_connection_context_reset(ledger_pilot):
    cfg, runtime = ledger_pilot
    a = activate(cfg, "sql-a@example.org")
    b = activate(cfg, "sql-b@example.org")
    uid_a, uid_b = identity(a), identity(b)
    for client in (a, b):
        initial = put(client)
        assert initial.status_code == 200
        saved = initial.json()
        assert client.put("/api/v1/workspace", headers=WRITE, json={
            "revision": saved["revision"], "workspace": saved["workspace"],
        }).status_code == 200
    with psycopg.connect(runtime) as db:
        with db.transaction():
            assert db.execute("SELECT owner_id FROM wealthlens.workspaces").fetchall() == []
            db.execute("SELECT set_config(%s,%s,true)", (OWNER_SETTING, str(uid_a)))
            assert db.execute("SELECT owner_id FROM wealthlens.workspaces").fetchall() == [(uid_a,)]
            assert db.execute("SELECT owner_id FROM wealthlens.workspace_history").fetchall() == [(uid_a,)]
            assert db.execute("UPDATE wealthlens.workspaces SET document = document WHERE owner_id=%s", (uid_b,)).rowcount == 0
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute("INSERT INTO wealthlens.workspaces(owner_id,document) VALUES(%s,%s)", (uid_b, Jsonb(workbook())))
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute("UPDATE wealthlens.workspaces SET owner_id=%s WHERE owner_id=%s", (uid_b, uid_a))
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute("SELECT id FROM wealthlens.accounts")
        with db.transaction():
            assert db.execute("SELECT owner_id FROM wealthlens.workspaces").fetchall() == []
            db.execute("SELECT set_config(%s,%s,true)", (OWNER_SETTING, str(uid_b)))
            assert db.execute("SELECT owner_id FROM wealthlens.workspaces").fetchall() == [(uid_b,)]
            assert db.execute("DELETE FROM wealthlens.workspace_history WHERE owner_id=%s", (uid_a,)).rowcount == 0
        with pytest.raises(RuntimeError), db.transaction():
            db.execute("SELECT set_config(%s,%s,true)", (OWNER_SETTING, str(uid_a)))
            raise RuntimeError("synthetic rollback")
        with db.transaction():
            assert db.execute("SELECT owner_id FROM wealthlens.workspaces").fetchall() == []
    # Old maintenance/admin path is deliberately unchanged and remains privileged.
    with cfg.connect() as db:
        assert {row["owner_id"] for row in db.execute("SELECT owner_id FROM wealthlens.workspaces")} == {uid_a, uid_b}


def test_enabled_configuration_unsafe_or_missing_fails_closed(ledger_pilot, monkeypatch):
    cfg, runtime = ledger_pilot
    a = activate(cfg, "rls-fail-closed@example.org")
    assert put(a).status_code == 200
    monkeypatch.setenv(ENV, cfg.database_url)
    assert a.get("/api/v1/workspace").status_code == 503
    monkeypatch.setenv(ENV, "")
    assert a.get("/api/v1/workspace").status_code == 503
    monkeypatch.setenv(ENV, conninfo.make_conninfo(runtime, dbname="other_database"))
    assert a.get("/api/v1/workspace").status_code == 503
    monkeypatch.setenv(ENV, runtime)
    with cfg.connect() as db:
        db.execute("GRANT SELECT ON wealthlens.accounts TO wealthlens_ledger_runtime")
    assert a.get("/api/v1/workspace").status_code == 503
    with cfg.connect() as db:
        db.execute("REVOKE SELECT ON wealthlens.accounts FROM wealthlens_ledger_runtime")
        db.execute("GRANT TRUNCATE ON wealthlens.workspaces TO wealthlens_ledger_runtime")
    assert a.get("/api/v1/workspace").status_code == 503
    with cfg.connect() as db:
        db.execute("REVOKE TRUNCATE ON wealthlens.workspaces FROM wealthlens_ledger_runtime")
        db.execute("ALTER TABLE wealthlens.workspaces DISABLE ROW LEVEL SECURITY")
    assert a.get("/api/v1/workspace").status_code == 503
    monkeypatch.delenv(ENV)
    assert a.get("/api/v1/workspace").status_code == 200


def test_share_scope_and_manual_rollback_preserve_existing_behavior(ledger_pilot, monkeypatch):
    cfg, _ = ledger_pilot
    owner, recipient, outsider, _, _ = setup(cfg)
    share, _, _ = create(owner, mode="live")
    assert open_link(recipient, share["token"]).status_code == 200
    assert open_link(outsider, share["token"]).status_code == 404
    monkeypatch.delenv(ENV)
    sql_file(cfg, "rollback.sql")
    assert owner.get("/api/v1/workspace").status_code == 200
    assert open_link(recipient, share["token"]).status_code == 200
    with cfg.connect() as db:
        assert not db.execute(
            "SELECT has_table_privilege(%s, 'wealthlens.workspaces','SELECT') AS readable", (RUNTIME_ROLE,)
        ).fetchone()["readable"]


def test_adapter_rejects_untrusted_identity_and_rolls_back(ledger_pilot):
    cfg, runtime = ledger_pilot
    a = activate(cfg, "rls-rollback@example.org")
    uid = identity(a)
    with pytest.raises(psycopg.OperationalError), connect_ledger(cfg, str(uid)):
        pytest.fail("string identity must never get a connection")
    with pytest.raises(RuntimeError), connect_ledger(cfg, uid) as db:
        db.execute("INSERT INTO wealthlens.workspaces(owner_id,document) VALUES(%s,%s)", (uid, Jsonb(workbook())))
        raise RuntimeError("abort synthetic ledger mutation")
    assert a.get("/api/v1/workspace").json()["workspace"] is None
    with psycopg.connect(runtime) as db:
        assert db.execute("SELECT owner_id FROM wealthlens.workspaces WHERE owner_id=%s", (uuid4(),)).fetchall() == []
