# Synthetic pilot evaluation

Run `python scripts/evaluate.py` from the repo root to generate a **modelled** counterfactual report. It compares actual local pipeline timings with a clearly labelled hypothetical manual-hand-off assumption. It does not report a measured human control group or real financial ROI.

## Instrumentation

- Intake latency, first synthetic action latency, total pipeline time and specialist fallback count.
- Number of reversible internal effects committed, tier-2 actions pending and unauthorized actions attempted.
- Correctly flagged synthetic orders and held synthetic units for the known seeded fault.
- Number of plan changes when the three-event cascade is replayed.
- Critical field extraction accuracy: to be measured on Gemini with adjudicated labelled transcripts/audio; currently no real audio benchmark.
- LLM versus deterministic rule agreement: only measurable when Gemini is enabled; do not claim a score without a completed evaluation.

Corpus: `samples/code_mixed_utterances.json` contains 45 *text examples* across English, Telugu-English and Hindi-English. These are **not recorded audio** and cannot establish background-noise resilience. Record actual store sound, assess consent, anonymize and manually label samples before claiming a noisy-speech performance result.

Acceptance gates: all existing 33 tests plus new tests pass; no Tier 2 actions without supervisor; zero Tier 3 execution; stale approvals rejected; six specialist timeouts fall back deterministically; all external integrations OFF in automated tests. Runtime savings and error reduction must be demonstrated against an observed manual benchmark before inclusion as achieved results.
