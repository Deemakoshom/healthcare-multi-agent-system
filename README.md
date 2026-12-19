# 🏥 MedCity AI
### Smart City Healthcare Multi-Agent System

![Status](https://img.shields.io/badge/Status-Scenario_Review_Complete-teal)
![Python](https://img.shields.io/badge/Python-Backend-blue)
![React](https://img.shields.io/badge/React-Frontend-61DAFB)
![Database](https://img.shields.io/badge/PostgreSQL-Database-336791)
![LangGraph](https://img.shields.io/badge/LangGraph-Orchestration-green)

![MedCity AI — ambulance arriving at the hospital](frontend/public/hospital-hero.webp)

## 📌 Project Overview

MedCity AI is a Smart City Healthcare Multi-Agent System designed to coordinate hospital resources, emergency incidents, hospital recommendations, ambulance planning, and patient preparation through five specialized healthcare agents.

The system includes a React dashboard, a FastAPI backend, PostgreSQL persistence, a LangGraph H1–H5 workflow, and an adapter for Smart City Hub v3.0 messages. The emergency workflow and the integration evidence documented here use synthetic data and local fixtures.

## ✨ System Features

- Interactive healthcare command center
- Hospital capacity and resource monitoring
- Emergency incident intake and assessment
- AI agent activity monitoring
- Hospital recommendation and ranking
- Simulated ambulance route and capacity planning
- Hospital preparation approval workflow
- Cross-sector Integration Center
- Synthetic scenario playback and saved run history
- PostgreSQL persistence for scenario runs and inbound messages

## 🤖 AI Agents

| ID | Agent | Responsibility |
|---|---|---|
| H1 | Intake & Assessment | Validates an incident and structures medical requirements. |
| H2 | Hospital Monitoring | Supplies the current synthetic hospital capacity and readiness snapshot. |
| H3 | Hospital Recommendation | Checks hospital eligibility and ranks suitable facilities. |
| H4 | Ambulance Planning | Checks simulated routes and capacity and builds a transport plan. |
| H5 | Preparation & Handover | Checks preparation evidence and waits for explicit reviewer approval. |

### Agent Models and Algorithms

| Agent | Models and algorithms |
|---|---|
| **H1 – Incident Intake and Assessment** | Uses the local **Qwen3:0.6b** language model through Ollama to extract incident details and care needs. Text rules verify the extracted claims, and Regex extraction is used as a fallback if the model is unavailable or returns invalid output. |
| **H2 – Hospital Monitoring** | Forecasts bed occupancy with **Random Forest Regressor** and **HistGradientBoosting Regressor**, compared with last-value and 24-hour seasonal baselines; selects a forecast method using validation MAE. Uses **Isolation Forest** for anomaly detection. |
| **H3 – Hospital Recommendation and Allocation** | Applies eligibility rules for capacity, readiness, power, and evidence freshness, then ranks hospitals using a weighted score (**70% ETA, 30% remaining capacity**). Its multi-group allocation module implements and compares **Greedy**, **Branch & Bound**, and **OR-Tools CP-SAT**, evaluating assignments by patients served, priority, and ETA. |
| **H4 – Ambulance and Route Planning** | Rejects invalid or expired route evidence, then ranks routes using ETA and evidence validity (**70% ETA, 30% validity**). Ranks transport options using ETA, capacity fit, and evidence validity (**60%, 25%, 15%**). |
| **H5 – Preparation and Handover** | Uses deterministic evidence checks and a finite-state machine to control preparation approval, dispatch-request, dispatch, and handover transitions. It does not use an LLM or machine-learning model. |

The H1–H5 workflow has been run end-to-end with synthetic emergency scenarios. H5 approval records readiness for preparation; it does not dispatch an ambulance or perform a physical handover.

## 🏗️ System Architecture

```mermaid
flowchart TD
    UI[React Healthcare Dashboard] <--> API[FastAPI Backend]
    API <--> DB[(PostgreSQL)]
    API <--> LG[LangGraph Workflow]
    LG --> H1[H1 Intake]
    LG --> H2[H2 Monitoring]
    LG --> H3[H3 Recommendation]
    LG --> H4[H4 Ambulance Planning]
    LG --> H5[H5 Preparation and Approval]
    API <--> HA[Integration Hub Adapter]
    HA -. Synthetic v3 events .-> HUB[Smart City Hub Interface]
    HUB -. Partner contracts .-> E[Emergency]
    HUB -. Partner contracts .-> T[Transportation]
    HUB -. Partner contracts .-> P[Energy]
    HUB -. Partner contracts .-> ED[Education]
    HUB -. Partner contracts .-> W[Waste Management]
```

The locally demonstrated inbound flow accepts a synthetic Emergency incident, stores it in the Healthcare inbox, and processes it through the H1–H5 workflow when explicitly requested. Other sector relationships are represented by Hub contracts and local fixtures.

## 💻 Technology Stack

| Layer | Technology |
|---|---|
| Frontend | React, Vite, CSS |
| Backend | Python, FastAPI |
| Database | PostgreSQL, SQLAlchemy |
| Agent Orchestration | LangGraph |
| Data Validation | Pydantic, JSON Schema |
| Integration | REST APIs, HTTPX, Smart City Hub v3.0 contracts |
| Testing | Pytest |
| Version Control | Git & GitHub |

## 📊 Synthetic Dataset

| Dataset | Records in the project dataset |
|---|---:|
| Hospitals | 10 |
| Hospital Resources | 60 |
| Hospital Status | 10 |
| Hospital History | 21,600 |
| Hospital Responses | 200 |
| Medical Waste | 100 |
| Emergency Incidents | 200 |
| Ambulances | 5 |

All data is synthetic and intended for academic development and simulation.

## 🗄️ PostgreSQL Database

The Healthcare database contains the core tables below. The scenario and inbound event migrations add two persistence tables for the latest workflow:

| Table | Purpose |
|---|---|
| `hospitals` | Hospital and facility records. |
| `hospital_status` | Current facility status and readiness. |
| `hospital_resources` | Hospital resource and capacity data. |
| `hospital_responses` | Hospital responses to care and transport plans. |
| `hospital_history` | Historical hospital status and resource records. |
| `h3_decision_audit` | H3 eligibility and recommendation audit records. |
| `medical_waste` | Medical-waste records. |
| `healthcare_scenario_runs` | Scenario inputs, participating agents, workflow outputs, outcomes, approvals, and timestamps. |
| `hub_inbox_messages` | Accepted synthetic Hub envelopes, processing status, and linked run IDs. |

The screenshot shows the seven core project tables in pgAdmin. The two additional tables are created by `migrations/004_healthcare_scenario_runs.sql` and `migrations/005_hub_inbox.sql`.

![Healthcare database tables in pgAdmin](docs/screenshots/database_tables.webp)

## 🚑 Completed Emergency Scenarios

Both review scenarios use the same synthetic incident and care needs, with ICU capacity changed between runs:

| Scenario | Final result | Workflow evidence |
|---|---|---|
| 2 ICU beds available | **Success after H5 approval** | H1–H5 participated. H5 first waited for reviewer approval; the reviewer approved preparation and the action was saved in PostgreSQL. |
| 0 ICU beds available | **Unavailable at H3** | H1 and H2 validated the incident and supplied the hospital snapshot. H3 found no eligible hospital because required ICU capacity was unavailable; H4 and H5 did not run. |

The successful processed emergency event has message ID `f20cc11b-e620-49a5-8c8e-e21f20159e80` and scenario run ID `7e46f8d7-13f4-45db-8e1c-3af09281be39`. The saved run outcome is `success`; approval was simulated, and `external_sending` was `false`.

![Successful scenario outcome and saved reviewer approval in PostgreSQL](docs/screenshots/approved_scenario_database.webp)

### Scenario interface evidence

The screenshots below are from the local review interface. The simulation clock is fixed at `2026-12-05T10:42:00+02:00`, and both cases use two patients, one critical patient, and the same required care needs. The success case has two available ICU beds; the unavailable case has zero.

| Evidence | What it shows |
|---|---|
| ![Successful healthcare scenario result](docs/screenshots/scenario_success_result.webp) | The command center dashboard and synthetic project overview. The “API + DB connected” indicator is local app status; the screenshot does not indicate a live Smart City Hub connection.  |
| ![MedCity AI command center dashboard](docs/screenshots/command_center_dashboard.webp) |The success JSON inputs and final SUCCESS result. The plan reached H5 preparation approval; this is a simulated approval and no ambulance dispatch was sent. |
| ![Unavailable healthcare scenario result](docs/screenshots/scenario_unavailable_result.webp) | The unavailable JSON inputs (`icu_beds_available: 0`) and the reason: no eligible hospital because required ICU capacity is unavailable. |
| ![Participating agents in the unavailable scenario](docs/screenshots/scenario_unavailable_agents.webp) | The unavailable case's participating agents: H1 validates the incident, H2 supplies the hospital snapshot, and H3 excludes `FAC-DEMO-01` for insufficient `icu_bed` capacity. H4 and H5 do not run after H3 finds no eligible facility. |
| ![Smart City Hub contract catalog in the Integration Center](docs/screenshots/integration_contract_catalog.webp) | The Integration Center's contract catalog lists example partner contracts, directions, phases, and message types. The project uses a mock adapter; this catalog is documentation/UI evidence and does not mean a live Hub connection is active. |

For the successful case, H1–H5 participate: H1 validates the incident, H2 supplies the snapshot, H3 checks and ranks eligible facilities, H4 checks the route and simulated transport capacity, and H5 checks preparation evidence and waits for reviewer approval. The reviewer action changes the result from `awaiting_approval` to `success`; the system still does not dispatch an ambulance. The unavailable case stops at H3, as shown above.

Expected and actual results, the approval action, and the manual-entry versus JSON comparison are recorded in [`docs/task1_healthcare_review_log.txt`](docs/task1_healthcare_review_log.txt). The same workflow can be started from manual inputs or either JSON example under `frontend/public/scenarios/`.

### JSON error handling and recovery

The scenario file loader validates the complete JSON before applying it. A malformed file shows a clear error and preserves the current inputs and last result; loading a valid scenario JSON updates the inputs and clears any stale result. These behaviors are covered by [`frontend/tests/healthcareScenarioInput.test.js`](frontend/tests/healthcareScenarioInput.test.js). Run the frontend scenario tests from the `frontend/` directory with `npm run test:scenarios`. The recorded run sequence and expected/actual outcomes are in [`docs/task1_healthcare_review_log.txt`](docs/task1_healthcare_review_log.txt).

## 🔗 Cross-Sector Integration

The integration foundation follows Smart City Hub v3.0 contracts for these sector relationships:

- Emergency
- Transportation
- Energy
- Education
- Waste Management

The main API accepts supported synthetic v3 envelopes at `POST /v1/webhook`. Acceptance durably records the envelope; an operator explicitly processes an emergency event using `POST /hub/inbox/{message_id}/process`. Processing uses declared local synthetic hospital and route fixtures and is idempotent. The local demo validates and processes synthetic messages; it does not connect to a live Hub or send messages to external partners.

- Sample synthetic partner messages: [`phase1_expected_trace.json`](mock_integrations/phase1_expected_trace.json).
- Webhook example and setup: [`HUB_INBOUND_WEBHOOK.md`](docs/HUB_INBOUND_WEBHOOK.md).

## 📂 Project Structure

```text
backend/
    agents/
    schemas/
    workflows/
    hub_adapter.py
    hub_inbox.py
    hub_processor.py
    main.py
    scenario_api.py
    scenario_runner.py
    scenario_store.py
frontend/
    public/
    src/
contracts/
datasets/
docs/
migrations/
mock_integrations/
tests/
```

## 🚀 Getting Started

### Backend

Run from the repository root in PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-scenario.txt
```

Configure PostgreSQL and local tokens in `backend/.env` using `backend/.env.example` and `INTEGRATION_HUB.env.example` as templates. Do not commit local credentials. Apply both migrations as a database owner (or run them in pgAdmin’s Query Tool):

```powershell
psql -h 127.0.0.1 -U healthcare_app -d healthcare_db -f migrations/004_healthcare_scenario_runs.sql
psql -h 127.0.0.1 -U healthcare_app -d healthcare_db -f migrations/005_hub_inbox.sql
```

Start the API:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Interactive API documentation (Swagger UI) is available at `http://127.0.0.1:8000/docs` while the backend is running locally.

### Frontend

Open a separate terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open the local URL displayed by Vite. The scenario lab is in **Integration Center → Healthcare scenario · H1–H5**. Example JSON scenarios are in `frontend/public/scenarios/`.

### Review Endpoints

| Method and path | Purpose |
|---|---|
| `GET /health` | Check API and database availability. |
| `POST /v1/webhook` | Validate and store a synthetic Hub v3 event. |
| `POST /hub/inbox/{message_id}/process` | Explicitly process a stored emergency event through H1–H5. |
| `GET /scenarios/healthcare/runs?limit=10` | View recent saved scenario runs. |

More details: [`docs/HUB_INBOUND_WEBHOOK.md`](docs/HUB_INBOUND_WEBHOOK.md) and [`docs/SCENARIO_DATABASE_PERSISTENCE.md`](docs/SCENARIO_DATABASE_PERSISTENCE.md).

## ✅ Task 1 — System Foundation

- [x] Frontend and backend foundation
- [x] PostgreSQL database structure and synthetic data
- [x] Internal data contracts and validation
- [x] Healthcare agents H1–H5
- [x] LangGraph emergency scenario workflow
- [x] Synthetic success and capacity-unavailable scenarios
- [x] H5 reviewer approval state persisted in PostgreSQL

## 📖 Documentation

- [Getting Started](START_HERE.md)
- [Task 1 Handoff](TASK1_HANDOFF.md)
- [Team Setup](TEAM_SETUP.md)
- [Data Contracts](CONTRACTS_README.md)
- [Hub Adapter](HUB_UPDATE_README.md)
- [Inbound webhook](docs/HUB_INBOUND_WEBHOOK.md)
- [Scenario database persistence](docs/SCENARIO_DATABASE_PERSISTENCE.md)

## ⚠️ Disclaimer

This is an academic simulation project using synthetic data. It does not provide real medical diagnosis or clinical decisions, connect to a live healthcare Hub, reserve real resources, dispatch ambulances, or provide live healthcare services.

---

**MedCity AI | Intelligent Healthcare Coordination**


# Team Contributions — Task Work Evidence

## Deemakoshom
- H2 Hospital Monitoring: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/6cd529cce5d0731e9c02035ed0046eccaf259152
- H3 Hospital Recommendation V0.7: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/b16fde5cfef3da2fb1bce21b087cd1e85781378a
- H3 integration and reliability tests: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/2a512150a7fc37a63180fdb188ac532768fcd4fb
- Task 1 healthcare scenario review implementation: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/4c5d175a8c4ac4570e527f133d5415e95f01a120

## 211165-design
- H1 hybrid AI intake implementation: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/799d89ebf28558b07ac27c42dc7b1429ce2c4292
- H1 deterministic integration test fix: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/afcfd15302e3b172e0648bbe111aa794332a5833

## Islam-awad8
- H4 ambulance planning and mock integration tests: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/a9d62522755b3738c2fcf8e644eec489ae8963c5
- H4 agent refactor: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/e24a14b853c26011ae0082e68b426c192e0c2634
- H4 adaptive integration: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/079bc7c9f6f89c6f9bb7147a1090b00cd723ecad
- H4 scenario evaluation and decision display: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/3190afbca55316ebf5ab03658252970e567009ec

## 237102-lang
- H5 preparation and handover implementation: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/a309f8a2fac39cb9ca51bb0faf162298efcef684
- H5 follow-up implementation: https://github.com/Deemakoshom/healthcare-multi-agent-system/commit/fa72f77eb9052d29fbd37d7b7ac797b67542a788

