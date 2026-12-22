-- One manually delivered, short-lived proof per account. No plaintext code.
CREATE TABLE wealthlens.email_change_codes (
    owner_id uuid PRIMARY KEY REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
    digest bytea NOT NULL UNIQUE CHECK (octet_length(digest) = 32),
    current_email text NOT NULL,
    new_email text NOT NULL,
    expires_at timestamptz NOT NULL,
    CHECK (current_email <> new_email)
);
