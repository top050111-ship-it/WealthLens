-- One record per configured admin and seed generation. No seed or OTP is stored.
CREATE TABLE wealthlens.admin_totp_uses (
    owner_id uuid NOT NULL REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
    seed_id bytea NOT NULL CHECK (octet_length(seed_id) = 32),
    last_counter bigint NOT NULL CHECK (last_counter >= 0),
    PRIMARY KEY (owner_id, seed_id)
);
