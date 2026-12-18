ALTER TABLE profiles ADD COLUMN encrypted_portfolio TEXT CHECK (length(encrypted_portfolio) <= 55000);
