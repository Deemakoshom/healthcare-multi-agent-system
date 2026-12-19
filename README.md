
# 🏥 MedCity AI
### Smart City Healthcare Multi-Agent System

![Status](https://img.shields.io/badge/Status-Foundation-teal)
![Python](https://img.shields.io/badge/Python-Backend-blue)
![React](https://img.shields.io/badge/React-Frontend-61DAFB)
![Database](https://img.shields.io/badge/PostgreSQL-Database-336791)
![LangGraph](https://img.shields.io/badge/LangGraph-Orchestration-green)

![MedCity AI](frontend/public/hospital-hero.webp)

## 📌 Project Overview

MedCity AI is a Smart City Healthcare Multi-Agent System designed to coordinate hospital resources, emergency incidents, hospital recommendations, ambulance planning, and patient handover through five specialized AI agents.

The system integrates with other smart city sectors through a shared Hub communication protocol.

## ✨ System Features

- Interactive healthcare command center
- Hospital capacity and resource monitoring
- Emergency incident management
- AI agent monitoring
- Ambulance and route visualization
- Hospital preparation and handover
- Cross-sector integration center
- Dark and light modes
- Synthetic data and scenario replay

## 🤖 AI Agents

| ID | Agent | Responsibility |
|---|---|---|
| H1 | Intake & Assessment | Structure emergency medical requirements |
| H2 | Hospital Monitoring | Monitor hospital capacity and readiness |
| H3 | Hospital Recommendation | Evaluate and rank eligible hospitals |
| H4 | Ambulance Planning | Coordinate routes and resource reservations |
| H5 | Preparation & Handover | Reception, approval and handover |

All five agent modules are implemented. The local synthetic H1–H5 scenario runs through per-run LangGraph bindings. Live Hub connectivity remains pending.

## 🏗️ System Architecture

```mermaid
flowchart TD
    UI[React Frontend] <--> API[FastAPI Backend]
    API <--> DB[(PostgreSQL)]
    API <--> LG[LangGraph Foundation]
    LG <--> H1[H1 Assessment]
    LG <--> H2[H2 Monitoring]
    LG <--> H3[H3 Recommendation]
    LG <--> H4[H4 Planning]
    LG <--> H5[H5 Handover]
    API <--> HA[Hub Adapter]
    HA <-. Future live integration .-> HUB[Smart City Hub]
    HUB <--> E[Emergency]
    HUB <--> T[Transportation]
    HUB <--> P[Energy]
    HUB <--> ED[Education]
    HUB <--> W[Waste]
```

## 💻 Technology Stack

| Layer | Technology |
|---|---|
| Frontend | React, Vite, CSS |
| Backend | Python, FastAPI |
| Database | PostgreSQL, SQLAlchemy |
| Agent Orchestration | LangGraph |
| Data Validation | Pydantic, JSON Schema |
| Integration | REST APIs, HTTPX |
| Testing | Pytest |
| Version Control | Git & GitHub |

## 📊 Synthetic Dataset

| Dataset | Records |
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

## 🔗 Cross-Sector Integration

The integration foundation follows the proposed Smart City Hub v3.0 contracts.

- Emergency
- Transportation
- Energy
- Education
- Waste Management

The Hub Adapter currently supports local validation and fixture replay across 16 integration contracts. Live Hub connectivity requires management configuration and joint testing.

## 📂 Project Structure

```text
backend/
    agents/
    schemas/
    workflows/
    main.py
    database.py
    hub_adapter.py

frontend/
    public/
    src/

contracts/
datasets/
mock_integrations/
tests/

schema.sql
load_data.sql
requirements-backend.txt
requirements-contracts.txt
requirements-workflow.txt
```

## 🚀 Getting Started

### Backend

Run from the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-backend.txt -r requirements-contracts.txt -r requirements-workflow.txt
```

Configure PostgreSQL using `backend/.env.example` as a template for a local `backend/.env` file.

For database setup, see `START_HERE.md`.

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload
```

API documentation:

http://127.0.0.1:8000/docs

### Frontend

Open a separate terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open the local URL displayed by Vite.

### Testing

From the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

### Hub Simulation

Open the Integration page in the frontend and select **Run backend replay**.

The replay validates prerecorded integration messages without sending requests to the real Hub.

## ✅ Task 1 — System Foundation

- [x] Frontend foundation
- [x] Backend foundation
- [x] PostgreSQL database structure
- [x] Synthetic and mock data
- [x] Internal data contracts
- [x] Frontend and backend connectivity
- [x] Hub Adapter foundation
- [x] Integration fixture replay
- [x] LangGraph foundation
- [x] GitHub repository
- [x] Complete individual agent implementations (H1–H5 modules are present).
- [x] End-to-end orchestration for the local synthetic H1–H5 scenario.
- [ ] Live cross-sector Hub integration (awaiting Hub test endpoint and partner verification).

## 📖 Documentation

- [Getting Started](START_HERE.md)
- [Task 1 Handoff](TASK1_HANDOFF.md)
- [Team Setup](TEAM_SETUP.md)
- [Data Contracts](CONTRACTS_README.md)
- [Hub Adapter](HUB_UPDATE_README.md)

## 👥 Development Team

Smart City Project — Healthcare Sector

Each team member is responsible for implementing and testing their assigned AI agent.

## ⚠️ Disclaimer

This is an academic simulation project. It does not provide real medical diagnosis, clinical decisions, emergency dispatch or live healthcare services.

---

**MedCity AI | Intelligent Healthcare Coordination**

---

## Task 1 scenario review and test evidence

The healthcare review scenario uses a fixed synthetic clock (`2026-12-05T10:42:00+02:00`) and the same workflow for manual entry and JSON playback. The success case reaches H5 and waits for explicit reviewer approval; after approval, H5 records an in-memory simulated approval. The unavailable case stops at H3 because required ICU capacity is unavailable. No real ambulance dispatch, hospital reservation, or external handover is performed. Detailed expected and actual results are in `docs/task1_healthcare_review_log.txt`.

On 2026-12-19, the team ran the complete Windows test suite twice: **978 passed in 25.60 seconds**, then **978 passed in 25.51 seconds**. These runs were before the small Task 2 dashboard wording change. After the Task 2 dashboard update, `npm run build` passed with Vite 7.3.8: 30 modules transformed; build completed in 1.28 seconds.

Malformed JSON is rejected in the interface while preserving the existing scenario and result; a valid scenario can then be loaded. The scenario tests also cover manual/JSON parity and running both outcomes in either order.

## Task 2 integration status

The local scenario runner binds H1–H5 to LangGraph per run using synthetic fixtures. The Hub adapter validates Protocol V3.0 envelopes and replays local fixtures. The Hub is not live-connected in this submission: no verified Hub test URL, API key, enabled relationship set, or real partner response was available. The current integration demonstration does not send messages externally.

Before claiming live cross-sector integration, obtain the Hub test endpoint and enabled relationships from the Integration team, configure secrets outside Git, and verify real registration, request/response, timeout, duplicate, and recovery behavior. Preserve the partner's actual ACK/result as review evidence if received.

The GitHub repository is public and PR #13 was merged to `main`. Capture the full current commit for the final submission with `git rev-parse HEAD` after `git pull origin main`. Member contribution links are to be added when the team has collected them.
"
