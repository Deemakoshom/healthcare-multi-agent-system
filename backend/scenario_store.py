"""PostgreSQL persistence for synthetic healthcare scenario review runs."""
from __future__ import annotations

import json
from uuid import UUID, uuid4

from sqlalchemy import text


def persist_scenario_result(result: dict, run_id: str | None = None) -> str:
    """Insert a new review run or update its pending H5 approval record.

    Approval updates are constrained to an existing pending run, so a repeated
    click cannot create a second run or turn an unavailable run into an approval.
    """
    from backend.database import engine

    chosen_id = UUID(run_id) if run_id else uuid4()
    values = {
        "run_id": str(chosen_id),
        "scenario_id": result["input"]["scenario_id"],
        "simulation_time": result["simulation_time"],
        "input": json.dumps(result["input"]),
        "participating_agents": json.dumps(result["participating_agents"]),
        "workflow_result": json.dumps(result["workflow"]),
        "approval_action": json.dumps(result["approval_action"]) if result.get("approval_action") else None,
        "outcome": result["outcome"],
        "reason": result["reason"],
    }

    with engine.begin() as connection:
        if run_id:
            existing = connection.execute(text("""
                SELECT input, outcome
                FROM public.healthcare_scenario_runs
                WHERE run_id = CAST(:run_id AS UUID)
            """), {"run_id": str(chosen_id)}).mappings().first()
            if not existing or existing["outcome"] != "awaiting_approval":
                raise LookupError("No pending H5 review run exists for this approval.")
            original_input = existing["input"]
            if isinstance(original_input, str):
                original_input = json.loads(original_input)
            original_input = dict(original_input)
            approved_input = dict(result["input"])
            original_input.pop("human_approval", None)
            approved_input.pop("human_approval", None)
            if original_input != approved_input:
                raise LookupError("Approval inputs do not match the original pending run.")
            updated = connection.execute(text("""
                UPDATE public.healthcare_scenario_runs
                SET input = CAST(:input AS JSONB),
                    participating_agents = CAST(:participating_agents AS JSONB),
                    workflow_result = CAST(:workflow_result AS JSONB),
                    approval_action = CAST(:approval_action AS JSONB),
                    outcome = :outcome,
                    reason = :reason,
                    updated_at = NOW()
                WHERE run_id = CAST(:run_id AS UUID)
                  AND scenario_id = :scenario_id
                  AND outcome = 'awaiting_approval'
            """), values)
            if updated.rowcount != 1:
                raise LookupError("No pending H5 review run exists for this approval.")
        else:
            connection.execute(text("""
                INSERT INTO public.healthcare_scenario_runs (
                    run_id, scenario_id, simulation_time, input,
                    participating_agents, workflow_result, approval_action, outcome, reason,
                    simulated, external_sending
                ) VALUES (
                    CAST(:run_id AS UUID), :scenario_id, CAST(:simulation_time AS TIMESTAMPTZ),
                    CAST(:input AS JSONB), CAST(:participating_agents AS JSONB),
                    CAST(:workflow_result AS JSONB), CAST(:approval_action AS JSONB),
                    :outcome, :reason, TRUE, FALSE
                )
            """), values)
    return str(chosen_id)


def list_scenario_runs(limit: int = 20) -> list[dict]:
    """Return recent synthetic review runs, newest first."""
    from backend.database import engine

    with engine.connect() as connection:
        rows = connection.execute(text("""
            SELECT run_id, scenario_id, simulation_time, input,
                   participating_agents, workflow_result, approval_action, outcome, reason,
                   simulated, external_sending, created_at, updated_at
            FROM public.healthcare_scenario_runs
            ORDER BY created_at DESC
            LIMIT :limit
        """), {"limit": limit}).mappings()
        return [dict(row) for row in rows]
