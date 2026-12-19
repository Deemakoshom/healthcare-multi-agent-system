"""Explicit, idempotent processing of stored synthetic Emergency events."""
from __future__ import annotations

import json
from uuid import UUID, uuid4

from sqlalchemy import text

from backend.scenario_runner import ROOT, run_healthcare_scenario

FIXED_SIMULATION_TIME = "2026-12-05T10:42:00+02:00"
SUPPORTED_CARE_NEEDS = {"emergency_department", "icu_bed", "emergency_surgery"}


def _scenario_payload(message: dict) -> dict:
    """Map the incident contract and the fixed local review fixtures to H1-H5 inputs."""
    if message.get("event_type") != "emergency.incident.verified":
        raise ValueError("Only emergency.incident.verified can start the H1-H5 workflow")
    data = message["payload"]
    patients = data.get("patient_count")
    critical = data.get("critical_count")
    needs = data.get("care_needs")
    if type(patients) is not int or not 1 <= patients <= 12:
        raise ValueError("patient_count must be between 1 and 12 for this review workflow")
    if type(critical) is not int or not 0 <= critical <= patients:
        raise ValueError("critical_count must be between zero and patient_count")
    if not isinstance(needs, list) or not needs or len(set(needs)) != len(needs):
        raise ValueError("care_needs must be a non-empty list without duplicates")
    if not set(needs) <= SUPPORTED_CARE_NEEDS:
        raise ValueError("This review workflow does not support one or more care_needs")

    # The v3 incident envelope does not contain capacity or route evidence.
    # Use only this project's declared local synthetic fixtures; never treat
    # missing partner evidence as live availability.
    examples = ROOT / "contracts" / "examples"
    candidate_input = json.loads((examples / "h3_candidate_input.json").read_text(encoding="utf-8"))
    facility_id = "FAC-DEMO-01"
    facility = next((item for item in candidate_input["snapshots"] if item["facility_id"] == facility_id), None)
    if facility is None:
        raise ValueError("Local synthetic hospital fixture is missing FAC-DEMO-01")
    icu = next((item for item in facility["resources"] if item["resource_type"] == "icu_bed"), None)
    if icu is None or type(icu.get("available")) is not int:
        raise ValueError("Local synthetic fixture has no valid ICU capacity evidence")
    route_output = json.loads((examples / "h4_route_output.json").read_text(encoding="utf-8"))
    route_available = any(route.get("facility_id") == facility_id for route in route_output.get("routes", []))

    scenario_id = message.get("scenario_id")
    if not isinstance(scenario_id, str) or not scenario_id.startswith("SCN-") or len(scenario_id) > 80:
        raise ValueError("Inbound demo scenario_id is invalid")
    if message.get("timestamp") != FIXED_SIMULATION_TIME:
        raise ValueError(f"This local inbound workflow requires the fixed simulation time {FIXED_SIMULATION_TIME}")
    return {
        "scenario_id": scenario_id,
        "simulation_time": message["timestamp"],
        "patient_count": patients,
        "critical_count": critical,
        "care_needs": needs,
        "icu_beds_available": icu["available"],
        "route_available": route_available,
        "human_approval": False,
    }


def _stored_result(connection, message_id: str) -> dict | None:
    row = connection.execute(text("""
        SELECT i.processed_run_id, r.outcome, r.reason, r.participating_agents
        FROM public.hub_inbox_messages AS i
        JOIN public.healthcare_scenario_runs AS r
          ON r.run_id = i.processed_run_id
        WHERE i.message_id = CAST(:message_id AS UUID)
    """), {"message_id": message_id}).mappings().first()
    if not row:
        return None
    agents = row["participating_agents"]
    if isinstance(agents, str):
        agents = json.loads(agents)
    return {
        "run_id": str(row["processed_run_id"]),
        "outcome": row["outcome"],
        "reason": row["reason"],
        "participating_agents": agents,
    }


