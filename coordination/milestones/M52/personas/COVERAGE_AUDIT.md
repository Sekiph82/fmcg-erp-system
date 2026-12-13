# Persona matrix coverage audit (2026-12-13, after the R23-18 forced run at b87180e5)

Source: `node frontend/e2e/persona-matrix.mjs --audit` (no --prune); machine-readable twin `../gate/actions/COVERAGE_AUDIT.json`.
Forced run evidence: `../gate/evidence_20261212/persona_forced/README.md`.

| | cells |
|---|---|
| applicable | 70494 |
| with a result | 70494 |
| without a result | 0 |
| orphan result keys | 0 |
| PASS | 70494 |
| ACTION_VISIBLE_ONLY | 0 |
| BLOCKED | 0 |
| FAIL | 0 |

Older audits (2026-11-30, f7a6743: 64242 applicable, 3204 BLOCKED, 552 ACTION_VISIBLE_ONLY) are in git history and
`../gate/rerun_personas_f7a6743/`.
