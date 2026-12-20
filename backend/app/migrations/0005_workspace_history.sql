-- Extensible revision history shared with future snapshot/report work.
CREATE TABLE wealthlens.workspace_history (
    owner_id uuid NOT NULL REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
    revision uuid NOT NULL,
    saved_at timestamptz NOT NULL,
    archived_at timestamptz NOT NULL DEFAULT now(),
    document jsonb NOT NULL,
    document_hash text NOT NULL CHECK (length(document_hash) = 64),
    schema_valid boolean NOT NULL,
    PRIMARY KEY (owner_id, revision)
);
CREATE INDEX workspace_history_retention ON wealthlens.workspace_history(owner_id, archived_at DESC);
