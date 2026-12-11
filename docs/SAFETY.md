# Policy and approval tiers

The model **never executes a tool that changes external state**. Every model output is untrusted input. The deterministic `PolicyGuardian` validates the action kind, referenced entities and numerical bounds before the backend acts.

| Tier | Behavior | Examples |
| --- | --- | --- |
| 0 | Automatically commit reversible internal **sandbox** actions; audit | Create synthetic work order, digital inspection hold, order review flag, internal notification |
| 1 | Automatically open reversible internal priority/coverage tasks with visible short undo | Internal picking-priority review; no real roster or promise updates |
| 2 | Require supervisor token and a current plan version | Technician phone call, customer message, supplier contact, proposed inter-store transfer, external ServiceNow/Chat |
| 3 | Never autonomous, never supported by the action engine | Stock disposal, declaring food safe/unsafe, refunds, cancellations, override of safety process |

The typed-event endpoint and Gemini function tool cannot authorize external actions. `reserve_system` only accepts tier-0/1 allowed kinds, rejects stale versions, and marks each action executed once. The `ops_effects` ledger retains the before-state for reversible actions. An operator can undo one most-recent agent run within five seconds (10 seconds for tier-1 effects individually), as long as **no later run mutated the ledger**. If this precondition is not met, undo stops rather than overwriting other changes. Already approved external actions are never automatically undone or recalled.

Food-safety warnings: an observation of 12°C is not a verdict about product safety. Synthetic telemetry predicts only a configured *monitoring-alert crossing*. Only authorized personnel following site SOP/HACCP procedures can inspect, release, transfer or dispose of stock. The incident PDF is an internal synthetic evidence record, never a regulatory compliance certificate.

Public staging uses an access password, signed HTTP-only session cookie, supervisor token and server-side secrets; it is **not** enterprise SSO. Synthetic-only records until proper authorization, privacy, tenancy, consent, rate limiting and auditable identity are integrated.
