# Persisting healthcare scenario review runs

The scenario API writes each synthetic run to PostgreSQL table
`public.healthcare_scenario_runs`. The row contains the submitted inputs,
participating agent actions, workflow result, decision/reason, simulated flag,
external-sending flag, and timestamps. An H5 reviewer approval updates the
same pending row using its `run_id`; it does not create a second run. Resetting
the form does not delete saved history.

## Apply on Windows

From the repository root, first configure `backend/.env` from
`backend/.env.example` with the local PostgreSQL credentials. Keep `.env`
private and out of Git. Apply the migration with `psql`:

```powershell
psql -h 127.0.0.1 -p 5432 -U healthcare_app -d healthcare_db -f .\migrations\004_healthcare_scenario_runs.sql
```

Enter the database password when prompted. If `psql` is not installed, open
`migrations/004_healthcare_scenario_runs.sql` in pgAdmin's Query Tool, connect
to `healthcare_db`, and execute the script.

Install the standalone API dependencies and start it from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-scenario.txt
.\.venv\Scripts\python.exe -m uvicorn backend.scenario_api:app --host 127.0.0.1 --port 8002
```

`GET http://127.0.0.1:8002/health` must report `database: connected`.
`GET /scenarios/healthcare/runs?limit=10` shows recent saved records. A missing
database or unapplied migration causes the API to return HTTP 503 rather than
claiming a run was saved.

## H5 approval lifecycle

The first success run is saved as `awaiting_approval`. The UI sends that
record's `run_id` with the explicit approval action. The API verifies that the
row is still pending and that approval inputs match the original run, then
updates the same row to `success`. A second approval attempt is rejected.
Unavailable runs are saved as `unavailable`. All records are marked simulated;
no live Hub message, reservation, ambulance dispatch, or physical handover is
performed.
