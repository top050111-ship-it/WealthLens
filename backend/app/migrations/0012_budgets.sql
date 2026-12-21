CREATE TABLE wealthlens.budget_books (
 owner_id uuid PRIMARY KEY REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
 revision uuid NOT NULL DEFAULT gen_random_uuid(),
 document jsonb NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 pruned_count bigint NOT NULL DEFAULT 0
);
CREATE TABLE wealthlens.budget_history (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 owner_id uuid NOT NULL REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 before_document jsonb,
 after_document jsonb NOT NULL,
 source_revision uuid,
 after_revision uuid NOT NULL
);
CREATE INDEX budget_history_owner_time ON wealthlens.budget_history(owner_id,created_at DESC);
CREATE TRIGGER budget_history_no_update BEFORE UPDATE ON wealthlens.budget_history FOR EACH ROW EXECUTE FUNCTION wealthlens.reject_transaction_history_update();
