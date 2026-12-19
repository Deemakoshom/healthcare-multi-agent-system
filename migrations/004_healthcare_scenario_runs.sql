-- Persist local, synthetic H1-H5 review runs and H5 approval state.
-- This stores simulation evidence only; it does not create a reservation or dispatch.
CREATE TABLE IF NOT EXISTS public.healthcare_scenario_runs (
    run_id UUID PRIMARY KEY,
    scenario_id VARCHAR(80) NOT NULL,
    simulation_time TIMESTAMPTZ NOT NULL,
    input JSONB NOT NULL,
    participating_agents JSONB NOT NULL,
    workflow_result JSONB NOT NULL,
    approval_action JSONB,
    outcome VARCHAR(32) NOT NULL CHECK (
        outcome IN ('success', 'awaiting_approval', 'unavailable')
    ),
    reason TEXT NOT NULL,
    simulated BOOLEAN NOT NULL DEFAULT TRUE CHECK (simulated = TRUE),
    external_sending BOOLEAN NOT NULL DEFAULT FALSE CHECK (external_sending = FALSE),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_healthcare_scenario_runs_created_at
    ON public.healthcare_scenario_runs (created_at DESC);

CREATE INDEX IF NOT EXISTS ix_healthcare_scenario_runs_scenario_id
    ON public.healthcare_scenario_runs (scenario_id, created_at DESC);
