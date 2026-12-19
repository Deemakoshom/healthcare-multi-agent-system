"""Synthetic H1-H5 workflow integration; no real dispatch or external sends."""
import json
from copy import deepcopy
from pathlib import Path

import pytest

from backend.agents.h1_intake import assess
from backend.agents.h1_llm import LLMExtraction
from backend.agents.h2_adaptive import AdaptiveMonitor
from backend.agents.h3_recommendation import select_candidates, rank_hospitals
from backend.agents.h4_ambulance import h4_bindings, select_routes
from backend.agents.h4_transport import FleetOption, FleetSnapshot
from backend.agents.h5_handover import (
    prepare,
    request_dispatch,
    record_dispatch_completed,
    record_handover,
    IllegalTransitionError,
)
from backend.schemas.internal import (
    CandidateSet, HospitalSnapshot, Recommendation, RouteSet, TransportRequest,
    PreparationInput, DispatchResult, Handover,
)
from backend.workflows.graph import Binding, build_graph


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "contracts" / "examples"


def load(name):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def deterministic_h1(monkeypatch, tmp_path):
    from backend.agents import h1_llm
    from backend.agents import h4_ambulance

    monkeypatch.setattr(
        h1_llm,
        "extract_llm",
        lambda _text: LLMExtraction(
            patient_count=2,
            critical_count=1,
            care_needs=["emergency_department", "icu_bed", "emergency_surgery"],
            ambiguous=False,
        ),
    )
    monkeypatch.setenv("H1_MEMORY_PATH", str(tmp_path / "h1_memory.db"))

    original_load = h4_ambulance.load_mock_data

    def load_with_capacity_source(name):
        rows = original_load(name)
        if name == "ambulance_capacity.json":
            return [{**row, "capacity_source_ref": "TEST-CAPACITY"} for row in rows]
        return rows

    monkeypatch.setattr(h4_ambulance, "load_mock_data", load_with_capacity_source)


def make_scenario(*, h1_review=False, no_icu=False, no_route=False,
                  ambulance_capacity=2, approval_missing=False):
    incident = load("h1_input.json")
    if h1_review:
        incident["care_needs"] = []
        incident["report_text"] = None

    # H2 runs independently, then its current snapshot is supplied to H3/H5.
    candidate_template = load("h3_candidate_input.json")
    source_snapshots = deepcopy(candidate_template["snapshots"])
    if no_icu:
        for resource in source_snapshots[0]["resources"]:
            if resource["resource_type"] == "icu_bed":
                resource["available"] = 0
    h2_worker = AdaptiveMonitor([
        HospitalSnapshot.model_validate(item) for item in source_snapshots
    ])
    h2_reports = h2_worker.initial_reports()
    current_snapshots = [report["snapshot"] for report in h2_reports]

    route_fixture = load("h4_route_output.json")
    transport_template = TransportRequest.model_validate(load("h4_transport_input.json"))

    def candidate_input(state):
        data = deepcopy(candidate_template)
        data["requirements"] = state["medical_requirements"]
        data["snapshots"] = deepcopy(state["ranking_inputs"]["snapshots"])
        return data

    def route_runner(candidates):
        evidence = deepcopy(route_fixture)
        allowed = {candidate.facility_id for candidate in candidates.candidates}
        evidence["routes"] = [
            route for route in evidence["routes"]
            if route["facility_id"] in allowed
        ]
        if no_route:
            evidence["routes"] = []
            evidence["failures"] = [
                {"facility_id": fid, "reason_code": "NO_ROUTE"}
                for fid in sorted(allowed)
            ]
        return select_routes(
            candidates,
            RouteSet.model_validate(evidence),
            current_road_state_version=1,
        )

    def build_transport_request(state):
        recommendation = Recommendation.model_validate(state["recommendation"])
        allocation = recommendation.allocations[0]
        route = next(
            route for route in RouteSet.model_validate(state["route_options"]).routes
            if route.facility_id == allocation.facility_id
        )
        data = transport_template.model_dump(mode="json")
        data.update(
            context=state["context"],
            facility_id=allocation.facility_id,
            patient_count=allocation.assigned_patients,
            care_needs=state["medical_requirements"]["care_needs"],
            snapshot_version=next(
                candidate.snapshot_version
                for candidate in CandidateSet.model_validate(state["candidates"]).candidates
                if candidate.facility_id == allocation.facility_id
            ),
            resource_demand=allocation.resource_demand,
            route=route.model_dump(mode="json"),
        )
        return data

    def fleet_for(request):
        option = FleetOption(
            resource_id="AMB-LOCAL-01",
            available=True,
            capacity_patients=ambulance_capacity,
            pickup_eta_s=120,
            source_ref="LOCAL-TEST-FLEET-01",
            observed_at=request.context.test_clock,
            valid_until=request.route.valid_until,
        )
        return FleetSnapshot(
            context=request.context,
            plan_id=request.plan_id,
            plan_version=request.plan_version,
            road_state_version=request.route.road_state_version,
            options=[option],
        )

    h4 = h4_bindings(
        build_transport_request,
        current_road_state_version=1,
        read_fleet=fleet_for,
    )

    def preparation_input(state):
        data = load("h5_input.json")
        data["plan"] = state["transport_result"]["plan"]
        plan = data["plan"]
        data["current_snapshot"] = deepcopy(next(
            snapshot for snapshot in state["ranking_inputs"]["snapshots"]
            if snapshot["facility_id"] == plan["facility_id"]
        ))
        data["current_road_state_version"] = plan["route"]["road_state_version"]
        data["now"] = state["context"]["test_clock"]
        if approval_missing:
            data["approval"] = None
        return data

    bindings = {
        "assess": Binding(lambda state: state["incident"], assess),
        "select_candidates": Binding(candidate_input, select_candidates),
        "fetch_routes": Binding(lambda state: state["candidates"], route_runner),
        "rank_hospitals": Binding(lambda state: {
            "inputs": candidate_input(state),
            "candidates": state["candidates"],
            "routes": state["route_options"],
            "current_road_state_version": 1,
        }, rank_hospitals),
        "reserve_transport": h4["reserve_transport"],
        "prepare": Binding(preparation_input, prepare),
    }

    return build_graph(bindings).invoke({
        "context": incident["context"],
        "incident": incident,
        "ranking_inputs": {"snapshots": current_snapshots},
    })


