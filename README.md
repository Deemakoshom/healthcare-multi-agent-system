# MedCity AI — Healthcare Multi-Agent System

Healthcare sector prototype for Task 1 review. Records and scenario evidence are synthetic. The review API persists scenario inputs, agent outputs, outcomes, and H5 approval state in PostgreSQL. It does not send Hub messages, reserve real resources, dispatch an ambulance, or perform a physical handover.

## Agents and scenario participation

| Agent | Responsibility | In the submitted review scenario |
|---|---|---|
| H1 — Intake & Assessment | Validates the structured incident and medical needs. | Runs first in both cases. |
| H2 — Hospital Monitoring | Provides the current synthetic facility snapshot, including resources/readiness. | Runs in both cases; the reported ICU availability is the only difference between the two JSON cases. |
| H3 — Hospital Recommendation | Checks eligibility and ranks facilities against needs and current evidence. | Runs in both cases. In the unavailable case it excludes the facility and stops the graph. In the success case it recommends the eligible facility. |
| H4 — Ambulance Planning | Validates route evidence and checks mock transport reservation/capacity. | Runs only after H3 finds an eligible facility and route. |
| H5 — Preparation & Handover | Checks preparation evidence and waits for an explicit reviewer approval action. | In the success case, first returns `awaiting_approval`; the interface button records a simulated reviewer action, then H5 reaches `approved`. Dispatch and handover are not executed. |

The success run participates through H1–H5. H5 does not auto-approve: it waits until the reviewer clicks **Approve preparation**. The unavailable run stops after H3 because there is no eligible hospital; downstream agents do not execute. H2 is an independent monitor whose snapshot is passed to H3/H5 by the coordinator.

## Run locally on Windows

Requires Python 3.11+, Node.js 22+, PostgreSQL, and PowerShell. This review runner does not require Ollama or a Hub URL. Configure the database before launching the review API. Use UTF-8 for PowerShell test output if needed:

```powershell
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new()
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = "1"
```

From the repository root, install backend dependencies, configure `backend/.env` using `backend/.env.example`, and create the scenario audit table once:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-scenario.txt
psql -h 127.0.0.1 -U healthcare_app -d healthcare_db -f migrations/004_healthcare_scenario_runs.sql
.\.venv\Scripts\python.exe -m uvicorn backend.scenario_api:app --host 127.0.0.1 --port 8002
```

If `psql` is unavailable, run the SQL file through pgAdmin's Query Tool. The API health endpoint checks the database and migration and returns HTTP 503 with setup guidance if they are unavailable. Do not commit `backend/.env` or database passwords.

In a second PowerShell window:

```powershell
cd frontend
npm install
npm run dev
```

Open the local URL printed by Vite (normally `http://localhost:5173`) and go to **Integration Center → Healthcare scenario · H1–H5**. The dedicated scenario API runs on port 8002. The existing dashboard snapshot API uses port 8000 and is optional for this scenario lab; if it is unavailable, the dashboard uses local fixtures while the scenario runner remains available.

## Review cases

Load either file in the interface or enter the same values manually and click **Run same H1–H5 workflow**. The JSON and manual form call the same `POST /scenarios/healthcare/run` endpoint and the same LangGraph runner. The fixed clock is `2026-12-05T10:42:00+02:00`.

- `frontend/public/scenarios/scenario_success.json`: same incident and care needs; 2 ICU beds; expected H1–H5 run and H5 returns `awaiting_approval`. The reviewer must click **Approve preparation** to record a simulated approval and reach `approved`.
- `frontend/public/scenarios/scenario_unavailable.json`: identical fields except ICU availability is 0; expected **unavailable**, H3 excludes the facility for insufficient required ICU capacity, and H4/H5 do not run.

Both cases can run repeatedly in either order because each request creates a new graph state. Every run is stored in `public.healthcare_scenario_runs`; the page shows the run ID and recent saved history. H5's pending record is updated by the explicit approval action using the same run ID, and a duplicate approval is rejected. Reset clears only the form; it does not delete saved audit records. The upload handler parses and validates the complete JSON before replacing any form values. Malformed JSON leaves the current input and last result intact, displays an error, and does not call the API; a valid file can then be loaded and run.

## Expected and actual review log

Captured from the submitted source tree by `scripts/review_healthcare_scenarios.py` (reproducible command below). The result is a run log rather than a screenshot; all timestamps are fixed synthetic time:

```text
scenario_success.json: expected H5 awaiting explicit reviewer approval
  actual: awaiting_approval; H5=awaiting_approval; blocked_at=prepare
scenario_success.json + reviewer click: expected approved preparation
  actual: success; workflow_status=review_complete; blocked_at=None
  participating: H1, H2, H3, H4, H3, H4, H5
  reason: Synthetic plan reached H5 preparation approval; no dispatch was sent.
  approval action: saved to the scenario's PostgreSQL audit record with a simulated reviewer identity and fixed scenario time.
scenario_unavailable.json: expected unavailable / H3 stops for ICU shortage
  actual: unavailable; workflow_status=hold; blocked_at=select_candidates
  participating: H1, H2, H3
  reason: No eligible hospital: required ICU capacity is unavailable.
manual payload == JSON payload: same input, workflow and outcome after same approval action
state isolation: unavailable → awaiting_approval → approved → unavailable
```