def process_emergency_message(message_id: str) -> dict:
    """Run one stored incident through the existing graph and save it once.

    Processing is explicitly requested, and saving the scenario run plus
    marking the inbox row processed happen in the same PostgreSQL transaction.
    A failed workflow leaves the event at ``received`` so it can be retried.
    """
    try:
        parsed_id = UUID(message_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("message_id must be a UUID") from exc
    canonical_id = str(parsed_id)

    from backend.database import engine

    with engine.connect() as connection:
        row = connection.execute(text("""
            SELECT envelope, status, processed_run_id
            FROM public.hub_inbox_messages
            WHERE message_id = CAST(:message_id AS UUID)
        """), {"message_id": canonical_id}).mappings().first()
    if row is None:
        raise LookupError("Inbox message was not found")

    if row["status"] == "processed":
        with engine.connect() as connection:
            prior = _stored_result(connection, canonical_id)
        return {
            "message_id": canonical_id, "received": True, "processed": True,
            "duplicate": True, "simulated": True, "external_sending": False,
            **(prior or {"run_id": str(row["processed_run_id"]), "outcome": None,
                         "reason": "Message was previously processed."}),
        }

    event = row["envelope"]
    if isinstance(event, str):
        event = json.loads(event)
    payload = _scenario_payload(event)
    result = run_healthcare_scenario(payload, source_event=event)
    run_id = str(uuid4())

    with engine.begin() as connection:
        locked = connection.execute(text("""
            SELECT status, processed_run_id
            FROM public.hub_inbox_messages
            WHERE message_id = CAST(:message_id AS UUID)
            FOR UPDATE
        """), {"message_id": canonical_id}).mappings().first()
        if locked is None:
            raise LookupError("Inbox message was not found")
        if locked["status"] == "processed":
            prior = _stored_result(connection, canonical_id)
            return {
                "message_id": canonical_id, "received": True, "processed": True,
                "duplicate": True, "simulated": True, "external_sending": False,
                **(prior or {"run_id": str(locked["processed_run_id"]), "outcome": None,
                             "reason": "Message was processed by another request."}),
            }

        connection.execute(text("""
            INSERT INTO public.healthcare_scenario_runs (
                run_id, scenario_id, simulation_time, input,
                participating_agents, workflow_result, approval_action,
                outcome, reason, simulated, external_sending
            ) VALUES (
                CAST(:run_id AS UUID), :scenario_id, CAST(:simulation_time AS TIMESTAMPTZ),
                CAST(:input AS JSONB), CAST(:participating_agents AS JSONB),
                CAST(:workflow_result AS JSONB), NULL,
                :outcome, :reason, TRUE, FALSE
            )
        """), {
            "run_id": run_id,
            "scenario_id": payload["scenario_id"],
            "simulation_time": result["simulation_time"],
            "input": json.dumps(payload),
            "participating_agents": json.dumps(result["participating_agents"]),
            "workflow_result": json.dumps(result["workflow"]),
            "outcome": result["outcome"],
            "reason": result["reason"],
        })
        updated = connection.execute(text("""
            UPDATE public.hub_inbox_messages
            SET status = 'processed', processed_run_id = CAST(:run_id AS UUID),
                processed_at = NOW()
            WHERE message_id = CAST(:message_id AS UUID) AND status = 'received'
        """), {"run_id": run_id, "message_id": canonical_id})
        if updated.rowcount != 1:
            raise RuntimeError("Inbox message state changed while processing")

    return {
        "message_id": canonical_id, "received": True, "processed": True,
        "duplicate": False, "run_id": run_id,
        "outcome": result["outcome"], "reason": result["reason"],
        "participating_agents": result["participating_agents"],
        "simulated": True, "external_sending": False,
    }


def approve_emergency_preparation(message_id: str) -> dict:
    """Record an explicit human approval for a pending synthetic H5 run.

    This reruns only the local evidence workflow with the approval flag set and
    updates the existing audit row. It never sends a Hub message or dispatches.
    """
    try:
        canonical_id = str(UUID(message_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("message_id must be a UUID") from exc

    from backend.database import engine

    with engine.connect() as connection:
        row = connection.execute(text("""
            SELECT i.envelope, i.status, i.processed_run_id,
                   r.input, r.outcome, r.approval_action, r.reason
            FROM public.hub_inbox_messages AS i
            LEFT JOIN public.healthcare_scenario_runs AS r
              ON r.run_id = i.processed_run_id
            WHERE i.message_id = CAST(:message_id AS UUID)
        """), {"message_id": canonical_id}).mappings().first()
    if row is None:
        raise LookupError("Inbox message was not found")
    if row["status"] != "processed" or row["processed_run_id"] is None:
        raise LookupError("Process the inbox message before approving H5 preparation")

    run_id = str(row["processed_run_id"])
    if row["outcome"] == "success" and row["approval_action"]:
        return {
            "message_id": canonical_id, "run_id": run_id,
            "outcome": row["outcome"], "reason": row["reason"],
            "duplicate": True, "simulated": True, "external_sending": False,
        }
    if row["outcome"] != "awaiting_approval":
        raise LookupError("This inbox run is not waiting for H5 approval")

    event = row["envelope"]
    if isinstance(event, str):
        event = json.loads(event)
    payload = _scenario_payload(event)
    payload["human_approval"] = True

    original_input = row["input"]
    if isinstance(original_input, str):
        original_input = json.loads(original_input)
    comparable_input = dict(original_input or {})
    comparable_input.pop("human_approval", None)
    if comparable_input != {k: v for k, v in payload.items() if k != "human_approval"}:
        raise LookupError("Approval inputs do not match the pending H5 run")

    result = run_healthcare_scenario(payload, source_event=event)
    if result["outcome"] != "success" or not result.get("approval_action"):
        raise LookupError("H5 approval did not produce an approved preparation result")

    with engine.begin() as connection:
        current = connection.execute(text("""
            SELECT outcome, approval_action
            FROM public.healthcare_scenario_runs
            WHERE run_id = CAST(:run_id AS UUID)
            FOR UPDATE
        """), {"run_id": run_id}).mappings().first()
        if current is None:
            raise LookupError("Pending H5 scenario run was not found")
        if current["outcome"] == "success" and current["approval_action"]:
            return {
                "message_id": canonical_id, "run_id": run_id,
                "outcome": "success", "reason": result["reason"],
                "duplicate": True, "simulated": True, "external_sending": False,
            }
        if current["outcome"] != "awaiting_approval":
            raise LookupError("This inbox run is no longer waiting for H5 approval")

        connection.execute(text("""
            UPDATE public.healthcare_scenario_runs
            SET input = CAST(:input AS JSONB),
                participating_agents = CAST(:participating_agents AS JSONB),
                workflow_result = CAST(:workflow_result AS JSONB),
                approval_action = CAST(:approval_action AS JSONB),
                outcome = :outcome,
                reason = :reason,
                updated_at = NOW()
            WHERE run_id = CAST(:run_id AS UUID)
              AND outcome = 'awaiting_approval'
        """), {
            "input": json.dumps(result["input"]),
            "participating_agents": json.dumps(result["participating_agents"]),
            "workflow_result": json.dumps(result["workflow"]),
            "approval_action": json.dumps(result["approval_action"]),
            "outcome": result["outcome"], "reason": result["reason"],
            "run_id": run_id,
        })

    return {
        "message_id": canonical_id, "run_id": run_id,
        "outcome": result["outcome"], "reason": result["reason"],
        "approval_action": result["approval_action"],
        "duplicate": False, "simulated": True, "external_sending": False,
    }
