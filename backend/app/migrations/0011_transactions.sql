-- Optional transaction-derived layer. Existing ledger v1/v2 documents remain valid.
CREATE TABLE wealthlens.transaction_books (
 owner_id uuid PRIMARY KEY REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
 revision uuid NOT NULL DEFAULT gen_random_uuid(),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 document jsonb NOT NULL,
 result jsonb NOT NULL,
 ledger_revision uuid NOT NULL,
 pruned_count bigint NOT NULL DEFAULT 0
);
CREATE TABLE wealthlens.transaction_history (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 owner_id uuid NOT NULL REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 before_revision uuid,
 after_revision uuid NOT NULL,
 workspace_revision uuid NOT NULL,
 before_document jsonb,
 before_result jsonb,
 after_document jsonb NOT NULL,
 change_counts jsonb NOT NULL
);
CREATE INDEX transaction_history_owner_time ON wealthlens.transaction_history(owner_id,created_at DESC);
CREATE FUNCTION wealthlens.reject_transaction_history_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Transaction history is immutable'; END $$;
CREATE TRIGGER transaction_history_no_update BEFORE UPDATE ON wealthlens.transaction_history FOR EACH ROW EXECUTE FUNCTION wealthlens.reject_transaction_history_update();
