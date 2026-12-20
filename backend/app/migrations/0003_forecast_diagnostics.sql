ALTER TABLE wealthlens.forecasts ADD COLUMN failure_reason text;
ALTER TABLE wealthlens.forecasts ADD COLUMN attempt_count integer NOT NULL DEFAULT 0;
ALTER TABLE wealthlens.forecasts ADD COLUMN finished_at timestamptz;
