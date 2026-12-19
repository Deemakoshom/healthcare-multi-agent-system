"""Standalone local API for the synthetic Task 1 scenario review UI."""
from datetime import datetime

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator

from backend.scenario_runner import run_healthcare_scenario

app = FastAPI(title="MedCity Healthcare Scenario Review", version="1.0.0")
FIXED_SCENARIO_ID = "SCN-medical-01"
FIXED_SIMULATION_TIME = "2026-12-05T10:42:00+02:00"


class HealthcareScenarioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario_id: str = Field(min_length=1, max_length=80)
    simulation_time: str = FIXED_SIMULATION_TIME
    patient_count: StrictInt = Field(gt=0, le=12)
    critical_count: StrictInt = Field(ge=0, le=12)
    care_needs: list[str] = Field(min_length=1)
    icu_beds_available: StrictInt = Field(ge=0, le=6)
    route_available: StrictBool
    human_approval: StrictBool = False

    @model_validator(mode="after")
    def validate_scenario(self):
        if self.scenario_id != FIXED_SCENARIO_ID:
            raise ValueError(f"scenario_id must be {FIXED_SCENARIO_ID} for this fixed review scenario")
        if self.simulation_time != FIXED_SIMULATION_TIME:
            raise ValueError(f"simulation_time must be {FIXED_SIMULATION_TIME} for this fixed review scenario")
        try:
            parsed = datetime.fromisoformat(self.simulation_time)
        except ValueError as exc:
            raise ValueError("simulation_time must be an ISO-8601 timestamp") from exc
        if parsed.utcoffset() is None:
            raise ValueError("simulation_time must include a timezone")
        if self.critical_count > self.patient_count:
            raise ValueError("critical_count cannot exceed patient_count")
        supported = {"emergency_department", "icu_bed", "emergency_surgery"}
        if not set(self.care_needs) <= supported:
            raise ValueError("care_needs contains an unsupported need")
        if len(set(self.care_needs)) != len(self.care_needs):
            raise ValueError("care_needs must not contain duplicates")
        return self


@app.get("/health")
def health():
    return {"status": "ready", "simulated": True, "external_sending": False}


@app.post("/scenarios/healthcare/run")
def run_scenario(request: HealthcareScenarioRequest):
    try:
        return run_healthcare_scenario(request.model_dump(mode="json"))
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
