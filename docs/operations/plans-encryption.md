# Hosted income/spending plans and review settings encryption

This independent optional scope encrypts the JSON fields
`income_plans.document`, `spending_plans.document` and
`review_settings.settings`. It uses the same audited AEAD library and
versioned format as the [workspace ledger scope](ledger-encryption.md), with
a distinct key set. AAD binds the SQL table, owner, revision, key ID and format
version, so envelopes cannot be reused between documents or accounts.
Account/revision identifiers, timestamps, record counts and approximate
payload length remain visible. Authorized exports and calculations still
access plaintext. This is application-managed encryption, not client-only
or end-to-end encryption.

## Independent launch and recovery

1. Follow the ledger runbook's staging, downtime, recovery-point protection,
   deployment secret storage and restore-drill instructions. Do not run
   any step on the live database without explicit operational approval.
2. Provision **separate** random keys in the service's secret manager as
   `WEALTHLENS_PLANS_KEYS_JSON`, select `WEALTHLENS_PLANS_ACTIVE_KEY_ID`
   and set `WEALTHLENS_PLANS_ENCRYPTION=required`. No plans configuration
   leaves this scope off by default; partial or invalid configuration and
   key material shared with ledger are rejected. A rollout of one scope
   does not turn on the other.
3. With all writers stopped, use the table-owning all-row maintenance
   role to run `python -m app.hosted_cli reencrypt-plans --allow-legacy-plaintext`
   from backend. This admits plaintext only in the maintenance transaction.
   The rewrite holds exclusive locks, preserves revision IDs and timestamps,
   and adds validated ciphertext-only storage constraints to these
   three tables. Validate save/read/export, review, sources used by
   simulation, and synthetic account isolation before any live use.
4. To rotate, stage old and new plan keys together, select the new active
   plan key, stop writers, and run `python -m app.hosted_cli reencrypt-plans`
   without the legacy flag. Verify both authorized readers and that all
   three tables use the new key, then retain old keys for historical
   backups until the recovery window allows retirement. If a matching key
   is lost, fail closed and recover using the relevant DB backup and matching
   keys; never change protection to off as a workaround.
5. Test maximum note/metadata lengths, restore and maintenance timing on
   a copy sized like the intended private beta. The command is not designed
   as a live, online or large-volume batched migration.

## Remaining scope

Only the standalone plan and review-settings rows are added here. Calculated
forecasts, snapshot reports, frozen share payloads, transaction and budget
books/histories may still contain copies or derived financial details in
separate plaintext fields; source decryption at runtime does not encrypt the
new derived records. Account/security records are unchanged. Existing
workspace/archive encryption, browser vault, and RLS pilots remain separate.
Historical backups, WAL/replicas, stale PostgreSQL row versions, exports
and logs are not retroactively sanitized. Do not represent this as readiness
for unrestricted real financial data.

Monthly snapshot rows intentionally remain outside this rewrite. The database
prohibits updates to those historical rows. Retrospective encryption requires a
dedicated migration preserving identity, history and the immutability boundary;
the plan maintenance role does not disable that trigger.
