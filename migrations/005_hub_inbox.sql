-- Durable intake for synthetic Integration Hub v3 events addressed to Healthcare.
-- Acceptance records the envelope only; this does not execute agents or dispatch.
CREATE TABLE IF NOT EXISTS public.hub_inbox_messages (
    message_id UUID PRIMARY KEY,
    correlation_id UUID NOT NULL,
    relationship_id VARCHAR(8) NOT NULL,
    contract_key VARCHAR(120) NOT NULL,
    source_module VARCHAR(40) NOT NULL,
    source_agent_id VARCHAR(120) NOT NULL,
    target_module VARCHAR(40) NOT NULL CHECK (target_module = 'healthcare'),
    event_type VARCHAR(120) NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    payload_hash CHAR(64) NOT NULL,
    envelope JSONB NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'received'
        CHECK (status IN ('received', 'processed')),
    simulated BOOLEAN NOT NULL DEFAULT TRUE CHECK (simulated = TRUE),
    processed_run_id UUID,
    processed_at TIMESTAMPTZ
);

-- Idempotent upgrade for installs that already applied the first inbox patch.
ALTER TABLE public.hub_inbox_messages
    ADD COLUMN IF NOT EXISTS processed_run_id UUID;
ALTER TABLE public.hub_inbox_messages
    ADD COLUMN IF NOT EXISTS processed_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS ix_hub_inbox_received_at
    ON public.hub_inbox_messages (received_at DESC);

CREATE INDEX IF NOT EXISTS ix_hub_inbox_contract_received
    ON public.hub_inbox_messages (contract_key, received_at DESC);

-- Run as a database owner/admin, using the same least-privilege app role as
-- the scenario persistence migration. No delete or schema-creation grants.
GRANT USAGE ON SCHEMA public TO healthcare_app;
GRANT SELECT, INSERT, UPDATE ON public.hub_inbox_messages TO healthcare_app;
