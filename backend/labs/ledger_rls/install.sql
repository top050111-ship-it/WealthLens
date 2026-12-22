-- MANUAL LAB ONLY. Run after the normal app migrations as the table owner,
-- on a disposable branch, after creating the dedicated login (see docs).
BEGIN;
DO $$
DECLARE runtime pg_catalog.pg_roles%ROWTYPE;
BEGIN
    SELECT * INTO runtime FROM pg_catalog.pg_roles WHERE rolname = 'wealthlens_ledger_runtime';
    IF NOT FOUND OR NOT runtime.rolcanlogin OR runtime.rolsuper OR runtime.rolbypassrls
       OR runtime.rolcreaterole OR runtime.rolcreatedb OR runtime.rolreplication OR runtime.rolinherit
       OR EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members WHERE member = runtime.oid)
       OR EXISTS (SELECT 1 FROM pg_catalog.pg_class WHERE oid IN
            ('wealthlens.workspaces'::regclass, 'wealthlens.workspace_history'::regclass)
            AND (relowner = runtime.oid OR relrowsecurity OR relforcerowsecurity))
       OR EXISTS (SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname = 'wealthlens' AND nspowner = runtime.oid)
       OR EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE datname = current_database() AND datdba = runtime.oid)
    THEN
        RAISE EXCEPTION 'Use a fresh non-owner, NOINHERIT, NOBYPASSRLS ledger login on unchanged tables';
    END IF;
END;
$$;

GRANT USAGE ON SCHEMA wealthlens TO wealthlens_ledger_runtime;
GRANT SELECT, INSERT, UPDATE ON wealthlens.workspaces TO wealthlens_ledger_runtime;
GRANT SELECT, INSERT, DELETE ON wealthlens.workspace_history TO wealthlens_ledger_runtime;

ALTER TABLE wealthlens.workspaces ENABLE ROW LEVEL SECURITY;
ALTER TABLE wealthlens.workspace_history ENABLE ROW LEVEL SECURITY;

-- Both a permissive grant and a restrictive ceiling are intentional. A later
-- permissive policy must not broaden this role outside the active owner.
CREATE POLICY ledger_pilot_access ON wealthlens.workspaces
    AS PERMISSIVE FOR ALL TO wealthlens_ledger_runtime USING (true) WITH CHECK (true);
CREATE POLICY ledger_pilot_scope ON wealthlens.workspaces
    AS RESTRICTIVE FOR ALL TO wealthlens_ledger_runtime
    USING (owner_id = NULLIF(current_setting('wealthlens.ledger_owner_id', true), '')::uuid)
    WITH CHECK (owner_id = NULLIF(current_setting('wealthlens.ledger_owner_id', true), '')::uuid);
CREATE POLICY ledger_pilot_access ON wealthlens.workspace_history
    AS PERMISSIVE FOR ALL TO wealthlens_ledger_runtime USING (true) WITH CHECK (true);
CREATE POLICY ledger_pilot_scope ON wealthlens.workspace_history
    AS RESTRICTIVE FOR ALL TO wealthlens_ledger_runtime
    USING (owner_id = NULLIF(current_setting('wealthlens.ledger_owner_id', true), '')::uuid)
    WITH CHECK (owner_id = NULLIF(current_setting('wealthlens.ledger_owner_id', true), '')::uuid);
COMMIT;
