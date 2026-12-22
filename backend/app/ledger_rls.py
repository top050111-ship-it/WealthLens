"""Opt-in direct ledger route connection. Never accept owner identity from the HTTP body."""

import os
from contextlib import contextmanager
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from .hosted_db import HostedConfig, validate_dsn

RUNTIME_ROLE = "wealthlens_ledger_runtime"
OWNER_SETTING = "wealthlens.ledger_owner_id"
LEDGER_TABLES = ("workspaces", "workspace_history")

# Validate deployment posture inside the same transaction that will run ledger SQL.
# DBA-controlled policy definitions/schema are trusted; this is not a catalog audit.
PRINCIPAL_CHECK = """
    SELECT r.oid, r.rolname = %s AND current_user = session_user
           AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolbypassrls OR r.rolcreaterole
                                    OR r.rolcreatedb OR r.rolreplication OR r.rolinherit)
           AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members WHERE member = r.oid)
           AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname = 'wealthlens' AND nspowner = r.oid)
           AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE datname = current_database() AND datdba = r.oid)
           AS accepted
      FROM pg_catalog.pg_roles AS r WHERE r.rolname = current_user
"""
EXTRA_PRIVILEGES_CHECK = """
    SELECT has_schema_privilege(current_user, 'wealthlens', 'CREATE') OR EXISTS(
        SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'wealthlens' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
           AND c.relname::text <> ALL(%s)
           AND (has_table_privilege(current_user, c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                OR has_any_column_privilege(current_user, c.oid, 'SELECT,INSERT,UPDATE,REFERENCES'))
    ) AS unsafe
"""
POLICY_CHECK = """
    SELECT c.relname, c.relrowsecurity, c.relowner,
           has_table_privilege(current_user, c.oid, 'TRUNCATE,REFERENCES,TRIGGER')
           OR has_any_column_privilege(current_user, c.oid, 'REFERENCES')
           OR CASE WHEN c.relname = 'workspaces' THEN has_table_privilege(current_user, c.oid, 'DELETE')
                   ELSE has_table_privilege(current_user, c.oid, 'UPDATE')
                        OR has_any_column_privilege(current_user, c.oid, 'UPDATE') END AS extra,
           EXISTS(SELECT 1 FROM pg_catalog.pg_policy p
                  WHERE p.polrelid = c.oid AND p.polname = 'ledger_pilot_scope'
                    AND NOT p.polpermissive AND p.polcmd = '*' AND %s::oid = ANY(p.polroles)) AS scoped,
           EXISTS(SELECT 1 FROM pg_catalog.pg_policy p
                  WHERE p.polrelid = c.oid AND p.polname = 'ledger_pilot_access'
                    AND p.polpermissive AND p.polcmd = '*' AND %s::oid = ANY(p.polroles)) AS access
      FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'wealthlens' AND c.relname::text = ANY(%s)
"""


def database_target(settings: dict) -> tuple:
    host, hostaddr = settings.get("host", ""), settings.get("hostaddr", "")
    port = settings.get("port") or os.getenv("PGPORT") or "5432"
    name = settings.get("dbname", "")
    if not host or not name or any("," in value for value in (host, hostaddr, port)):
        raise ValueError("Pilot requires a single explicit database endpoint and database name")
    return (host if host.startswith("/") else host.lower(), hostaddr, port, name)


@contextmanager
def connect_ledger(cfg: HostedConfig, owner: UUID):
    dsn = os.getenv("WEALTHLENS_LEDGER_RLS_DATABASE_URL")
    if dsn is None:
        with cfg.connect() as db:
            yield db
        return

    # Depend on a resolved authenticated Owner UUID, never an account ID in a form.
    if not isinstance(owner, UUID) or not dsn.strip():
        raise psycopg.OperationalError("Ledger RLS pilot has no authenticated owner or configured DSN")
    try:
        settings = validate_dsn(dsn)
        if database_target(settings) != database_target(validate_dsn(cfg.database_url)):
            raise ValueError("Pilot DSN targets a different database")
    except ValueError:
        raise psycopg.OperationalError("Ledger RLS pilot DSN must target the primary database endpoint") from None
    # psycopg starts a transaction at first SQL. Do not use connection/session-scoped
    # tenant state or server-prepared statements, including under transaction pooling.
    settings.update(connect_timeout=3, row_factory=dict_row, prepare_threshold=None)
    with psycopg.connect(**settings) as db:
        principal = db.execute(PRINCIPAL_CHECK, (RUNTIME_ROLE,)).fetchone()
        if not principal or not principal["accepted"]:
            raise psycopg.OperationalError("Ledger RLS pilot requires its restricted login")
        if db.execute(EXTRA_PRIVILEGES_CHECK, (list(LEDGER_TABLES),)).fetchone()["unsafe"]:
            raise psycopg.OperationalError("Ledger RLS pilot login has unrelated application privileges")
        role = principal["oid"]
        policies = db.execute(POLICY_CHECK, (role, role, list(LEDGER_TABLES))).fetchall()
        if {row["relname"] for row in policies} != set(LEDGER_TABLES) or any(
            not row["relrowsecurity"] or row["relowner"] == role or not row["scoped"] or not row["access"] or row["extra"]
            for row in policies
        ):
            raise psycopg.OperationalError("Ledger RLS pilot database policy is missing or unsafe")
        ctx = db.execute(
            "SELECT NULLIF(current_setting(%s, true), '') AS tenant, current_setting('row_security') AS rls",
            (OWNER_SETTING,),
        ).fetchone()
        if ctx["tenant"] is not None or ctx["rls"] != "on":
            raise psycopg.OperationalError("Ledger RLS pilot connection inherited an unsafe tenant context")
        db.execute(
            """SELECT set_config(%s, %s, true), set_config('statement_timeout', '15000', true),
                      set_config('lock_timeout', '3000', true)""",
            (OWNER_SETTING, str(owner)),
        )
        yield db
