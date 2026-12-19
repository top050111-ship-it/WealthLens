CREATE TABLE wealthlens.accounts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    verified_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE wealthlens.access_codes (
    digest bytea PRIMARY KEY,
    email text NOT NULL,
    purpose text NOT NULL CHECK (purpose IN ('invite', 'reset')),
    expires_at timestamptz NOT NULL
);

CREATE TABLE wealthlens.sessions (
    digest bytea PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);
CREATE INDEX sessions_owner ON wealthlens.sessions(owner_id);

CREATE TABLE wealthlens.auth_limits (
    key bytea PRIMARY KEY,
    started_at timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL CHECK (attempts > 0)
);

CREATE TABLE wealthlens.workspaces (
    owner_id uuid PRIMARY KEY REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
    revision uuid NOT NULL DEFAULT gen_random_uuid(),
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE wealthlens.vaults (
    owner_id uuid PRIMARY KEY REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
    revision uuid NOT NULL DEFAULT gen_random_uuid(),
    encrypted_plan text CHECK (length(encrypted_plan) <= 4096),
    encrypted_portfolio text CHECK (length(encrypted_portfolio) <= 55000),
    updated_at timestamptz NOT NULL DEFAULT now(),
    consent_version integer NOT NULL CHECK (consent_version = 1)
);
