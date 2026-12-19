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
MOCK_INTEGRATIONS = ROOT / "mock_integrations"


def _json(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class _InboundReservationFixture:
    """Bind the local ambulance reservation fixture to this inbound run context."""
    def __init__(self, context):
        self.context = context
        self.request = None
        self._trace = json.loads((MOCK_INTEGRATIONS / "phase1_expected_trace.json").read_text(encoding="utf-8"))
        capacity_rows = json.loads((MOCK_INTEGRATIONS / "ambulance_capacity.json").read_text(encoding="utf-8"))
        binding_rows = json.loads((MOCK_INTEGRATIONS / "h4_reservation_bindings.json").read_text(encoding="utf-8"))
        self._capacity = capacity_rows[0] if isinstance(capacity_rows, list) and capacity_rows else capacity_rows
        self._binding = binding_rows[0] if isinstance(binding_rows, list) and binding_rows else binding_rows

    def _contextualize(self, rows):
        result = deepcopy(rows)
        for row in result:
            row["incident_id"] = self.context.incident_id
            row["correlation_id"] = str(self.context.correlation_id)
            row["scenario_id"] = self.context.scenario_id
            row["timestamp"] = self.context.test_clock.isoformat()
        return result

    def reservation_messages(self):
        rows = [m for m in self._trace if m.get("payload", {}).get("task_type") == "emergency.resource.reserve"]
        return self._contextualize(rows)

    def capacities(self):
        if self.request is None:
            return []
        result = deepcopy(self._capacity)
        result.update({
            "incident_id": self.context.incident_id,
            "correlation_id": str(self.context.correlation_id),
            "scenario_id": self.context.scenario_id,
            "observed_at": self.context.test_clock.isoformat(),
            "confirmation_message_id": "14fe1200-93f2-4a4d-a14b-230e9f918e64",
        })
        return [result]

    def reservation_bindings(self):
        if self.request is None:
            return []
        result = deepcopy(self._binding)
        result["request"] = self.request.model_dump(mode="json")
        return [result]

    def route_messages(self):
        return []

    def road_events(self):
        return []


def run_healthcare_scenario(payload: dict, source_event: dict | None = None) -> dict:
    """Run a fixed-clock synthetic emergency scenario through the actual graph.

    The payload is validated by the API model before entry. This pure graph
    runner performs no database, Hub, dispatch, or external I/O; scenario_api
    persists the returned evidence after successful completion.
    """
    source_event = source_event or {}
    event_payload = source_event.get("payload", {})
    context_data = {
        "incident_id": source_event.get("incident_id", "INC-20261205-0001"),
        "correlation_id": source_event.get("correlation_id", "b9f9dfbc-d9b0-4539-8549-991651f6800b"),
        "scenario_id": payload["scenario_id"],
        "test_clock": payload["simulation_time"],
        "simulated": True,
    }
    context = Context.model_validate(context_data)
    incident = Incident.model_validate({
        "context": context.model_dump(mode="json"),
        "location": source_event.get("location", {"lat": 31.529, "lon": 35.098}),
        "category": event_payload.get("category", "medical_emergency"),
        "observed_at": event_payload.get("observed_at", payload["simulation_time"]),
        "source_kind": event_payload.get("source_kind", "synthetic_professional_assessment"),
        "reliability": event_payload.get("reliability", 1.0),
        "patient_count": payload["patient_count"],
        "critical_count": payload["critical_count"],
        "care_needs": payload["care_needs"],
        "source_ref": source_event.get("message_id", "LOCAL-REVIEW-INCIDENT-01"),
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
        requirements = state["medical_requirements"]
        data["requirements"] = requirements
        data["snapshots"] = deepcopy(state["ranking_inputs"]["snapshots"])
        data["now"] = payload["simulation_time"]
        # The static candidate fixture describes the original three-need demo.
        # Rebuild its single patient group from the actual incident so inbound
        # events with a different care_needs set pass the contract consistently.
        needs = set(requirements["care_needs"])
        patients = requirements["patient_count"]
        critical = requirements["critical_count"]
        demand = {"general_bed": patients}
        if "icu_bed" in needs:
            demand["icu_bed"] = max(1, critical)
        if "emergency_surgery" in needs:
            demand["operating_room"] = 1
        message_ref = source_event.get("message_id", "LOCAL-REVIEW-INCIDENT-01")
        data["groups"] = [{
            "group_id": f"GROUP-{message_ref}",
            "patient_count": patients,
            "care_needs": list(requirements["care_needs"]),
            "resource_demand": demand,
            "source_ref": message_ref,
        }]
        return data

    reservation_provider = _InboundReservationFixture(context)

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
        request = TransportRequest.model_validate(data)
        reservation_provider.request = request
        return request.model_dump(mode="json")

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

    h4 = h4_bindings(build_transport, current_road_state_version=1, read_fleet=fleet_for,
                     provider=reservation_provider)

    def build_preparation(state):
        data = _json("h5_input.json")
        data["plan"] = state["transport_result"]["plan"]
        plan = data["plan"]
        # The H5 example contains a reception and approval for the original
        # local demo incident. Rebind that synthetic evidence to this run and
        # to the actual care needs selected by H1-H4; otherwise H5 correctly
        # rejects it as belonging to a different incident or confirming the
        # wrong services.
        event_ref = source_event.get("message_id", "LOCAL-REVIEW-INCIDENT-01")
        response_id = f"RESP-{event_ref}"
        reception = data["reception"]
        reception.update({
            "source_ref": f"LOCAL-RECEPTION-{event_ref}",
            "observed_at": payload["simulation_time"],
            "valid_until": plan["valid_until"],
            "incident_id": plan["context"]["incident_id"],
            "facility_id": plan["facility_id"],
            "plan_id": plan["plan_id"],
            "plan_version": plan["plan_version"],
            "response_id": response_id,
            "status": "confirmed",
            "confirmed_needs": list(plan["care_needs"]),
            "confirmed_patient_count": plan["patient_count"],
        })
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
                "plan_id": plan["plan_id"],
                "plan_version": plan["plan_version"],
                "incident_id": plan["context"]["incident_id"],
                "facility_id": plan["facility_id"],
                "response_id": response_id,
                "approval_ref": f"APR-REVIEWER-CLICK-{event_ref}",
                "approved": True,
                "approved_at": payload["simulation_time"],
                "valid_until": plan["valid_until"],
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
