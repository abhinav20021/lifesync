# LifeSync Ops — Frontline Store Coordination MVP

**One disruption. Every dependency.** A single-store, test-data MVP for the *Build with Google Gemini* prototype phase.

This is not a chatbot that blindly opens tickets. Workers report cold-chain faults, staff absences, or supplier delays through voice (Gemini Live) or typed input. The backend checks known store context, recomputes shared dependencies, and proposes actions. Supervisor approval is mandatory for each side effect. All results are marked as simulation or verified external API results.

## Run locally

Install `uv` (https://docs.astral.sh/uv/getting-started/installation/). Then:

```bash
cd lifesync_ops_mvp
cp .env.example .env
# Set SUPERVISOR_TOKEN to a freshly generated 32+ character random secret.
# Optionally set GEMINI_API_KEY for voice and typed natural-language event extraction.
uv sync --group dev
uv run uvicorn lifesync_ops.main:app --reload --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000**. Click three example events one by one, review the dependent action plan, and approve actions using the supervisor token in `.env`. When external integrations are disabled, no calls/messages are made. All actions are explicitly labeled `SIMULATION` or `WORKFLOW_ONLY`.

For a real Gemini voice test, use `localhost` or HTTPS to allow the microphone. Set `GEMINI_API_KEY` (or use Google Cloud credentials as below), click **Start live voice**, and describe, for example:

> CHILL-01 lo cooling ledu. Temperature 12 degrees undi.

Confirm the draft on-screen; the voice model **cannot execute any external action**. Gemini Live model defaults to `gemini-3.8-live`, text model to `gemini-3.8-flash`; adjust model IDs if your account requires a different available version. The Live SDK requires a network connection and API access, neither of which is tested by local unit tests.

**Google Cloud credit path:** Run `gcloud auth application-default login`, and set `GOOGLE_GENAI_USE_VERTEXAI=true`, `GOOGLE_CLOUD_PROJECT=<your project>`, and `GOOGLE_CLOUD_LOCATION=us-central1` in `.env`. Enable the Gemini model API in the billed Cloud project. Use **either** the key path or Cloud authentication path; platform model availability may vary by region. The SDK supports Live API through `genai.Client(vertexai=True, project=..., location=...)`.

## MVP demo sequence — interrelated events

1. **Cooling failure**: click `Cooling issue` then confirm. Observe proposals for maintenance ticket, inspection hold, technician contact and order review.
2. **Staff shortage**: click `Shift gap` then confirm. Observe a new plan version and *combined* risk that remediation is short-staffed. Earlier unapproved actions are `superseded`.
3. **Supplier delay**: click `Supplier delay` then confirm. Observe combined cold-chain + replenishment + staffing risk; agent proposes store-wide continuity review.
4. **Supervisor gate**: approve *one* action at a time; observe exact mode, timestamp and outcome.
5. **Recovery**: mark an event resolved (supervisor only); the plan changes without silently reversing completed actions.

## APIs and what they really do

| Capability | Status |
|---|---|
| Realtime speech, interruptions, multilingual voice | Gemini Live bridge implemented; requires Google credentials and manual integration test |
| Typed language event extraction | Gemini JSON schema; requires credentials |
| Store, assets, suppliers, workers, order count | Clearly-labeled synthetic fixtures (not an enterprise integration) |
| Dependency planner, versioned plan, audit, approvals | Tested locally, fully implemented |
| ServiceNow incident creation | Real Table API adapter gated by credentials and explicit `ENABLE_EXTERNAL_ACTIONS=true` |
| Google Chat notifications | Real incoming webhook adapter, one-way, requires Workspace Chat space webhook |
| Technician calls | Twilio optional; must have number allowlist, HTTPS callbacks and recipient agreement; keypad confirmation |
| Inventory/quarantine/disposal/real staff dispatch/order cancellation | **Not automated**. Actions create supervisor-review tasks only |

With real integrations use proper enterprise SSO/role assertions, secrets storage, event identity, TLS, RBAC, webhook verification, and idempotency/retry policies before deploying in a live store. This is deliberately a **localhost pilot** with a supervisor token, not production-grade identity management. Use only non-sensitive test data and authorized test recipients. Obtain consent and verify carrier compliance before placing calls.

## Live environment variables

`ENABLE_EXTERNAL_ACTIONS=true` enables **real API requests** only after an individual supervisor approval. Configure only the adapters you intend to use:

- ServiceNow: `SERVICENOW_URL`, `SERVICENOW_USER`, `SERVICENOW_PASSWORD`
- Google Chat: `GOOGLE_CHAT_WEBHOOK_URL` (incoming webhook; not capable of interactive approvals)
- Twilio: `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`, `TECHNICIAN_PHONE`, `CALL_ALLOWLIST`, `PUBLIC_HTTPS_BASE_URL`

Never publish `.env` or public callback secrets. Twilio calling to India has special carrier/identity requirements; test with an eligible destination and verified sender. Unknown or unconfigured adapters fail explicitly instead of silently succeeding in simulation when live mode is enabled.

## Tests

```bash
uv run pytest -q
```

The tests use local SQLite temp directories and a synthetic store, and assert stale-plan rejection, approval enforcement, idempotent reservations and cross-event planning. They do not validate Gemini model accuracy or telephony delivery. To substantiate ROI, time 20+ manual and LifeSync task completions, measure critical field extraction on annotated clean/noisy/code-switched speech, and report observed numbers only.

## Code structure

`engine.py` — typed events + deterministic cross-event plan

`store.py` — SQLite state, action versioning and audit

`voice.py` — Gemini Live speech bridge, **draft-only** tool

`integrations.py` — ServiceNow / Google Chat / allowlisted Twilio adapters

`main.py` — HTTP/WS endpoints, supervisor gate, verified Twilio callback

`static/` — one-page responsive UI and 16 kHz PCM microphone worklet

## Private staging deployment (Railway)

The root `Dockerfile` and `railway.json` allow deployment from a GitHub repository or Railway CLI. Deploy this **deployment-ready** edition, not the earlier localhost ZIP.

1. Put the repository on GitHub, create a Railway service from the repo, and generate a public HTTPS domain in **Settings → Networking**.
2. Add these environment variables through Railway **Variables** (never commit actual values):
   - `PUBLIC_DEPLOYMENT=true`
   - `APP_ACCESS_PASSWORD=<random 20+ char passphrase>`
   - `APP_SESSION_SECRET=<random 48+ char string>`
   - `SUPERVISOR_TOKEN=<different random 32+ char string>`
   - `ENABLE_EXTERNAL_ACTIONS=false` for the first staging release.
   - `DATABASE_PATH=/data/lifesync_ops.db` **only after** adding a Railway volume mounted at `/data` (otherwise omit and state will reset with deployments).
   - `GEMINI_API_KEY=<key>` to enable actual Live voice, otherwise seeded scenarios still work.
3. Railway builds the Dockerfile and starts Uvicorn on its injected `$PORT`; it checks `/healthz`. Open the generated HTTPS domain, sign in with `APP_ACCESS_PASSWORD`, and approve test actions individually using the *different* `SUPERVISOR_TOKEN`.
4. If later enabling ServiceNow, Chat or telephony, add only the relevant credentials, test recipients and allowlist. Keep external actions off until integration testing is complete.

**Security boundaries:** Staging login gates the UI, static assets, API routes and voice WebSocket. Twilio callback routes are publicly accessible *only* because requests require a verified provider signature. The `/healthz` endpoint reveals no state. This is a password-protected team demo, not enterprise SSO/RBAC, and must not be used with sensitive production data. HTTPS is required for the secure session cookie. Single-worker SQLite is deliberate for a small demo. A Railway volume is recommended if you want the state to survive redeploys.

For deployment from a workstation already logged into Railway CLI, run `railway init` then `railway up` in this folder, configure variables and networking as above. **This archive does not constitute a live deployment; check the service's public URL and health status after deployment.**