The detailed expected/actual output is also in [`docs/task1_healthcare_review_log.txt`](docs/task1_healthcare_review_log.txt). The review log and scenario test suite are the current result evidence. The interface is locally runnable if Management also wants screenshots. Malformed-upload behavior is implemented in the interface: a malformed `.json` displays an error while preserving the current values and result; a valid scenario can then be loaded.

### Verification recorded for this revision

| Check | Actual result |
|---|---|
| Healthcare scenario and full-workflow integration tests | `16 passed` (0.78 s) |
| Success case before reviewer action | `awaiting_approval`; H5 waits at `prepare` |
| Success case after **Approve preparation** | `success`; H5 approval is saved to the existing scenario run; no dispatch |
| ICU-unavailable case | `unavailable`; H3 stops at `select_candidates` because ICU capacity is insufficient |
| Manual input vs JSON playback | Same payload, workflow, and decision for equivalent inputs |
| Scenario order/reset check | `unavailable → awaiting_approval → success → unavailable` |
| Malformed JSON recovery | Error shown; previous scenario state/result preserved; valid JSON remains loadable |

On 2026-12-19, the team ran the full suite twice from its complete Windows checkout: `978 passed in 25.60s`, then `978 passed in 25.51s`. Those runs predate the PostgreSQL scenario persistence change below; rerun the scenario and full suites after applying it. The production frontend build was separately recorded as passing with Vite 7.3.8 (30 modules transformed, 1.28 seconds).

### Scenario persistence change

Apply `migrations/004_healthcare_scenario_runs.sql` before starting the review API. API runs now require PostgreSQL and fail visibly rather than returning an unsaved result. The new review-history endpoint is `GET /scenarios/healthcare/runs?limit=10`. Scenario reset is a UI reset only; saved audit rows remain in PostgreSQL.

### Hub inbound webhook and explicit Emergency processing

The main API exposes `POST /v1/webhook` to validate and durably store supported synthetic v3 events. An operator can then explicitly run a stored `emergency.incident.verified` message through the existing H1–H5 graph with `POST /hub/inbox/{message_id}/process`. The workflow result and inbox status update commit atomically; repeating the process request returns the prior run. H2 capacity and H4 route evidence come from declared local synthetic fixtures because the inbound incident event does not carry those data. H5 stops for a human approval. No reservations or dispatches are created. Configure separate inbound and process tokens, apply `migrations/005_hub_inbox.sql`, and follow [`docs/HUB_INBOUND_WEBHOOK.md`](docs/HUB_INBOUND_WEBHOOK.md). This remains a local synthetic integration, not a live Hub connection.

## Verify

```powershell
.\.venv\Scripts\python.exe -m pip install pytest httpx
.\.venv\Scripts\python.exe -m pytest tests/test_healthcare_scenario_review.py tests/test_full_workflow_integration.py -q
.\.venv\Scripts\python.exe -m pytest tests -q
cd frontend
npm run test:scenarios
npm run build
```

The runner pins synthetic timestamps and mock evidence. It is a workflow demonstration, not a clinical validation or live emergency dispatch service.

## GitHub submission status

The healthcare scenario review and Task 2 dashboard clarification have been pushed and merged. GitHub showed PR #13 merged to `main`, with abbreviated main commit `f320130`. The repository is public, so Management can read it. To record the full current SHA after pulling `main`, run `git pull origin main` followed by `git rev-parse HEAD` from the repository root.

Member-specific contribution links remain to be added when the team has collected them. The repository contains synthetic partner fixtures only; include an actual partner message only if the team received one.


## Task 2 integration status

The local healthcare scenario runner invokes the LangGraph workflow with explicit per-run H1–H5 bindings and synthetic fixtures. The integration dashboard distinguishes that runnable scenario from the separate default workflow scaffold; `Scaffold` in the dashboard does not mean the review scenario failed to execute.

The Hub adapter validates Protocol V3.0 envelopes, replays prerecorded fixtures, and exposes explicit register/send/poll routes behind configuration and authorization checks. In the submitted demo, the Hub is **not connected**: there is no verified Hub URL, API key, enabled relationship set, or live partner response. No message is sent externally. Cross-sector interoperability is therefore verified only against local schemas and fixtures, not against partner services.

Before claiming live Task 2 integration, configure credentials outside source control, obtain the Hub test endpoint and enabled relationship IDs from the Integration team, then verify registration, one permitted request/response per required relationship, timeout/retry behavior, duplicate handling, and recovery after restart. Record the partner team’s actual ACK/result and timestamp in the integration evidence. Do not commit API keys or tokens.
