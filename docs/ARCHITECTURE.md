# LifeSync Ops — Realtime agent architecture

**Scope:** single synthetic grocery/dark-store pilot. Voice/vision integrations need credentials and live testing.

## Prior art (design inspiration, not affiliations)

- AIOps correlation groups repeated signals into incident contexts, rather than independent tickets.
- Supply-chain control towers link inventory, supplier ETAs, orders, and facilities.
- Airline disruption recovery continuously revises dependent operational plans.
- Cold-chain incident logging records evidence, holds, review decisions and responsible staff; this prototype is **not** a HACCP-compliance or food-safety evaluation system.
- Voice assistants for deskless workers motivate code-switched and noisy-audio evaluation.

## Data flow

```mermaid
flowchart TB
    I[Gemini Live / typed / image / signed webhook / synthetic telemetry] --> V[Validated Pydantic event]
    V --> B[(Persistent event ledger + trace bus)]
    B --> C[Context agent — read-only store twin]
    C --> A1[Cold chain & inventory]
    C --> A2[Orders]
    C --> A3[Workforce]
    C --> A4[Supplier]
    C --> A5[Dispatch]
    C --> A6[Safety]
    A1 & A2 & A3 & A4 & A5 & A6 --> IC[Incident commander — deterministic plan / diff]
    IC --> CR[Optional Gemini critic / rules fallback]
    CR --> PG{Policy Guardian — deterministic}
    PG -->|Tier 0/1| S[Local reversible sandbox effects]
    PG -->|Tier 2| H[Supervisor approval / external integration disabled by default]
    PG -->|Tier 3| X[Human-only decision]
    S & H & X --> T[Trace / SSE / audit / follow-up]
```

`AgentOrchestrator.process()` runs six read-only specialists using `asyncio.gather`; each has a timeout, strict Pydantic finding and deterministic fallback. The store revision invalidates stale proposals, and side effects are idempotent on action ID. Plan diffs expose added/removed/changed action keys. The Critic may conservatively pause automations but **cannot authorize** them; the deterministic guardian always decides the permitted tier.

The browser uses SSE `/api/agents/stream` and reads durable trace events after refresh. Runtime is a single process in this staging pilot; a multi-instance deployment needs a broker (e.g. Redis Streams) and transactional outbox. Gemini Live microphone traffic is relayed by the authenticated FastAPI server; browser never receives a Gemini API key.

## Real versus synthetic

- `OperationalWorld` is a transactionally persisted synthetic store; its holds, tasks, and reviews are genuine database changes but not retailer POS changes.
- Twilio, ServiceNow and Google Chat adapters are feature-flagged and disabled in staging by default. No fake delivery confirmations.
- Multi-store data is reported, **unverified** surplus in a synthetic nearby hub. Transfer is proposal-only.
- Early warning predicts a **monitoring threshold crossing**, not a safe remaining food-storage time.
- Gemini-generated analysis is optional (`AGENTS_USE_GEMINI`); the default six specialists use deterministic rules and expose their `source` in the trace.

## Remaining integration and scale gaps

Postgres/Alembic, real enterprise SSO/RBAC and tenancy, distributed broker, scheduled SLA workers, production food-safety procedures, actual staff/dispatch systems, and verified noisy multilingual audio benchmarks are not yet implemented.
