# Hosted ledger RLS pilot (disposable environments only)

This is a **default-off** PostgreSQL defense-in-depth pilot for the hosted FastAPI app. Normal migrations, startup, deploy manifests, credentials, and the separate ChatGPT Sites/D1 application do not change. Neither lab SQL file is in the application's automatic migrations directory.

## What is covered

- A dedicated `wealthlens_ledger_runtime` login, explicitly not the schema/table/database owner, superuser, a member of another role, or a role with BYPASSRLS, replication, or role/database creation.
- Only the ordinary ledger HTTP read/write/validate/merge/migrate paths and history/read-backup/restore paths use the adapter. Export/analysis and existing routed planner/income reads use the same adapter when they call the direct ledger reader. The SQL allowlist is exactly `wealthlens.workspaces` and `wealthlens.workspace_history`; current ledger deletion, truncation, and access to credential or share tables are **not** granted.
- Once the app resolves the authenticated server-side session to an owner UUID, one connection/transaction does the role and policy checks, applies a transaction-local owner setting, and runs its parameterized SQL. Neither the JSON payload nor a caller-supplied header sets the UUID. The restrictive policies apply to both visible rows and inserted/updated rows. Empty context sees no rows. The existing application predicates remain in place.
- Explicitly configured but empty, wrongly privileged, or unconfigured database/role/policy fails the ledger request; it does not fall back to the privileged DSN. Omitting the variable restores the pre-pilot app path.
- The app disables persistent prepared statements on the pilot connection. Transaction-local state was tested with multiple committed and rolled-back transactions on one physical local PostgreSQL connection. A specific PgBouncer/Neon pooled endpoint, behavior under live network failure, and long-running connection load have **not** been tested; stage the exact pool and verify no session state leaks across reused connections before adopting it.

## Local pilot setup

Make a fresh disposable copy with synthetic accounts and data. Do not point the script at the deployed database. Apply the normal app migrations using the database owner, and verify the **original** primary app role still owns the two existing ledger tables (or use a purpose-built isolated lab with an explicit owner role). Then provision a new database login matching this role exactly, setting its credential through your secret manager or your database operator's secure mechanism:

```sql
CREATE ROLE wealthlens_ledger_runtime LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS
    NOCREATEDB NOCREATEROLE NOREPLICATION;
```

As the table owner, run `backend/labs/ledger_rls/install.sql` with error-stop enabled on that synthetic database. Use a protected environment variable, never a repo, chat, URL parameter or stdout, to configure `WEALTHLENS_LEDGER_RLS_DATABASE_URL` with the restricted login to this **same** database. Both DSNs must name the same single host, host-address override (if any), effective port and explicit database name; a pooled hostname and its direct hostname are intentionally not considered equivalent. This is configuration matching, not a backend-cluster identity proof. The existing `WEALTHLENS_HOSTED_DATABASE_URL` stays untouched. The existing verified-TLS rules also apply to the new DSN. Do not grant the new login permissions outside the two ledger tables or make it a member of any other role.

Smoke-test two synthetic accounts: sign in, create two separate ledgers, update and read back revision history, recover one version, and verify that account B cannot access account A's data. Test both shared snapshot/live ACLs, login/invites/email-change, and worker and maintenance flows under their existing roles. The health endpoints are unchanged; passing health alone does not verify the pilot is correctly configured.

### Rollback

Stop pilot traffic and **unset** the pilot environment variable on each instance before manually running `backend/labs/ledger_rls/rollback.sql` as the table owner. This removes the narrow grants and pilot policies, not rows or schema columns. The script refuses to disable RLS when other policies are present. Remove/revoke the pilot login separately after verifying no dependencies, and do not use a fallback DSN with that restricted login.

## Security limits and later stages

- The custom PostgreSQL setting is a **trusted app-to-DB context**, not a user credential. Anyone who obtains the restricted DSN, or an arbitrary SQL execution path on that connection, can set another tenant UUID. The pilot stops unscoped or wrongly filtered ledger queries when the correctly authenticated API supplies the scope; it does not stop stolen DB credentials, arbitrary SQL, privileged operators, or disclosure from backups. It does not encrypt any row.
- The primary host role still bypasses these policies as table owner, intentionally preserving auth bootstrap, admin/invite/reset/login, account deletion, shared snapshot/live ACLs, forecast worker queues, transaction/budget propagation, other owner tables and scheduled retention. Those paths do **not** receive database-enforced tenant isolation from this pilot; access remains controlled by their existing app checks. The hosted process still holds its original primary credential, so compromise of that process or credential remains out of scope. Do not switch the entire application to the restricted pilot role.
- Before real-data rollout, split bootstrap/auth, tenant routes, sharing, forecast worker, migration and retention roles; redesign first-login and cross-tenant/queue operations as narrowly typed, audited interfaces; review grants, security-definer exposure, pool reset semantics, observability and RLS on remaining owner tables; verify the actual deployed test backend end-to-end. This branch does not enable RLS everywhere and is not production sign-off.
