CREATE TABLE profiles (
  owner_id TEXT PRIMARY KEY NOT NULL,
  revision TEXT NOT NULL,
  encrypted_plan TEXT CHECK (length(encrypted_plan) <= 4096),
  updated_at INTEGER NOT NULL,
  consent_version INTEGER NOT NULL
);
