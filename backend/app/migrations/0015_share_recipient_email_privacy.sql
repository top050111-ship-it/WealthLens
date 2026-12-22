-- Grantors supplied an address at creation, not a right to learn future login addresses.
-- Legacy grants have no recorded generation; redact their recipient labels conservatively.
ALTER TABLE wealthlens.accounts ADD COLUMN email_generation bigint NOT NULL DEFAULT 0;
ALTER TABLE wealthlens.share_recipients ADD COLUMN granted_email_generation bigint;

-- Database-level invariant: old application revisions and operator updates
-- must also advance the address generation during a mixed-version rollout.
CREATE FUNCTION wealthlens.bump_account_email_generation()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    NEW.email_generation := OLD.email_generation + 1;
    RETURN NEW;
END;
$$;
CREATE TRIGGER account_email_generation
    BEFORE UPDATE OF email ON wealthlens.accounts
    FOR EACH ROW WHEN (OLD.email IS DISTINCT FROM NEW.email)
    EXECUTE FUNCTION wealthlens.bump_account_email_generation();
