-- MANUAL LAB ONLY. Stop pilot traffic and unset the opt-in adapter first.
-- Do not use if these tables have acquired other RLS policies since the lab began.
BEGIN;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_policy
               WHERE polrelid IN ('wealthlens.workspaces'::regclass, 'wealthlens.workspace_history'::regclass)
                 AND polname NOT IN ('ledger_pilot_scope', 'ledger_pilot_access'))
    THEN
        RAISE EXCEPTION 'Unrelated RLS policies exist; use a reviewed manual rollback';
    END IF;
END;
$$;
REVOKE SELECT, INSERT, UPDATE ON wealthlens.workspaces FROM wealthlens_ledger_runtime;
REVOKE SELECT, INSERT, DELETE ON wealthlens.workspace_history FROM wealthlens_ledger_runtime;
REVOKE USAGE ON SCHEMA wealthlens FROM wealthlens_ledger_runtime;
DROP POLICY ledger_pilot_scope ON wealthlens.workspaces;
DROP POLICY ledger_pilot_access ON wealthlens.workspaces;
DROP POLICY ledger_pilot_scope ON wealthlens.workspace_history;
DROP POLICY ledger_pilot_access ON wealthlens.workspace_history;
ALTER TABLE wealthlens.workspaces DISABLE ROW LEVEL SECURITY;
ALTER TABLE wealthlens.workspace_history DISABLE ROW LEVEL SECURITY;
COMMIT;
