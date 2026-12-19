# Healthcare Integration Hub setup

The adapter supports Hub v3.0 envelope and payload validation, authenticated Hub API calls, and cursor-based polling. Local sending remains disabled by default. No registration, send, or poll occurs automatically when the API starts.

## Configure

Use `INTEGRATION_HUB.env.example` as a template, then set the variables in the application process, container, or deployment secret manager. The adapter reads process environment variables; it does not load `.env` files itself.

- `INTEGRATION_HUB_URL`: management-provided Hub base URL. Production URLs must use HTTPS.
- `INTEGRATION_HUB_API_KEY`: the Hub key issued to the Healthcare team.
- `INTEGRATION_HUB_RELATIONSHIPS`: only the Healthcare R-IDs enabled for the team.
- `INTEGRATION_HUB_CONTROL_TOKEN`: a separate secret protecting this application's Hub operation endpoints.
- `INTEGRATION_HUB_SEND_ENABLED`: leave `false` until management and partner teams confirm the endpoint, scopes and payloads.

Never commit real keys or control tokens. The example URL and empty credentials are placeholders; they do not connect to a Hub.

## Local API operations

- `GET /hub/status` reports whether settings are present. `hub_connected` stays false and `connection_state` is `not_probed`; the endpoint does not make a network request.
- `POST /hub/validate` checks a message locally and never sends it.
- `POST /hub/replay` replays the local expected trace and never sends it.
- `POST /hub/register` and `POST /hub/send` make explicit outbound calls only when `INTEGRATION_HUB_SEND_ENABLED=true`, settings are present, and the caller supplies `Authorization: Bearer <INTEGRATION_HUB_CONTROL_TOKEN>`.
- `GET /hub/poll?cursor=...` makes an explicit authenticated Hub poll. It returns `next_cursor`; the Coordinator must persist the cursor only after durable processing and must deduplicate messages.

The adapter validates R-ID, direction, agent identity, UUIDs, envelope fields and catalog payload schema. The Hub API key authenticates outbound calls. Local schema validation alone is not cryptographic proof of an inbound sender; process inbound messages from the authenticated Hub client, then pass the validated item to the owning agent.

## Healthcare workflow and R12 boundary

The LangGraph flow and current Hub client tests use synthetic fixtures or mock HTTP transport. They do not prove live Hub connectivity. Management must provide the Hub URL/key and confirm the enabled R-IDs, and partner teams must verify request, ACK, result and failure handling before a live integration claim.

The current R12 completed payload uses `collection_state: simulated_scheduled`. H5 verifies that the scheduling task completed; this is not proof of physical waste collection. A physical-collection state requires a Hub contract and payload-schema update agreed with the Waste team.
