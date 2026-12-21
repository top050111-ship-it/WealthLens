-- No plaintext share token, monetary/name audit payload, UA or IP columns.
ALTER TABLE wealthlens.accounts ADD COLUMN share_pruned_count bigint NOT NULL DEFAULT 0;
CREATE TABLE wealthlens.shares (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 owner_id uuid NOT NULL REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
 token_hash bytea NOT NULL UNIQUE CHECK(octet_length(token_hash)=32),
 mode text NOT NULL CHECK(mode IN ('snapshot','live')),
 scopes text[] NOT NULL CHECK(cardinality(scopes) BETWEEN 1 AND 3 AND scopes <@ ARRAY['dashboard','buckets','review']::text[]),
 hide_amounts boolean NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL,
 revoked_at timestamptz,
 frozen_payload jsonb,
 CHECK((mode='snapshot' AND frozen_payload IS NOT NULL) OR (mode='live' AND frozen_payload IS NULL))
);
CREATE INDEX shares_owner_created ON wealthlens.shares(owner_id,created_at DESC);
CREATE TABLE wealthlens.share_recipients (
 share_id uuid NOT NULL REFERENCES wealthlens.shares(id) ON DELETE CASCADE,
 recipient_id uuid NOT NULL REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
 PRIMARY KEY(share_id,recipient_id)
);
CREATE TABLE wealthlens.security_audit (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 owner_id uuid REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
 kind text NOT NULL CHECK(kind IN ('login','share_create','share_revoke','share_expiry','share_access','data_export','account_delete')),
 outcome text NOT NULL CHECK(outcome IN ('accepted','denied')),
 share_id uuid REFERENCES wealthlens.shares(id) ON DELETE SET NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK(owner_id IS NOT NULL OR (kind='account_delete' AND share_id IS NULL))
);
CREATE INDEX audit_owner_created ON wealthlens.security_audit(owner_id,created_at DESC);