def test_complete_synthetic_flow_reaches_h5_approval():
    result = make_scenario()

    assert result["medical_requirements"]["assessment_state"] == "structured"
    assert result["candidates"]["candidates"][0]["facility_id"] == "FAC-DEMO-01"
    assert result["recommendation"]["decision_state"] == "proposed"
    assert result["transport_result"]["state"] == "planned"
    assert result["preparation_result"]["state"] == "approved"
    assert result["workflow_status"] == "review_complete"
    assert result["blocked_at"] is None
    assert result["preparation_result"].get("dispatch") is None
    assert result["preparation_result"].get("handover") is None


def test_h1_review_stops_before_h3():
    result = make_scenario(h1_review=True)
    assert result["workflow_status"] == "hold"
    assert result["blocked_at"] == "assess"
    assert "candidates" not in result


def test_h2_snapshot_with_insufficient_icu_stops_at_h3():
    result = make_scenario(no_icu=True)
    assert result["workflow_status"] == "hold"
    assert result["blocked_at"] == "select_candidates"
    assert result["candidates"]["candidates"] == []
    assert "transport_result" not in result


def test_missing_route_stops_before_hospital_ranking():
    result = make_scenario(no_route=True)
    assert result["workflow_status"] == "hold"
    assert result["blocked_at"] == "fetch_routes"
    assert "recommendation" not in result


def test_insufficient_ambulance_capacity_stops_before_h5():
    result = make_scenario(ambulance_capacity=1)
    assert result["workflow_status"] == "hold"
    assert result["blocked_at"] == "reserve_transport"
    assert result["transport_result"]["state"] == "hold"
    assert "preparation_result" not in result


def test_missing_human_approval_holds_at_h5():
    result = make_scenario(approval_missing=True)
    assert result["workflow_status"] == "hold"
    assert result["blocked_at"] == "prepare"
    assert result["preparation_result"]["state"] == "awaiting_approval"


def _h5_input_for_integrated_plan(state, *, approval=True):
    """Bind the integrated H4 plan to the shared synthetic H5 evidence."""
    data = load("h5_input.json")
    plan = state["transport_result"]["plan"]
    data["plan"] = plan
    data["current_snapshot"] = deepcopy(next(
        snapshot for snapshot in state["ranking_inputs"]["snapshots"]
        if snapshot["facility_id"] == plan["facility_id"]
    ))
    data["current_road_state_version"] = plan["route"]["road_state_version"]
    # Dispatch is requested against refreshed evidence, not the original test clock.
    data["now"] = "2026-12-05T10:43:00+02:00"
    if not approval:
        data["approval"] = None
    return PreparationInput.model_validate(data)


def test_integrated_h1_to_h5_lifecycle_records_dispatch_and_handover():
    state = make_scenario()
    inp = _h5_input_for_integrated_plan(state)
    requested = request_dispatch(inp)

    assert requested.state == "dispatch_requested"

    plan = inp.plan
    dispatch_time = inp.now
    dispatched = record_dispatch_completed(
        requested,
        plan,
        DispatchResult(
            dispatch_id="DISP-INTEGRATION-01",
            resource_id=plan.reservation.resource_id,
            dispatched_at=dispatch_time,
            source_ref="SYNTHETIC-C4-COMPLETION-01",
        ),
        dispatch_time,
    )
    assert dispatched.state == "dispatched"

    arrival_time = dispatch_time.replace(minute=48)
    handed_over = record_handover(
        dispatched,
        Handover(
            plan_id=plan.plan_id,
            plan_version=plan.plan_version,
            incident_id=plan.context.incident_id,
            facility_id=plan.facility_id,
            dispatch_id=dispatched.dispatch.dispatch_id,
            completed_at=arrival_time,
            source_ref="SYNTHETIC-HOSPITAL-ARRIVAL-01",
        ),
        arrival_time,
    )
    assert handed_over.state == "handed_over"
    assert handed_over.handover.source_ref == "SYNTHETIC-HOSPITAL-ARRIVAL-01"


def test_integrated_h5_without_approval_cannot_request_or_record_dispatch():
    state = make_scenario(approval_missing=True)
    inp = _h5_input_for_integrated_plan(state, approval=False)
    result = request_dispatch(inp)

    assert result.state == "awaiting_approval"
    with pytest.raises(IllegalTransitionError):
        record_dispatch_completed(
            result,
            inp.plan,
            DispatchResult(
                dispatch_id="DISP-MUST-NOT-EXIST",
                resource_id=inp.plan.reservation.resource_id,
                dispatched_at=inp.now,
                source_ref="SYNTHETIC-INVALID-C4-COMPLETION",
            ),
            inp.now,
        )
