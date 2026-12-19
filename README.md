# MedCity AI — Healthcare Multi-Agent System

MedCity AI demonstrates how five healthcare agents coordinate around a synthetic emergency incident. The project includes a local H1–H5 workflow, PostgreSQL persistence for scenario evidence, and an authenticated inbound webhook for synthetic Integration Hub events.

All demonstrated records and partner responses are synthetic. The workflow does not contact a live Hub, reserve real resources, dispatch an ambulance, or perform a physical patient handover.

## Healthcare agents

| Agent | Role in the workflow |
|---|---|
| H1 — Intake & Assessment | Validates the incident and structures patient needs. |
| H2 — Hospital Monitoring | Supplies the current synthetic hospital capacity and readiness snapshot. |
| H3 — Hospital Recommendation | Checks hospital eligibility and ranks suitable facilities. |
| H4 — Ambulance Planning | Checks simulated routes and ambulance capacity and builds a transport plan. |
| H5 — Preparation & Handover | Checks preparation evidence and waits for a reviewer’s explicit approval. |

## Completed emergency scenarios

The team ran the same synthetic emergency scenario with different ICU availability:

| Scenario | Result | What the workflow demonstrated |
|---|---|---|
| Hospital available: 2 ICU beds | **Success after reviewer approval** | H1–H5 completed their review path. H5 first waited for approval; the reviewer approved preparation, and the approval was saved with the run. |
| Hospital unavailable: 0 ICU beds | **Unavailable at H3** | H1 and H2 supplied the incident and hospital snapshot. H3 found no eligible hospital because the required ICU capacity was unavailable, so later stages did not run. |

A separate inbound emergency event was accepted into the durable inbox and explicitly processed through the same synthetic healthcare workflow. The successful approved run is recorded as `f20cc11b-e620-49a5-8c8e-e21f20159e80`; its scenario run ID is `7e46f8d7-13f4-45db-8e1c-3af09281be39`. The saved result is `success`, with simulated reviewer approval. `simulated` was `true` and `external_sending` was `false`.

### Saved approval result

This pgAdmin result shows the successful outcome and the reviewer approval stored in PostgreSQL.

![Successful scenario outcome and saved approval in PostgreSQL](docs/screenshots/approved_scenario_database.webp)

## PostgreSQL tables

The Healthcare database contains these seven core tables, as shown in pgAdmin:

| Table | Purpose |
|---|---|
| `hospitals` | Hospital/facility records. |
| `hospital_status` | Current hospital status and readiness. |
| `hospital_resources` | Facility resource and capacity records. |
| `hospital_responses` | Hospital response records. |
| `hospital_history` | Historical hospital data. |
| `h3_decision_audit` | H3 recommendation and decision audit records. |
| `medical_waste` | Medical-waste records. |

Two additional tables support the completed integration and scenario review:

| Table | Purpose |
|---|---|
| `healthcare_scenario_runs` | Saves scenario inputs, participating agents, workflow results, approval actions, outcomes, and timestamps. |
| `hub_inbox_messages` | Saves accepted synthetic Hub envelopes and their processing status/run reference. |

![Healthcare PostgreSQL tables listed in pgAdmin](docs/screenshots/database_tables.webp)

The two added tables are created by `migrations/004_healthcare_scenario_runs.sql` and `migrations/005_hub_inbox.sql`.

## Run the local review

Requirements: Python 3.11+, Node.js, PostgreSQL, and PowerShell.

1. Create a virtual environment and install the scenario dependencies:

   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements-scenario.txt
   ```

2. Configure `backend/.env` using `backend/.env.example`, then apply the migrations as a database owner. For the inbound webhook, configure the `healthcare_app` database role and the tokens described in `docs/HUB_INBOUND_WEBHOOK.md`.

   ```powershell
   psql -h 127.0.0.1 -U healthcare_app -d healthcare_db -f migrations/004_healthcare_scenario_runs.sql
   psql -h 127.0.0.1 -U healthcare_app -d healthcare_db -f migrations/005_hub_inbox.sql
   ```

   You can also run each SQL file in pgAdmin’s Query Tool.

3. Start the API:

   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
   ```

4. Start the frontend in another PowerShell window:

   ```powershell
   cd frontend
   npm install
   npm run dev
   ```

5. Open the local Vite URL and use **Integration Center → Healthcare scenario · H1–H5** to run the scenarios and review saved runs.

The review API also provides `GET /scenarios/healthcare/runs?limit=10`. Synthetic inbound emergency events are accepted at `POST /v1/webhook` and explicitly processed at `POST /hub/inbox/{message_id}/process`. Processing is idempotent: repeating the request returns the stored run. See [`docs/HUB_INBOUND_WEBHOOK.md`](docs/HUB_INBOUND_WEBHOOK.md) for the event envelope and authorization headers.

## Integration scope

The local adapter validates Integration Hub Protocol V3.0 envelopes and works with synthetic event data and local fixtures. Live Hub connectivity and external partner responses are outside the demonstrated run. Approval records preparation readiness only; it does not initiate dispatch.
