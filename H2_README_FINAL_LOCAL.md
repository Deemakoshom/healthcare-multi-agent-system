# MedCity AI — H2 Hospital Monitoring Intelligence

**Status:** locally verified academic implementation (15 December 2026); 702 Python regression tests passed. Team deployment and joint partner acceptance are separate. Branch: `agent/h2-monitoring`. This document is an additive H2-specific guide; it does not replace the team's README or authorize publication.

## 1. Purpose and boundaries

H2 monitors hospital resources, explicit service evidence and power availability, computes conservative readiness, and produces versioned snapshots. Optional machine-learning signals support explainable advisory risk and adaptive monitoring. All supplied data and incident scenarios are synthetic. The system does not make clinical decisions, reserve beds, dispatch transport, deliver external messages or represent a production service.

## 2. Implementation map

| Module (`backend/agents/`) | Responsibility |
|---|---|
| `h2_monitoring.py` | Evidence freshness, confirmed capacity, readiness and alerts |
| `h2_energy.py` | Energy event validation, stale/duplicate/conflicting evidence |
| `h2_sources.py` | CSV and PostgreSQL input adapters |
| `h2_store.py` | Versioned snapshot history, atomic writes and concurrency |
| `h2_forecasting.py` | Hour-ahead occupancy prediction, chronological evaluation and baselines |
| `h2_anomaly.py` | Isolation Forest anomaly signals |
| `h2_risk.py` | Explainable advisory risk, missing evidence and conservative floors |
| `h2_adaptive.py` | Adaptive deadlines, event-driven reevaluation and notification intents |
| `h2_partner_events.py` | Validated outbound R08/R10 previews; freshness and complete roster checks |

Standalone entry points live under `backend/h2_*.py`; the review lab also includes `backend/h2_review_local.html`. Migration `migrations/002_h2_snapshot_history.sql` is additive and optional. Tests live in `tests/test_h2*.py`. Detailed design notes are in `H2_STAGE3_LOCAL.md` through `H2_STAGE9C_LOCAL.md` (including 9A/9B/9C), `H2_V2_STAGE1_LOCAL.md` and `H2_PERSISTED_LOCAL.md`. The latest persisted reader and bounded scheduled writer are in `backend/h2_persisted_local.py`; partner preview CLI is in `backend/h2_partner_local.py`.

## 3. Environment and installation (Windows PowerShell)

Run from the H2 worktree root. Reuse the existing dedicated environment if it is already installed. For a fresh environment only:

```powershell
cd "$HOME\Downloads\MedCity_AI_H2"
py -3.11 -m venv "$HOME\Downloads\MedCity_H2_ML_env"
$ml = "$HOME\Downloads\MedCity_H2_ML_env\Scripts\python.exe"
& $ml -m pip install -r requirements-backend.txt -r requirements-contracts.txt -r requirements-h3-research.txt -r requirements-h2-ml.txt -r requirements-h2-scheduler.txt "langgraph>=1.0,<2" "pytest>=8,<10"
& $ml -m pip check
$env:OMP_NUM_THREADS = "2"
$env:OPENBLAS_NUM_THREADS = "2"
```

The explicit LangGraph dependency is needed for full H3 workflow regression tests; OR-Tools alone does not install it. The ML requirements pin pandas 2.2.3, NumPy 2.3.5, scikit-learn 1.8.0 and Joblib 1.5.3. The scheduler requirements use APScheduler 3.x. These are dependency declarations, not a complete transitive lockfile. Keep `backend/.env`, virtual environments, local model artifacts and credentials out of Git.

## 4. Local execution

Set paths to the two trusted, self-trained model bundles (existing runs need not be retrained):

```powershell
$ml = "$HOME\Downloads\MedCity_H2_ML_env\Scripts\python.exe"
$f = "$HOME\Downloads\MedCity_H2_Forecast_Run1"
$a = "$HOME\Downloads\MedCity_H2_Anomaly_Run1"
```

For training from scratch, choose **new or empty** output directories outside the repository; the example below uses Run2:

```powershell
& $ml -m backend.h2_train --output "$HOME\Downloads\MedCity_H2_Forecast_Run2"
& $ml -m backend.h2_train_anomaly --output "$HOME\Downloads\MedCity_H2_Anomaly_Run2"
```

