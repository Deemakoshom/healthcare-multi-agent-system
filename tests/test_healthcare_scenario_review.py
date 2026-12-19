import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.scenario_api import app
from backend.scenario_runner import run_healthcare_scenario

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "frontend" / "public" / "scenarios"


def load_case(name):
    return json.loads((PUBLIC / name).read_text(encoding="utf-8"))


def test_success_case_waits_for_explicit_reviewer_approval():
    result = run_healthcare_scenario(load_case("scenario_success.json"))
    assert result["outcome"] == "awaiting_approval"
    assert result["workflow"]["workflow_status"] == "hold"
    assert result["workflow"]["blocked_at"] == "prepare"
    assert {row["agent"] for row in result["participating_agents"]} == {"H1", "H2", "H3", "H4", "H5"}
    assert result["persisted"] is False
    assert result["external_sending"] is False
    assert result["workflow"]["preparation_result"]["state"] == "awaiting_approval"
    assert result["approval_action"] is None


def test_explicit_reviewer_action_approves_h5_preparation():
    payload = {**load_case("scenario_success.json"), "human_approval": True}
    result = run_healthcare_scenario(payload)
    assert result["outcome"] == "success"
    assert result["workflow"]["workflow_status"] == "review_complete"
    assert result["workflow"]["preparation_result"]["state"] == "approved"
    assert result["approval_action"]["approved"] is True
    assert result["approval_action"]["actor"] == "UI reviewer (manual action)"
    assert result["external_sending"] is False


def test_unavailable_case_stops_at_h3_with_specific_reason():
    result = run_healthcare_scenario(load_case("scenario_unavailable.json"))
    assert result["outcome"] == "unavailable"
    assert result["workflow"]["blocked_at"] == "select_candidates"
    assert "ICU capacity" in result["reason"]
    assert "transport_result" not in result["workflow"]


def test_both_cases_run_in_either_order_after_reset_without_shared_state():
    success = load_case("scenario_success.json")
    unavailable = load_case("scenario_unavailable.json")
    first = run_healthcare_scenario(unavailable)
    second = run_healthcare_scenario(success)
    third = run_healthcare_scenario(success)
    fourth = run_healthcare_scenario(unavailable)
    assert [first["outcome"], second["outcome"], third["outcome"], fourth["outcome"]] == [
        "unavailable", "awaiting_approval", "awaiting_approval", "unavailable"
    ]


def test_manual_payload_and_json_payload_use_same_api_workflow():
    from backend.scenario_api import HealthcareScenarioRequest, run_scenario
    payload = load_case("scenario_success.json")
    manual_payload = {**payload}
    via_file = run_scenario(HealthcareScenarioRequest.model_validate(payload))
    via_manual = run_scenario(HealthcareScenarioRequest.model_validate(manual_payload))
    assert via_file["outcome"] == via_manual["outcome"] == "awaiting_approval"
    assert via_file["reason"] == via_manual["reason"]
    assert via_file["workflow"] == via_manual["workflow"]


def test_api_rejects_invalid_payload():
    client = TestClient(app)
    payload = load_case("scenario_success.json")
    payload["critical_count"] = 3
    response = client.post("/scenarios/healthcare/run", json=payload)
    assert response.status_code == 422


def test_http_endpoint_runs_success_case():
    client = TestClient(app)
    response = client.post("/scenarios/healthcare/run", json=load_case("scenario_success.json"))
    assert response.status_code == 200
    assert response.json()["outcome"] == "awaiting_approval"


def test_http_endpoint_records_manual_approval_action():
    client = TestClient(app)
    payload = {**load_case("scenario_success.json"), "human_approval": True}
    response = client.post("/scenarios/healthcare/run", json=payload)
    assert response.status_code == 200
    assert response.json()["workflow"]["preparation_result"]["state"] == "approved"
    assert response.json()["approval_action"]["approved"] is True
