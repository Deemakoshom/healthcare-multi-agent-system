# Healthcare Hub inbound webhook

## What it does

`POST /v1/webhook` accepts only synthetic Integration v3 events addressed to Healthcare and present in the current catalog: verified emergency incidents (R11 → H1), road closed/reopened events (R01 → H4), and energy supply status (R08 → H2). It validates the envelope and contract payload, then commits the full envelope to `public.hub_inbox_messages`. An exact replay of the same message ID/content is acknowledged idempotently; a reused ID with changed content returns HTTP 409.

The HTTP 200 response means **durably received**. It does not wait for or invoke agents. An operator can explicitly process a stored emergency incident through `POST /hub/inbox/{message_id}/process`; that runs the existing H1–H5 graph, saves its result in `healthcare_scenario_runs`, and marks the inbox event processed in the same PostgreSQL transaction. Exact repeat process requests return the prior run instead of creating another one. A processing error leaves the event at `received` so it can be retried. Other inbound event types remain stored but are not processed by this first workflow. All accepted messages must have `simulated: true` under the supplied demo baseline.

The v3 emergency event does not carry hospital capacity or route evidence. For this review-only bridge, H2 and H4 use the project's existing explicitly synthetic local fixtures. The response and audit record therefore remain synthetic evidence, not a live hospital/transport assessment. H5 still requires human approval; processing does not approve, reserve, or dispatch.

## Setup

1. Run `migrations/005_hub_inbox.sql` as a PostgreSQL owner/admin after the database is configured. It creates/upgrades the inbox and grants `healthcare_app` schema usage plus SELECT/INSERT/UPDATE on this table.
2. Generate two different keys in PowerShell, one for Hub delivery and one for local operator processing:

   ```powershell
   $deliveryKey = py -c "import secrets; print(secrets.token_urlsafe(32))"
   $processKey = py -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

3. Put the values in `backend/.env` as `INTEGRATION_HUB_INBOUND_TOKEN=<delivery key>` and `INTEGRATION_HUB_PROCESS_TOKEN=<operator key>`. The operator key must differ from the delivery key. Keep that file private and out of Git. Give only the delivery value to an authorized Integration Hub administrator through an approved secret-sharing channel. The external Hub must send it as `X-Hub-Delivery-Key`.
4. Start the main API (the standalone scenario API on port 8002 does not mount this route):

   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
   ```

5. Check `GET http://127.0.0.1:8000/hub/status`; `inbound_webhook_enabled` and `inbox_processing_enabled` should both be `true`. Hosted delivery requires HTTPS and firewall/routing access from the Hub.

## Local smoke example

Replace `$deliveryKey` with the local secret and send a contract-valid synthetic event to the local API. For testing, use a new UUIDv4 for each new message; resend the exact same JSON to verify idempotency.

```powershell
$deliveryKey = "YOUR_LOCAL_INBOUND_TOKEN"
$body = @{
  schema_version = "3.0"
  message_id = "0c1f806e-a0d2-46bf-97e8-3206a1f2fe31"
  correlation_id = "12048f9d-3746-4c3d-b9b8-b2cd85f7f253"
  message_type = "event"
  source_module = "emergency"
  source_agent_id = "emergency.crisis-coordination"
  target_module = "healthcare"
  relationship_id = "R11"
  event_type = "emergency.incident.verified"
  incident_id = "INC-20261205-0001"
  timestamp = "2026-12-05T10:42:00+02:00"
  simulated = $true
  scenario_id = "SCN-hub-demo-01"
  location = @{ lat = 31.95; lon = 35.91 }
  payload = @{
    category = "medical_emergency"
    observed_at = "2026-12-05T10:42:00+02:00"
    source_kind = "synthetic_professional_assessment"
    reliability = 1.0
    patient_count = 2
    critical_count = 1
    care_needs = @("emergency_department", "icu_bed")
  }
} | ConvertTo-Json -Depth 8

Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8000/v1/webhook" `
  -Headers @{ "X-Hub-Delivery-Key" = $deliveryKey } `
  -ContentType "application/json" `
  -Body $body
```

Expected first response: `received: true`, `duplicate: false`, `status: received`, `processed: false`. Exact replay returns `duplicate: true`. Verify the row in pgAdmin:

```sql
SELECT message_id, contract_key, status, simulated, received_at
FROM public.hub_inbox_messages
ORDER BY received_at DESC;
```

## Explicitly process a stored emergency event

Processing is a separate operator action. Read the `message_id` from the successful webhook response and call the main API with the other key configured in `INTEGRATION_HUB_PROCESS_TOKEN`:

```powershell
$processKey = "YOUR_LOCAL_PROCESS_TOKEN"
$messageId = "MESSAGE_ID_FROM_RECEIVE_RESPONSE"
Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8000/hub/inbox/$messageId/process" `
  -Headers @{ Authorization = "Bearer $processKey" }
```

For the included synthetic incident shape, the result should reach H5 and return `outcome: awaiting_approval`; H5 is not auto-approved. The response includes a saved `run_id` and the participating agents. Calling the process endpoint again for that message returns the existing run with `duplicate: true`. Inspect `hub_inbox_messages.status` and `processed_run_id`, then the linked row in `healthcare_scenario_runs`.

## Integration handoff limits

The supplied integration pack describes the webhook contract and separate scoped delivery key, but the Hub URL, real key, enabled R-ID register, recipient registration, and partner acceptance are not supplied. Therefore local authenticated receipt can be demonstrated after migration and secret configuration; an actual Hub-to-module exchange cannot be claimed yet. Confirm the delivery-key header, hosted HTTPS callback URL, retries/timeouts, enabled R01/R08/R11 relationships, and recipient/agent IDs with the Integration Hub team before requesting a live test. Do not enable live traffic or use real patient data.
