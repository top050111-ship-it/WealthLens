-- Extend the existing recovery history; financial originals remain plaintext JSONB.
ALTER TABLE wealthlens.workspaces ADD COLUMN history_pruned_count bigint NOT NULL DEFAULT 0;
ALTER TABLE wealthlens.workspaces ADD COLUMN history_pruned_at timestamptz;
