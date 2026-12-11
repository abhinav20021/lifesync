# LifeSync Ops — Frontline Store Coordination MVP

**One disruption. Every dependency.** A single-store, test-data MVP for the *Build with Google Gemini* prototype phase.

This is not a chatbot that blindly opens tickets. Workers report refrigeration faults, staffing gaps, supplier delays, peak demand, stock discrepancies, route delays, power outages, quality complaints, or safety hazards through voice (Gemini Live) or typed input. The backend checks known store context, recomputes shared dependencies, and proposes actions. Supervisor approval is mandatory for each side effect. All results are marked as simulation or verified external API results.

## Vision: event-to-action coordination

StorePulse Ops is not a ticketing tool. When a frontline worker or connected system reports a store event, it identifies affected work across inventory, fulfilment, staffing, suppliers, quality, and dispatch; applies policy-approved internal changes; and routes consequential changes to supervisors. The interface calls this **Event-to-Action AI**, rather than "Incident Command".

**Implemented:** nine disruption/exception event types, internal task and stock-state changes in the synthetic demo store, plan revisions, Gemini voice intake when configured, and approval-gated actions. No real retailer integrations are enabled by default.

**Next routine operating events to implement (not yet supported):**
1. Short or damaged inbound shipment -> receiving variance, stock verification, replenishment and order-risk review.
2. Pick-face stockout -> bin recount, reserve-stock lookup, order exceptions and any approved substitution.
3. Packed order waiting for rider -> dispatch exception, rider capacity check, escalation and customer-message draft (approval only).
4. Near-expiry or failed quality batch -> traceable isolation and qualified-person review; never auto-release or dispose.
5. Shift opening/closing and missed handover -> unresolved-work carry-over, assignment confirmation, dated follow-ups.