Each trainer writes a Joblib model and `metrics.json` with data hash, versions and evaluation. Never load untrusted Joblib/pickle files. For Run2 update `$f` and `$a` accordingly.

### Read-only baseline and advisory evaluation

```powershell
& $ml -m backend.h2_local --source csv --clock 2026-12-05T10:42:00+02:00 --demo-services
& $ml -m backend.h2_risk_local --clock 2026-12-05T10:42:00+02:00 --issue 2026-12-05T08:00:00+00:00 --forecast-dir $f --anomaly-dir $a --demo-services
```

With a configured local PostgreSQL database and existing synthetic source tables, substitute `--source db` for CSV in the first command. Without `--persist`, it is read-only. Do not rerun initial schema/data-loading scripts against a populated shared database. `--demo-services` supplies explicit service evidence for FAC-DEMO-01 only; the other nine facilities remain uncertain, not presumed unavailable.

### Interactive review

```powershell
& $ml -m backend.h2_review_local --forecast-dir $f --anomaly-dir $a
```

Open `http://127.0.0.1:8012`. The independent loopback lab is not mounted into the shared frontend or main API. Stop with Ctrl+C.

| Action | Expected result |
|---|---|
| Initial state | 10 facilities; H3 eligible=1; H5 fixture PASS; FAC-DEMO-01 ready/low/v1 |
| Apply R08 power event | H3 eligible=0; H5 fixture BLOCKED; FAC-DEMO-01 uncertain/high/v2; one local intent |
| Advance 1 minute | 10:43; next checks 10:44; no new version or intent for unchanged evidence |
| Advance to evidence expiry | 10:52; confirmed beds become unconfirmed; first facility v3, others v2; 10 intents |
| Reset replay | Restore initial state including v1 and PASS |

H3 uses actual candidate selection. H5 uses the shared validation gate with a fixed simulated approval record, **not** the actual H5 agent. Reset affects only in-memory replay.

### Automatic scheduler and stress replay

```powershell
& $ml -m backend.h2_scheduler_local --forecast-dir $f --anomaly-dir $a --power-event
& $ml -m backend.h2_stress_local --sizes 10 100 500
```

The scheduler runs a bounded historical replay (default 60x, 11 simulated minutes). It is not a live service. The stress benchmark uses duplicated synthetic fixtures with injected advisory signals, not real-time ML inference, networking or PostgreSQL.

### PostgreSQL persistence verification

The isolated verifier requires CREATE permission on the chosen local database. It creates regular tables in a unique test schema, copies only facility IDs, verifies parallel writes, reconnects, rollback and stale-write rejection, and drops its own schema by default. It does not modify original hospital tables. The previous verified run cleaned up successfully and its temporary database permission was revoked. Do not grant new permissions or run migrations on a shared database without explicit administrator approval.

```powershell
& $ml -m backend.h2_postgres_verify --clock 2026-12-05T10:42:00+02:00
```

Use this only with authorized local test configuration. `--keep` retains a verification schema and is not needed for the standard test. The migration and `--persist` are available for explicitly authorized deployment into a chosen database; the standalone in-memory scheduler and review lab do not call that store. The separate scheduled persistence replay below does.

### R08 / R10 partner contract verification (Phase 2)

```powershell
& $ml -m backend.h2_partner_local --source csv --clock 2026-12-05T10:43:00+02:00 --demo-services
& $ml -m backend.h2_partner_local --source db --clock 2026-12-05T10:43:00+02:00 --demo-services
& $ml -m backend.h2_partner_local --source csv --clock 2026-12-05T10:52:00+02:00 --demo-services
```

Contract compliance update: R10 requires a strictly positive observation window. At 10:42 the zero-duration report is suppressed; use the explicit 10:43 replay clock while evidence remains current. Optional R08 asset_id is validated and retained in the envelope identity, not used to infer aggregate facility supply.

Historical pre-fix verification: both fresh inputs produced 10 R08 `healthcare.critical_load.summary` events (525 kW total critical demand) for E1 and one R10 `healthcare.capacity.summary` event (388 observed general beds for HOSPITALS-DEMO) for ED1. R10 reports aggregate observed capacity, not admission eligibility. At expiry all 11 messages were suppressed. The envelopes are validated through the existing Hub adapter; no network send or database write occurs. Optional `--output` writes a new local JSON file without overwriting an existing file. R08 incoming `energy.supply.status` is handled by the existing energy monitor. Critical demand evidence comes from the dated synthetic critical-load fixture, not live electrical readings. Joint Phase 2 delivery is not established by these previews.

