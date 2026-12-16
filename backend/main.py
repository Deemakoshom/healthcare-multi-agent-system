
import json
from pathlib import Path
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from backend.database import engine


app = FastAPI(
    title="Smart City Healthcare API",
    description="Healthcare Multi-Agent System",
    version="0.1.0"
)

ROOT = Path(__file__).resolve().parents[1]


# ==========================================
# Helper Functions
# ==========================================

def read_rows(sql):
    try:
        with engine.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(text(sql)).mappings()
            ]

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Could not retrieve database records"
        )


def read_fixture(relative_path):
    try:
        return json.loads(
            (ROOT / relative_path).read_text(
                encoding="utf-8"
            )
        )

    except (OSError, ValueError):
        raise HTTPException(
            status_code=503,
            detail="Mock data unavailable"
        )


def collection(key, rows, source):
    return {
        "count": len(rows),
        key: rows,
        "source": source,
        "simulated": True
    }


# ==========================================
# System APIs
# ==========================================

@app.get("/")
def home():
    return {
        "system": "Smart City Healthcare",
        "version": "0.1.0",
        "status": "running"
    }


@app.get("/health")
def health():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))

        return {
            "status": "ok",
            "version": "3.0",
            "time": datetime.now(timezone.utc).isoformat(),
            "api": "running",
            "database": "connected"
        }

    except SQLAlchemyError:
        return JSONResponse(status_code=503, content={
            "error": {
                "code": "SERVICE_UNAVAILABLE",
                "message": "Database connection failed",
                "details": {}
            }
        })


# ==========================================
# Hospital APIs
# ==========================================

@app.get("/hospitals")
def get_hospitals():
    try:
        with engine.connect() as conn:
            result = conn.execute(
                text("SELECT * FROM public.hospitals")
            )

            hospitals = [
                dict(row) for row in result.mappings()
            ]

        return {
            "count": len(hospitals),
            "hospitals": hospitals
        }

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Could not retrieve hospitals"
        )


@app.get("/resources")
def get_resources():
    rows = read_rows("""
        SELECT *
        FROM public.hospital_resources
        ORDER BY facility_id, resource_type
    """)

    return collection(
        "resources", rows, "database"
    )


@app.get("/hospital-status")
def get_hospital_status():
    rows = read_rows("""
        SELECT *
        FROM public.hospital_status
        ORDER BY facility_id
    """)

    return collection(
        "status", rows, "database"
    )


@app.get("/hospital-history")
def get_hospital_history():
    rows = read_rows("""
        SELECT * FROM (
            SELECT
                observed_at AS time,
                SUM(occupied_end) AS occupied,
                SUM(total_beds) AS total
            FROM public.hospital_history
            GROUP BY observed_at
            ORDER BY observed_at DESC
            LIMIT 24
        ) AS recent
        ORDER BY time
    """)

    return collection(
        "history", rows, "database"
    )


@app.get("/hospital-responses")
def get_hospital_responses():
    rows = read_rows("""
        SELECT *
        FROM public.hospital_responses
        ORDER BY response_id
    """)

    return collection(
        "responses", rows, "database"
    )


@app.get("/medical-waste")
def get_medical_waste():
    rows = read_rows("""
        SELECT *
        FROM public.medical_waste
        ORDER BY pickup_id
    """)

    return collection(
        "waste", rows, "database"
    )


# ==========================================
# Emergency and Ambulance APIs
# ==========================================

@app.get("/incidents")
def get_incidents():
    rows = read_fixture(
        "mock_integrations/emergency_incidents.json"
    )

    return collection(
        "incidents", rows, "mock"
    )


@app.get("/ambulances")
def get_ambulances():
    rows = read_fixture(
        "mock_integrations/ambulances.json"
    )

    return collection(
        "ambulances", rows, "mock"
    )


# ==========================================
# AI Agents API
# ==========================================

@app.get("/agents")
def get_agents():
    definitions = [
        (
            "H1",
            "Intake & Assessment",
            "healthcare.intake-assessment"
        ),
        (
            "H2",
            "Hospital Monitoring",
            "healthcare.hospital-monitoring"
        ),
        (
            "H3",
            "Hospital Recommendation",
            "healthcare.hospital-recommendation"
        ),
        (
            "H4",
            "Ambulance Planning",
            "healthcare.ambulance-planning"
        ),
        (
            "H5",
            "Preparation & Handover",
            "healthcare.preparation-handover"
        )
    ]

    rows = [
        {
            "id": code,
            "name": name,
            "agent_id": wire_id,
            "status": "standalone_simulation" if code == "H3" else "not_connected",
            "workflow_connected": False
        }
        for code, name, wire_id in definitions
    ]

    return collection(
        "agents", rows, "definitions"
    )


# ==========================================
# Integration API
# ==========================================

@app.get("/integration")
def get_integration():
    return {
        "mode": "mock",
        "simulated": True,
        "hub_connected": False,

        "catalog": read_fixture(
            "contracts/hub_catalog_v3.json"
        ),

        "trace": read_fixture(
            "mock_integrations/phase1_expected_trace.json"
        ),

        "routes": read_fixture(
            "mock_integrations/transportation_routes.json"
        ),

        "roads": read_fixture(
            "mock_integrations/road_events.json"
        )
    }


# Task 1: local Hub foundation routes (no automatic network calls)
from backend.hub_adapter import router as hub_router
app.include_router(hub_router)


@app.get('/workflow/status')
def get_workflow_status():
    from backend.workflows.graph import workflow_status
    return workflow_status()

# Local H3 computation; no network or database writes.
from backend.h3_api import router as h3_router
app.include_router(h3_router)

from backend.h3_research_api import router as h3_research_router
app.include_router(h3_research_router)

# Optional authenticated local event ingress; requires explicit audit migration.
from backend.h3_events import router as h3_events_router
app.include_router(h3_events_router)
