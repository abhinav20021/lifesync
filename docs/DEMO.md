# Two-minute judge walkthrough (synthetic test store)

**Before starting:** sign into the staging app; keep `ENABLE_EXTERNAL_ACTIONS=false`. The supervisor token is only needed for tier-2 approvals. For real voice, configure Gemini and test a microphone. Otherwise use the typed event form.

**0–20s — Report a fault.** Speak "Anna, CHILL-01 lo cooling ledu, temperature 12 degrees" in Telugu-English, or load Cooling Fault. Submit once. Show six specialist traces running in parallel, and the incident commander plan. Highlight the absence of blocking confirmation for reversible internal operations.

**20–45s — Show real synthetic state changes.** Inspection holds affect 140 milk + 60 curd units; affected orders are flagged; work orders open. Distinguish local DB changes from real retailer actions. Technician calls remain Tier 2.

**45–80s — Cascade.** Report a picker absence, followed by supplier DAIRY-07 being 180 minutes late. Show the dependency graph, plan v1/v2/v3 diff, added continuity case and inter-store transfer **proposal only**. Explain supplier ETA is unconfirmed.

**80–100s — Safety gate.** Attempt to approve the stale earlier action; observe it fails. Show a supervisor-gated external contact still pending and impossible to auto-execute. If time permits demonstrate short undo immediately after a fresh intake.

**100–120s — Monitoring and handover.** Simulate +0.1°C/min from 5.5°C toward an 8°C alert: forecast predicts monitoring threshold crossing in 25 minutes (**not milk safety**). Generate shift handover and synthetic audit PDF. Close with the measurable test plan, not invented impact claims.

## Controls

- Reset: only after supervisor token; disabled if external integrations are live.
- Trace: six concurrent specialists with explicit `rules`, `gemini`, or `rules_fallback` source.
- `GET /healthz`, `GET /readyz` confirm app readiness.
