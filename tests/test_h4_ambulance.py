from pathlib import Path
from datetime import timedelta

from backend.schemas.internal import CandidateSet, TransportRequest

from backend.agents.h4_ambulance import (
    fetch_routes,
    reserve_transport,
    validate_road_state,
    get_road_events,
    requires_reassessment,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "contracts" / "examples"


def load_candidates():
    return CandidateSet.model_validate_json(
        (EXAMPLES / "h3_candidates.json").read_text()
    )


def load_transport():
    return TransportRequest.model_validate_json(
        (EXAMPLES / "h4_transport_input.json").read_text()
    )


def test_fetch_routes():
    result = fetch_routes(load_candidates())

    assert len(result.routes) == 1
    assert result.routes[0].eta_s == 300
    assert result.failures == []


def test_reserve_transport():
    result = reserve_transport(load_transport())

    assert result.state == "planned"
    assert result.plan is not None
    assert result.plan.reservation.capacity_patients == 2
    assert result.reason_code is None


def test_insufficient_capacity():
    data = load_transport()
    data.patient_count = 3

    result = reserve_transport(data)

    assert result.state == "hold"
    assert result.reason_code == "INSUFFICIENT_CAPACITY"


def test_no_route():
    data = load_candidates()
    data.context.incident_id = "INC-UNKNOWN"

    result = fetch_routes(data)

    assert result.routes == []
    assert result.failures[0].reason_code == "NO_ROUTE"


def test_stale_route():
    data = load_candidates()
    data.context.test_clock += timedelta(minutes=15)

    result = fetch_routes(data)

    assert result.routes == []
    assert result.failures[0].reason_code == "STALE_DATA"


def test_road_state():
    route = load_transport().route

    assert validate_road_state(route, 1) is True
    assert validate_road_state(route, 2) is False
    assert validate_road_state(route, 3) is False


def test_road_events():
    data = load_transport()

    context = data.context.model_copy(update={
        "incident_id": "INC-20261205-0201",
        "correlation_id": "5e17df4a-f9fb-4273-ad74-fc20c7c244cf",
        "scenario_id": "SCN-road-medical"
    })

    events = get_road_events(context)

    assert len(events) == 2
    assert events[0]["payload"]["road_state_version"] == 2
    assert events[1]["payload"]["road_state_version"] == 3


def test_reassessment():
    plan = reserve_transport(load_transport()).plan

    context = type(plan.context).model_validate({
        **plan.context.model_dump(),
        "incident_id": "INC-20261205-0201",
        "correlation_id": "5e17df4a-f9fb-4273-ad74-fc20c7c244cf",
        "scenario_id": "SCN-road-medical"
    })

    test_plan = type(plan).model_validate({
        **plan.model_dump(),
        "context": context
    })
    events = get_road_events(context)

    assert requires_reassessment(plan, events[0]) is False
    assert requires_reassessment(test_plan, events[0]) is True
    assert requires_reassessment(test_plan, events[1]) is True


def test_service_unavailable():
    data = load_transport()
    data.plan_id = "PLAN-UNKNOWN"

    result = reserve_transport(data)

    assert result.state == "hold"
    assert result.reason_code == "SERVICE_UNAVAILABLE"    