### Scheduled persistence with independent consumer reads

```powershell
& $ml -m pytest tests/test_h2_persisted_local.py -q
& $ml -m backend.h2_persisted_local --forecast-dir $f --anomaly-dir $a
```

The second command requires an authorized local PostgreSQL test database and permission to create an isolated schema, as with the earlier verifier. An administrator may temporarily grant that permission on the local test DB and revoke it after completion or failure. Do not change shared DB permissions. The replay reads synthetic sources once, commits each evaluation batch before reporting success, and tests independent connections using `read_current(engine, facility_ids)` from `backend.h2_persisted_local.py`. The reader checks snapshot identities and rejects missing requested facilities. Consumers must still validate freshness at their decision clock.

Observed run: 10 initial snapshots, one new version after R08 power event, no version for duplicate, and 10 new versions at expiry (21 history rows total). 110 periodic checks and 10 periodic notification intents. Actual H3 candidate selection went from 1 to 0; the H5 shared fixture gate went from PASS to BLOCKED. Isolated schema removed and temporary CREATE permission revoked. The shared DB migration and actual workflow wiring are not installed by this test. This is a bounded replay, not a service that continuously refreshes data or resumes after restart.

## 5. Model evaluation (observed local Windows run)

The history contains 21,600 hourly synthetic rows from 10 facilities. The forecast predicts the next observed hour using only current and prior observations; train/validation/test are chronologically separated (12,810 / 4,260 / 4,270 eligible examples). Model selection is based on validation MAE. The final test is held out. The candidate called `gradient_boosting` uses scikit-learn **HistGradientBoostingRegressor**.

| Model | Validation MAE | Test MAE | Test RMSE |
|---|---:|---:|---:|
| Last value | 0.019652 | 0.019549 | 0.025130 |
| Seasonal 24h | 0.033874 | 0.031819 | 0.042151 |
| Random Forest | 0.012495 | 0.012903 | 0.016713 |
| Histogram Gradient Boosting (selected) | 0.012268 | 0.012515 | 0.016250 |

Errors are occupancy fractions; multiply by 100 for percentage points. Selected model test MAE is 1.2515 percentage points, approximately 35.98% lower than last value. Historical forecast issue time: 2026-12-05T08:00:00+00:00. The two synthetic streams (history and current resource evidence) may differ; model output never replaces confirmed resources.

Isolation Forest partitions: 12,920 / 4,310 / 4,310; validation 99th-percentile threshold 0.612214. On the unmodified validation and test sets, 44/4,310 (1.02%) and 42/4,310 (0.97%) were flagged, respectively. On injected severe challenges, 90/90 abrupt surges, 90/90 abrupt drops and 90/90 high-turnover hours were flagged. Unmodified history is unlabeled; its flag rate is not a false-positive rate. Detection of 270/270 severe synthetic challenges is not a general accuracy estimate.

## 6. Risk and adaptive policy

Risk score weights (maximum points): capacity 30, forecast 30, anomaly 20, power 20. Unavailable readiness has a minimum score of 90; uncertain or missing current evidence has a minimum of 60; predicted occupancy >=95% has a minimum of 60; a flagged anomaly has a minimum of 30. Low risk with missing ML evidence can be indeterminate. Scores are engineering rules, not calibrated medical probabilities.

| Risk level | Score | Nominal interval |
|---|---|---|
| Low | 0–29 | 300 s |
| Indeterminate | Missing model evidence with otherwise low risk | 120 s |
| Elevated | 30–59 | 120 s |
| High | 60–79 | 60 s |
| Critical | 80–100 | 30 s |

Earlier evidence expiry can shorten the interval. An accepted energy event triggers immediate reassessment. Repeated unchanged evidence does not duplicate intents or snapshot versions. Risk-only changes may generate intents without changing confirmed snapshot version. Intents are not delivered messages.

## 7. Verification evidence (user's local run)

