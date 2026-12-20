CREATE TABLE wealthlens.spending_plans (
    owner_id uuid PRIMARY KEY REFERENCES wealthlens.accounts(id) ON DELETE CASCADE,
    revision uuid NOT NULL DEFAULT gen_random_uuid(),
    document jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
