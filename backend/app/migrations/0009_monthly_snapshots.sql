CREATE TABLE wealthlens.monthly_snapshots (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 owner_id uuid NOT NULL REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
 month_end date NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 ledger_revision uuid NOT NULL,
 supersedes uuid REFERENCES wealthlens.monthly_snapshots(id),
 report jsonb NOT NULL,
 UNIQUE(owner_id, ledger_revision, month_end)
);
CREATE INDEX monthly_snapshots_owner_month ON wealthlens.monthly_snapshots(owner_id, month_end, created_at);

CREATE FUNCTION wealthlens.reject_snapshot_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Monthly snapshots are immutable'; END $$;
CREATE TRIGGER monthly_snapshots_no_update BEFORE UPDATE ON wealthlens.monthly_snapshots FOR EACH ROW EXECUTE FUNCTION wealthlens.reject_snapshot_update();
