ALTER TABLE wealthlens.sessions ADD COLUMN id uuid NOT NULL DEFAULT gen_random_uuid();
CREATE UNIQUE INDEX sessions_id ON wealthlens.sessions(id);
ALTER TABLE wealthlens.sessions ADD COLUMN created_at timestamptz;
UPDATE wealthlens.sessions SET created_at = expires_at - interval '8 hours';
ALTER TABLE wealthlens.sessions ALTER COLUMN created_at SET NOT NULL;
ALTER TABLE wealthlens.sessions ALTER COLUMN created_at SET DEFAULT now();
CREATE INDEX auth_limits_started ON wealthlens.auth_limits(started_at);
