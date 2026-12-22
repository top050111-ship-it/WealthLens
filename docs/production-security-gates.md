# Production security gates — staged ledger controls

This is a staged engineering path, **not a production feature activation or certification**. The existing synthetic-only preview remains on its tested commit. Never run pilot installation or encryption maintenance commands against the live preview or actual personal records to try them out.

## Why separate the controls?

- PostgreSQL row-level security (RLS) is additional protection against unintended cross-owner queries from authenticated application routes. A separate runtime login must have no ownership, privilege escalation, or `BYPASSRLS`. Application authorization remains required. A transaction-local trusted owner context does not defend against someone who already controls that DB credential and can issue arbitrary SQL. Account bootstrap/recovery, cross-account sharing, forecast worker/maintenance and deletion paths have different authorization needs; a partial ledger pilot must not be represented as system-wide RLS.
- Application-level authenticated encryption of the ledger and ledger revision history is a separate protection from HTTPS and provider disk encryption. An attacker with a database-only copy cannot read encrypted payloads without keys; an attacker who controls the running application/key store may be able to read them. The ciphertext must bind table, owner and revision, reject tampering, and not accept plaintext when strict mode is enabled. Loss of a key can mean permanent data loss. This is not browser-only or end-to-end encryption.

## Data inventory outside the main ledger

| Data | Required further review before real-data use |
| --- | --- |
| `income_plans`, `spending_plans`, `review_settings` | Separate opt-in encryption scope; key setup and deployed integration still require staging rehearsal |
| `transaction_books`, `transaction_history` | Contributions, trades, resulting balances and before/after records |
| `budget_books`, `budget_history` | Spending amounts and categories |
| `monthly_snapshots`, `forecasts` | Derived net worth, projected scenarios and user assumptions remain outside encryption scope |
| `shares`, `share_recipients` | Frozen projections, ACLs, expiry and revocation; recipient-specific scope |
| `accounts`, `sessions`, access/recovery/email-change codes and audit | Identity, token lifecycle, access control, retention and redacted logs |
| `vaults` | Existing browser-encrypted plan/portfolio with its separate key and recovery semantics |

Do not store real values in the synthetic-only environment merely because the main ledger or its history has encryption. Derived data may reveal the same amounts.

## Release gates

1. Review authorization/data-flow inventory and reconcile restricted owner-route, share, identity, worker and maintenance roles. Prove cross-tenant reads, writes, deletes, export and restore fail for the wrong account and for absent tenant context; also prove session/transaction reset and legitimate sharing.
2. Dry-run encryption/backfill/rotation and key recovery on an isolated synthetic DB with representative ledger histories. The [synthetic encrypted backup and restore drill](SYNTHETIC_BACKUP_DRILL.md) is available for this preparation; it does not configure production backups. Stop all old writers before cutover; keep a recoverable encrypted backup, verify counts and readability, and use a reviewed maintenance role. Do not print keys, plaintext or personal metadata in diagnostics or commit them to Git.
3. Deploy a separate staging instance and DB with distinct secrets, least privilege and closed invite registration. Independently verify production configuration, backups/restores, rate limits, monitoring, log redaction, email verification, incident response and supported deletion. Use synthetic testing only.
4. Review privacy handling, providers/regions, retention and user notices with qualified advice; evaluate financial regulation before any brokerage aggregation, order execution or advisory feature. Obtain independent security testing before admitting real data.

Reference standards: [OWASP ASVS](https://asvs.owasp.org/), [PostgreSQL row-security policies](https://www.postgresql.org/docs/current/ddl-rowsecurity.html), [Neon point-in-time recovery](https://neon.com/docs/postgres/backup-restore/branch-restore), [Korean privacy law portal](https://www.privacy.go.kr/front/contents/cntntsView.do?contsNo=81).
