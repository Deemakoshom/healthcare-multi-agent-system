# MedCity AI — Healthcare Multi-Agent System

Healthcare sector prototype for Task 1 review. Records and scenario evidence are synthetic. The scenario review runner is stateless and does not send Hub messages, persist scenario state, reserve real resources, dispatch an ambulance, or perform a physical handover.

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

Requires Python 3.11+, Node.js 22+, and PowerShell. This review runner does not require PostgreSQL, Ollama, a Hub URL, or credentials. Use UTF-8 for PowerShell test output if needed:

```powershell
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new()
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = "1"
```

From the repository root, install backend dependencies and start the stateless scenario API:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-scenario.txt
.\.venv\Scripts\python.exe -m uvicorn backend.scenario_api:app --host 127.0.0.1 --port 8002
```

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

Both cases can run repeatedly in either order because each request creates a new in-memory graph state. The upload handler parses and validates the complete JSON before replacing any form values. Malformed JSON leaves the current input and last result intact, displays an error, and does not call the API; a valid file can then be loaded and run.

## Expected and actual review log

Captured from the submitted source tree by `scripts/review_healthcare_scenarios.py` (reproducible command below). The result is a run log rather than a screenshot; all timestamps are fixed synthetic time:

```text
scenario_success.json: expected H5 awaiting explicit reviewer approval
  actual: awaiting_approval; H5=awaiting_approval; blocked_at=prepare
scenario_success.json + reviewer click: expected approved preparation
  actual: success; workflow_status=review_complete; blocked_at=None
  participating: H1, H2, H3, H4, H3, H4, H5
  reason: Synthetic plan reached H5 preparation approval; no dispatch was sent.
  approval action: recorded in-memory with simulated reviewer identity and fixed scenario time.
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
| Success case after **Approve preparation** | `success`; H5 records the simulated approval in memory; no dispatch |
| ICU-unavailable case | `unavailable`; H3 stops at `select_candidates` because ICU capacity is insufficient |
| Manual input vs JSON playback | Same payload, workflow, and decision for equivalent inputs |
| Scenario order/reset check | `unavailable → awaiting_approval → success → unavailable` |
| Malformed JSON recovery | Error shown; previous scenario state/result preserved; valid JSON remains loadable |

The targeted test run emitted one environment-level `PytestRemovedIn10Warning` from the installed AnyIO pytest plugin; it did not fail a project test. The full project suite must be run again from the complete Git checkout after applying this revision. The review archive available for this update omitted `datasets/` and `migrations/`, so a full-suite result cannot be honestly reported from that archive.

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

The review archive received for this update did not contain the repository's `datasets/` or `migrations/` directories. The two scenario suites are verified here; the entire existing suite cannot be confirmed from that archive because H2 tests require the omitted CSV data. Apply this overlay to the complete Git checkout before producing the final project ZIP.

## GitHub submission steps still to complete

This workspace copy is an archive without a `.git` directory or remote, so it cannot create or verify the team's commit SHA, push to GitHub, or change repository permissions. Apply the updated files to the team's Git checkout, then from PowerShell at the repository root run:

```powershell
git status --short --branch
git add README.md docs/task1_healthcare_review_log.txt
git commit -m "docs: record healthcare scenario review results"
git push
git rev-parse HEAD
git remote -v
```

Copy the resulting full SHA and repository URL into the submission message. If the repository is private, grant Management read access in GitHub. Member contribution links and any real partner message can be added tomorrow; the archive contains only synthetic partner examples in `mock_integrations/transportation_routes.json` and `mock_integrations/phase1_expected_trace.json`, not a real partner message.


## Task 2 integration status

The local healthcare scenario runner invokes the LangGraph workflow with explicit per-run H1–H5 bindings and synthetic fixtures. The integration dashboard distinguishes that runnable scenario from the separate default workflow scaffold; `Scaffold` in the dashboard does not mean the review scenario failed to execute.

The Hub adapter validates Protocol V3.0 envelopes, replays prerecorded fixtures, and exposes explicit register/send/poll routes behind configuration and authorization checks. In the submitted demo, the Hub is **not connected**: there is no verified Hub URL, API key, enabled relationship set, or live partner response. No message is sent externally. Cross-sector interoperability is therefore verified only against local schemas and fixtures, not against partner services.

Before claiming live Task 2 integration, configure credentials outside source control, obtain the Hub test endpoint and enabled relationship IDs from the Integration team, then verify registration, one permitted request/response per required relationship, timeout/retry behavior, duplicate handling, and recovery after restart. Record the partner team’s actual ACK/result and timestamp in the integration evidence. Do not commit API keys or tokens.
