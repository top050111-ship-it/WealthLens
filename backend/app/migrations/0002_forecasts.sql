CREATE TABLE wealthlens.forecasts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
    input_key bytea NOT NULL,
    input jsonb NOT NULL,
    state text NOT NULL DEFAULT 'queued'
        CHECK (state IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    submitted_at timestamptz NOT NULL DEFAULT now(),
    attempt uuid,
    lease_until timestamptz,
    result jsonb,
    UNIQUE (owner_id, input_key)
);
CREATE INDEX forecast_queue ON wealthlens.forecasts(submitted_at) WHERE state IN ('queued', 'running');