The day-to-day dark-store workflow behind these additions is receiving/put-away -> pick/pack -> rider handoff -> reconciliation and shift handover. Sources for product-domain grounding (not integrations or endorsements): [Business Standard dark-store visit](https://www.business-standard.com/companies/start-ups/inside-a-dark-store-the-unseen-hands-that-make-10-min-q-commerce-tick-125080601602_1.html), [dark-store operations field study](https://www.ijert.org/an-analytical-study-on-dark-store-operations-inventory-management-and-order-fulfilment-at-blinkit-ijertconv14is120001).

## Agentic upgrade: actual current behavior

The primary `/api/agents/intake` route accepts one validated report, starts six concurrent specialist analyses (rules by default; Gemini structured outputs optionally), records a trace, generates a versioned plan and automatically commits **reversible internal synthetic actions**. The UI now calls this route. Only external or consequential Tier-2 proposals require supervisor approval; Tier-3 actions never execute. `/api/events` remains available for backwards-compatible manual approvals.

Features currently implemented and locally tested: durable trace history + SSE, timeout/rules fallback, tiered guardian, short undo of the newest internal actions, context diff and agent visualization, predictive synthetic monitoring alert, HMAC webhook, shift briefing, auditable synthetic incident PDF and inter-store/customer-message proposals (not real transfers or customer contacts).

### Reality check

| Implemented and tested | Integrated, not validated live | Not yet built |
| --- | --- | --- |
| Six parallel read-only specialist agents, deterministic commander and policy checks | Gemini Live regional-language noisy speech | Enterprise Postgres + Alembic and identity-aware RBAC |
| Pydantic intake and action validation, timeouts, fallbacks, SSE trace | Optional Gemini specialist/critic analysis | Distributed event bus and production SLA scheduler |
| Tier-0 local auto actions; Tier-2 supervisor approvals; Tier-3 denial | Gemini vision extraction (requires model credentials) | Actual POS, rider, supplier and multi-store provider integrations |
| Synthetic store changes, reversible short undo, plan diff and safety tests | ServiceNow/Google Chat/Twilio adapters, OFF by default | Food-safety certification or automated stock release |
| Report PDF, synthetic telemetry, HMAC webhook, shift summary | Real code-switching field accuracy/noise results | Measured financial ROI or validated manual baseline |

### Quick demo

Speak "Anna, CHILL-01 lo cooling ledu, temperature 12 degrees" with Gemini configured or select the cooling-fault example and press **Report and coordinate automatically**. Internal reversible holds/reviews run immediately and the trace shows six specialist analyses. The technician call remains pending authorization. Then report a picker absence and the supplier's three-hour delay to watch the shared plan re-evaluate. See `docs/DEMO.md` and `docs/ARCHITECTURE.md`.

**Safety note:** Predicted monitoring-alert time is **not** time-to-food-unsafety. No external calls or customer messages are made in default staging mode. This is a synthetic training store, not a production system.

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

Open **http://127.0.0.1:8000**. Choose from nine sample event types and report them to run safe internal actions. External and consequential actions still require the supervisor token. When external integrations are disabled, no calls/messages are made. External actions are explicitly labeled `SIMULATION` or `WORKFLOW_ONLY`, while approved actions also commit verifiable changes to the **synthetic store database** (inspection holds, order flags, tasks, internal inbox, ETA reports and work orders). This is not a real POS or third-party integration.

For a real Gemini voice test, use `localhost` or HTTPS to allow the microphone. Set `GEMINI_API_KEY` (or use Google Cloud credentials as below), click **Start live voice**, and describe, for example:

> CHILL-01 lo cooling ledu. Temperature 12 degrees undi.

The voice model submits structured intake; only the deterministic guardian can run safe internal synthetic actions. It **cannot execute an external action**. No real regional/noisy-speech test has been completed. Gemini Live model defaults to `gemini-3.8-live`, text model to `gemini-3.8-flash`; adjust model IDs if your account requires a different available version. The Live SDK requires a network connection and API access, neither of which is tested by local unit tests.

**Google Cloud credit path:** Run `gcloud auth application-default login`, and set `GOOGLE_GENAI_USE_VERTEXAI=true`, `GOOGLE_CLOUD_PROJECT=<your project>`, and `GOOGLE_CLOUD_LOCATION=us-central1` in `.env`. Enable the Gemini model API in the billed Cloud project. Use **either** the key path or Cloud authentication path; platform model availability may vary by region. The SDK supports Live API through `genai.Client(vertexai=True, project=..., location=...)`.

## MVP demo sequence — interrelated events and visible consequences

1. **Cooling failure**: record `Cooling fault` and approve the inspection hold. Watch `200 units held` appear on the live store twin (synthetic dairy inventory). Approve the order review to see affected synthetic orders flagged, without cancelling any.
2. **Staff shortage**: record `Staff no-show`. Observe a new plan version and overlap with cooling fault. Approve coverage review: available pickers change from 3 to 2 and a staffing task appears.
3. **Supplier delay**: record `Inbound delay`. Approve reported ETA review to see +180 minutes appear against supplier DAIRY-07; this is a report, not a supplier-verified time. Review the compound continuity case.
4. **Other scenarios**: inject stock mismatch (cycle count and flagged orders), demand surge (capacity task), courier delay (dispatch task), power outage (facilities task), quality complaint (quality review), and safety hazard (site inspection).
5. **Recovery**: mark an event resolved (supervisor only); the plan changes without silently reversing completed inspection holds. Use `Reset test store` to begin a clean demonstration.

## APIs and what they really do

| Capability | Status |
|---|---|
| Realtime speech, interruptions, multilingual voice | Gemini Live bridge implemented; requires Google credentials and manual integration test |
| Typed language event extraction | Gemini JSON schema; requires credentials |
| Store, assets, suppliers, workers, orders | Real persisted updates in a **clearly labeled synthetic store twin** (not connected to a real retailer) |
| Dependency planner, versioned plan, audit, approvals | Tested locally, fully implemented |
| ServiceNow incident creation | Real Table API adapter gated by credentials and explicit `ENABLE_EXTERNAL_ACTIONS=true` |
| Google Chat notifications | Real incoming webhook adapter, one-way, requires Workspace Chat space webhook |
| Technician calls | Twilio optional; must have number allowlist, HTTPS callbacks and recipient agreement; keypad confirmation |
| Synthetic inventory holds, order review flags, ETA reports, staffing tasks, work orders | **Committed to the sandbox database** after supervisor authorization; real POS and workforce management are NOT modified |
| Real stock disposal/transfer, technician dispatch, order cancellation, refunds | **Not automated**; requires site checks, permissions and actual enterprise connectors |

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

`store.py` — SQLite event ledger, action versioning, audit and reset

`operations.py` — persistent sandbox store twin, approved effects and transaction log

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

## Demo honesty and staging limitations

- The **live store twin is a real transactional SQLite simulation**. When an action is approved, the database is updated and subsequent API requests display its new state. No hidden predetermined result cards are used.
- External service integrations only run after the relevant credentials, allowlists and `ENABLE_EXTERNAL_ACTIONS=true` are set. An internal message is labeled **LOCAL ONLY** until an external API confirms delivery.
- Gemini Live is a real bridge but needs configured Google Cloud/model credentials. Seeded examples are rule-based, not falsely represented as speech interpretation.
- Render free-tier storage at `/tmp` is ephemeral; data may reset after restarts or redeploys. Pilot state is shared within the password-protected staging instance.
- `GET /api/state` includes `operations` (inventory, orders, staff, ETAs, notifications, work orders, effects) and action version; `POST /api/demo/reset` is supervisor-protected and disabled if real external actions are on.
- Use the new `tests/test_operations_live.py` regression tests to prove that every safe action creates a persisted effect, while stale/unauthorized actions cannot mutate state.
