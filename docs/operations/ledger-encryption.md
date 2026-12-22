# Hosted ledger encryption rollout (opt-in)

Application-layer AES-256-GCM protects the whole JSON document in
`wealthlens.workspaces.document` and `wealthlens.workspace_history.document`.
An independent, randomly generated deployment key is held by the application,
not the database, repository, or frontend. The associated context includes the
deployment key ID, owner UUID, workspace revision UUID, table and envelope
version. A document must authenticate before use. The database's ciphertext
shape constraints are an accidental-plaintext guard, not authentication.
Account IDs, revision IDs, timestamps, row counts and approximate payload size
are still visible to the database. This does not prevent an attacker with app
server/key access from reading data or prevent deletion/rollback by a database
administrator. Do not describe this as end-to-end or password-only encryption.

## Coverage and limits

Workspace save, recovery/history, transaction apply/restore, forecasts' ledger
source, income/spending validation, reviews, snapshots' ledger source, budget
processing and authorized sharing all read through the codec. Downloads and
browser/API responses necessarily expose authorized plaintext to the recipient.
Pre-cutover dumps, backups, archived WAL, replicas, old MVCC tuples, local
exports and any historical logs must be protected according to retention policy;
rewriting rows does not securely erase those copies. Database provider storage
encryption and tenant authorization/RLS are separate protections.

Not included here: separately stored transaction/budget books and their
history/results, income/spending plans, monthly snapshots/review settings,
forecast inputs/results/diagnostics, frozen share payloads, and account/admin
metadata. Some contain amounts, allocations or household information derived
from the same ledger. The client-side retirement vault is a separate feature
and key design. Inventory and protect these stores before treating the service
as fit for broader use with real financial data.

## Cutover

1. In a disposable staging DB, verify backup/restore, rollout, and rotation
   before touching any live environment. Schedule application downtime. Stop
   all old API workers, hosted instances, background writers and jobs before
   any maintenance. Do not enable automatic rolling cutover with mixed binaries.
2. Retain a protected database recovery point and verify restore. Create a
   separate 32-byte cryptographically random key in the service's secret
   manager, distinct from vault/login/session/database keys and from staging.
   Store standard Base64 of the key; never commit it or place it in command
   arguments, screenshots, chat, or logs. Store a separately protected key
   recovery copy and test access. This guide does not contain real keys.
3. Set `WEALTHLENS_LEDGER_ENCRYPTION=required`,
   `WEALTHLENS_LEDGER_ACTIVE_KEY_ID=<key-id>`, and
   `WEALTHLENS_LEDGER_KEYS_JSON={"<key-id>":"<base64-key>"}` in the secret
   environment for maintenance and deployment. Key IDs are ASCII letters,
   digits, underscore or hyphen, 1–32 characters. The mapping holds at most
   eight keys. Missing/invalid keys, unsupported versions, malformed envelopes,
   authentication failure and plaintext reads fail closed; the API has no
   plaintext-fallback mode when encryption is required.
4. In the backend, with the existing hosted DSN/config pointing to the intended
   offline database, run
   `python -m app.hosted_cli reencrypt-ledger --allow-legacy-plaintext`.
   Use a dedicated maintenance role that can see every row irrespective of RLS
   and owns both tables or has the required DDL ownership authority; never
   grant these privileges to the app runtime role. The command locks both
   tables, validates existing records/digests, re-encrypts in one transaction,
   adds validated ciphertext-only constraints and prints counts, not payloads.
   It aborts on unreadable data. Reserve this path for the small private beta;
   benchmark a batched online migration separately if volume grows.
5. Start only the new application with required encryption. Test save, read,
   archive/raw recovery, dependent budgeting/forecast paths and authorized
   sharing using synthetic accounts, with an unrelated account unable to see
   the data. Check the database holds versioned envelopes with no workspace
   content fields. Do not start accepting private real records on configuration
   alone. Missing keys and generic data readiness failures require investigating
   secret delivery and recovery; do not switch encryption off.

## Key rotation and rollback

Stop all writers, stage and retain both old and new keys in the secret manager,
set the new active key and run `python -m app.hosted_cli reencrypt-ledger`
**without** the allow-legacy option. The command authenticates old payloads and
checks history digests, rewrites both tables without changing logical revision
IDs/dates, and verifies the DB shape constraints remain in place. Restart all
instances with the new active key, verify both current and archived reads,
and keep the old key under protected recovery controls until data and backup
retention permit retiring it. Disabling encrypted mode is not rollback.
Prefer rolling forward on the encrypted release or restoring a verified
database recovery point **with its matching key set**, in a controlled offline
environment after evaluating lost writes. This change intentionally has no
plaintext downgrade command. Re-check permissions and preserve the keys
needed by backup retention and restore drills; losing all matching recovery
keys is permanent data loss.
