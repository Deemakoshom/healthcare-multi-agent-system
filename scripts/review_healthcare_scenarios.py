"""Print reproducible expected-vs-actual evidence for the two review cases."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.scenario_api import HealthcareScenarioRequest, run_scenario

CASES = ROOT / "frontend" / "public" / "scenarios"


def run(name, approve=False):
    payload = json.loads((CASES / name).read_text(encoding="utf-8"))
    payload["human_approval"] = approve
    return run_scenario(HealthcareScenarioRequest.model_validate(payload))


def main():
    waiting = run("scenario_success.json")
    success = run("scenario_success.json", approve=True)
    unavailable = run("scenario_unavailable.json")
    manual = run_scenario(HealthcareScenarioRequest.model_validate(success["input"]))
    order = [run("scenario_unavailable.json")["outcome"], run("scenario_success.json")["outcome"],
             run("scenario_success.json", approve=True)["outcome"], run("scenario_unavailable.json")["outcome"]]
    print("scenario_success.json: expected H5 awaiting approval until reviewer action")
    print(f"  actual: {waiting['outcome']}; H5={waiting['workflow']['preparation_result']['state']}; blocked_at={waiting['workflow']['blocked_at']}")
    print("scenario_success.json + reviewer click: expected approved preparation")
    print(f"  actual: {success['outcome']}; workflow_status={success['workflow']['workflow_status']}; blocked_at={success['workflow']['blocked_at']}")
    print("  participating: " + ", ".join(row["agent"] for row in success["participating_agents"]))
    print(f"  reason: {success['reason']}")
    print(f"  approval action: {success['approval_action']}")
    print("scenario_unavailable.json: expected unavailable / H3 stops for ICU shortage")
    print(f"  actual: {unavailable['outcome']}; workflow_status={unavailable['workflow']['workflow_status']}; blocked_at={unavailable['workflow']['blocked_at']}")
    print("  participating: " + ", ".join(row["agent"] for row in unavailable["participating_agents"]))
    print(f"  reason: {unavailable['reason']}")
    assert success["workflow"] == manual["workflow"]
    print("manual payload == JSON payload: same input, workflow and outcome after same approval action")
    assert order == ["unavailable", "awaiting_approval", "success", "unavailable"]
    print("state isolation: " + " → ".join(order))


if __name__ == "__main__":
    main()