| Check | Observed result |
|---|---|
| Full repository Python regression | **702 passed in 25.84s**, no failures/skips/warnings reported (previous baseline 669 passed in 23.83s) |
| Scheduler/stress targeted tests | 20 passed in 2.23s (also 1.97s on another run) |
| H3 LangGraph integration | 7 passed in 0.85s after installing dependency |
| Storage/verifier targeted tests | 20 passed in 0.74s |
| PostgreSQL | 4 concurrent writers; 10 initial + 10 new rows; reconnection, rollback and stale-write rejection passed; schema cleaned |
| Manual review UI | 5/5 states verified |
| Automatic scheduler | 10 facilities, 110 periodic checks, 11 local intents; completed at 10:53 simulated time |
| Partner contract tests | 22 passed in 1.16s; CSV and PostgreSQL totals matched; 11/11 expired messages suppressed |
| Scheduled persistence | Actual PostgreSQL isolated replay passed; 21 history rows; 110 checks; 10 periodic intents; independent consumer reads; schema removed and CREATE revoked |

| Synthetic facilities | Checks | Intents | Init ms | Median tick ms | Max tick ms |
|---:|---:|---:|---:|---:|---:|
| 10 | 110 | 11 | 7.790 | 13.723 | 15.997 |
| 100 | 1028 | 101 | 89.519 | 122.164 | 160.896 |
| 500 | 5108 | 501 | 351.807 | 710.651 | 763.063 |

The reported p95 equals max with 11 samples; it is not a robust tail estimate. The accelerated scheduler showed some approximately 75-second simulated intervals rather than nominal 60 seconds; expiry still processed at 10:52 in the observed replay. No production SLA or medical accuracy is established.

Re-run tests without filters for regression; optionally collect just H2 files separately:

```powershell
$tests = (Get-ChildItem tests/test_h2*.py).FullName
& $ml -m pytest $tests -q -rs
& $ml -m pytest -q -rs
```

## 8. Completion against the team guide and remaining integration

Reference: Healthcare Developer Implementation Guide, pp. 5–6; Healthcare Unified Team Guide Rev 3.1, p. 34; Healthcare Integration v3 Team Detailed Guide, sections 3 and 11–12. The guide defines the H2 monitor interface, explicit resource/service/power evidence, versioned snapshots and independent monitoring, notification of changes and R08/R10 exchanges. Forecasting is optional. R08/R10 are Phase 2 partner exchanges; database persistence integration is coordinated with the team.

| Scope | Local evidence / remaining boundary |
|---|---|
| Readiness, evidence, power, resource monitoring | Implemented and tested with synthetic fixtures and fixed clock |
| Independent scheduling and persisted snapshots | Tested jointly in isolated PostgreSQL replay; shared deployment not performed |
| H3/H5 consumers | Actual H3 candidate selection reads committed snapshots; H5 shared fixture gate only; actual H5 workflow and notification delivery remain unverified |
| R08 and R10 | Inbound energy replay and outbound contract previews tested; partner delivery/joint acceptance remains for Phase 2 |
| Optional intelligence | Hour-ahead forecasting, anomaly detection, advisory risk and adaptive intervals implemented and locally tested |

Local implementation and verification are complete for the agreed scope; no additional ML methods are required by these guides. This is not a claim that the entire multi-agent system or Phase 2 integration has passed acceptance.

- No live service that continuously refreshes sources/ML, consumes live partner events and delivers durable notifications. The bounded scheduler and store have been tested together in isolation, not deployed to the shared workflow.
- No durable alert deduplication across restarts, outbox delivery, live H5 test, or clinical accuracy proof. The coordinator must connect real consumers and authorize shared DB migration and partner tests.
- The 702-pass result is the user's observed local uncommitted worktree run, not a submitted commit or CI run. This document records observed results and inspected local implementation archives; it is not an independent audit of the user's current filesystem.

## 9. Local source-control boundary

Current work is local on `agent/h2-monitoring`. The reported status shows additive H2 files only; tracked-file diff is empty. New untracked files are not included in `git diff --stat`. Review status and ignored secrets before any future staging or publishing:

```powershell
git branch --show-current
git status --short
git diff --stat
git check-ignore backend/.env
```

No push, PR or merge is required for this local verification. Preserve original source tables, team files and other worktrees. Publication and integration into the shared project are separate user-authorized steps.
