"""Deterministic, no-side-effect H1-H5 scenario runner for the review UI."""
from copy import deepcopy
import json
from pathlib import Path

from backend.agents.h1_intake import assess
from backend.agents.h2_adaptive import AdaptiveMonitor
from backend.agents.h3_recommendation import select_candidates, rank_hospitals
from backend.agents.h4_ambulance import h4_bindings, select_routes
from backend.agents.h4_transport import FleetOption, FleetSnapshot
from backend.agents.h5_handover import prepare
from backend.schemas.internal import (
    CandidateInput, CandidateSet, Context, HospitalSnapshot, Incident,
    PreparationInput, Recommendation, RankingInput, RouteSet,
    TransportRequest,
)
from backend.workflows.graph import Binding, build_graph

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "contracts" / "examples"


def _json(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def run_healthcare_scenario(payload: dict) -> dict:
    """Run a fixed-clock synthetic emergency scenario through the actual graph.

    The payload is validated by the API model before entry. H1 persistence is
    bypassed for this review path; no database, Hub, dispatch, or external I/O.
    """
    context_data = {
        "incident_id": "INC-20261205-0001",
        "correlation_id": "b9f9dfbc-d9b0-4539-8549-991651f6800b",
        "scenario_id": payload["scenario_id"],
        "test_clock": payload["simulation_time"],
        "simulated": True,
    }
    context = Context.model_validate(context_data)
    incident = Incident.model_validate({
        "context": context.model_dump(mode="json"),
        "location": {"lat": 31.529, "lon": 35.098},
        "category": "medical_emergency",
        "observed_at": payload["simulation_time"],
        "source_kind": "synthetic_professional_assessment",
        "reliability": 1.0,
        "patient_count": payload["patient_count"],
        "critical_count": payload["critical_count"],
        "care_needs": payload["care_needs"],
        "source_ref": "LOCAL-REVIEW-INCIDENT-01",
        "report_text": None,
    })

    candidate_fixture = _json("h3_candidate_input.json")
    snapshots = deepcopy(candidate_fixture["snapshots"])
    facility_id = "FAC-DEMO-01"
    for snapshot in snapshots:
        snapshot["test_clock"] = payload["simulation_time"]
        for item in snapshot["resources"] + snapshot["services"]:
            item["observed_at"] = payload["simulation_time"]
        snapshot["power"]["observed_at"] = payload["simulation_time"]
    selected_snapshot = next(s for s in snapshots if s["facility_id"] == facility_id)
    icu = next(r for r in selected_snapshot["resources"] if r["resource_type"] == "icu_bed")
    icu["available"] = payload["icu_beds_available"]
    h2 = AdaptiveMonitor([HospitalSnapshot.model_validate(s) for s in snapshots])
    h2_rows = h2.initial_reports()
    current_snapshots = [r["snapshot"] for r in h2_rows]

    def build_candidates(state):
        data = deepcopy(candidate_fixture)
        data["requirements"] = state["medical_requirements"]
        data["snapshots"] = deepcopy(state["ranking_inputs"]["snapshots"])
        data["now"] = payload["simulation_time"]
        return data

    route_fixture = _json("h4_route_output.json")
    def route_runner(candidate_set):
        evidence = deepcopy(route_fixture)
        ids = {c.facility_id for c in candidate_set.candidates}
        evidence["routes"] = [r for r in evidence["routes"] if r["facility_id"] in ids]
        if payload["route_available"] is False:
            evidence["routes"] = []
            evidence["failures"] = [
                {"facility_id": fid, "reason_code": "NO_ROUTE"} for fid in sorted(ids)
            ]
        evidence["context"] = candidate_set.context.model_dump(mode="json")
        return select_routes(candidate_set, RouteSet.model_validate(evidence), 1)

    transport_template = TransportRequest.model_validate(_json("h4_transport_input.json"))
    def build_transport(state):
        rec = Recommendation.model_validate(state["recommendation"])
        allocation = rec.allocations[0]
        routes = RouteSet.model_validate(state["route_options"])
        route = next(r for r in routes.routes if r.facility_id == allocation.facility_id)
        candidate_set = CandidateSet.model_validate(state["candidates"])
        candidate = next(c for c in candidate_set.candidates if c.facility_id == allocation.facility_id)
        data = transport_template.model_dump(mode="json")
        data.update({
            "context": state["context"], "facility_id": allocation.facility_id,
            "patient_count": allocation.assigned_patients,
            "care_needs": state["medical_requirements"]["care_needs"],
            "snapshot_version": candidate.snapshot_version,
            "resource_demand": allocation.resource_demand,
            "route": route.model_dump(mode="json"),
        })
        return data

    def fleet_for(request):
        option = FleetOption(
            resource_id="AMB-LOCAL-01", available=True, capacity_patients=2,
            pickup_eta_s=120, source_ref="LOCAL-REVIEW-FLEET-01",
            observed_at=request.context.test_clock, valid_until=request.route.valid_until,
        )
        return FleetSnapshot(
            context=request.context, plan_id=request.plan_id,
            plan_version=request.plan_version,
            road_state_version=request.route.road_state_version, options=[option],
        )

    h4 = h4_bindings(build_transport, current_road_state_version=1, read_fleet=fleet_for)

    def build_preparation(state):
        data = _json("h5_input.json")
        data["plan"] = state["transport_result"]["plan"]
        plan = data["plan"]
        data["current_snapshot"] = deepcopy(next(
            s for s in state["ranking_inputs"]["snapshots"]
            if s["facility_id"] == plan["facility_id"]
        ))
        data["current_road_state_version"] = plan["route"]["road_state_version"]
        data["now"] = payload["simulation_time"]
        if payload.get("human_approval") is not True:
            data["approval"] = None
        else:
            approval = data["approval"]
            approval.update({
                "approval_ref": "APR-REVIEWER-CLICK-01",
                "approved": True,
                "approved_at": payload["simulation_time"],
            })
        return data

    bindings = {
        "assess": Binding(lambda state: state["incident"], lambda data: assess(data, persist=False)),
        "select_candidates": Binding(build_candidates, select_candidates),
        "fetch_routes": Binding(lambda state: state["candidates"], route_runner),
        "rank_hospitals": Binding(lambda state: {
            "inputs": build_candidates(state), "candidates": state["candidates"],
            "routes": state["route_options"], "current_road_state_version": 1,
        }, rank_hospitals),
        "reserve_transport": h4["reserve_transport"],
        "prepare": Binding(build_preparation, prepare),
    }
    final = build_graph(bindings).invoke({
        "context": context.model_dump(mode="json"),
        "incident": incident.model_dump(mode="json"),
        "ranking_inputs": {"snapshots": current_snapshots},
    })
    participating = [
        {"agent": "H1", "action": "Validated structured incident and medical needs",
         "state": final["medical_requirements"]["assessment_state"]},
        {"agent": "H2", "action": "Supplied current synthetic hospital snapshot",
         "facility": facility_id, "icu_beds_available": payload["icu_beds_available"],
         "readiness": next(r["risk"]["confirmed_readiness"] for r in h2_rows if r["facility_id"] == facility_id),
         "risk_score": next(r["risk"]["score"] for r in h2_rows if r["facility_id"] == facility_id)},
    ]
    for stage, owner, key, action in [
        ("select_candidates", "H3", "candidates", "Checked care needs, capacity and readiness"),
        ("fetch_routes", "H4", "route_options", "Checked simulated route availability"),
        ("rank_hospitals", "H3", "recommendation", "Ranked eligible hospitals"),
        ("reserve_transport", "H4", "transport_result", "Checked simulated ambulance capacity"),
        ("prepare", "H5", "preparation_result", "Checked preparation evidence and approval"),
    ]:
        if key in final:
            item = {"agent": owner, "stage": stage, "action": action}
            if key == "candidates":
                item["result"] = "eligible" if final[key]["candidates"] else "no_eligible_facility"
                item["exclusions"] = final[key]["exclusions"]
            elif key == "route_options":
                item["result"] = "route_available" if final[key]["routes"] else "no_route"
                item["failures"] = final[key]["failures"]
            else:
                item["result"] = final[key].get("state", final[key].get("decision_state"))
            participating.append(item)
    if final["workflow_status"] == "review_complete":
        outcome, reason = "success", "Synthetic plan reached H5 preparation approval; no dispatch was sent."
    elif final.get("blocked_at") == "prepare" and final.get("preparation_result", {}).get("state") == "awaiting_approval":
        outcome, reason = "awaiting_approval", "H5 is ready; a reviewer must explicitly approve preparation in the interface."
    else:
        outcome = "unavailable"
        block = final.get("blocked_at")
        if block == "select_candidates": reason = "No eligible hospital: required ICU capacity is unavailable."
        elif block == "fetch_routes": reason = "No route is available for the eligible hospital."
        else: reason = f"Workflow stopped at {block or 'unknown stage'}."
    return {
        "simulated": True, "external_sending": False, "persisted": False,
        "simulation_time": payload["simulation_time"],
        "approval_action": ({
            "actor": "UI reviewer (manual action)",
            "approved": True,
            "approval_ref": "APR-REVIEWER-CLICK-01",
            "recorded_at": payload["simulation_time"],
            "simulated": True,
        } if payload.get("human_approval") is True else None),
        "input": payload, "participating_agents": participating,
        "workflow": final, "outcome": outcome, "reason": reason,
    }
