# Taskbook: Refactor Multi-Pool Scoring Diagnostics

## Goal
Update `src/dispatch_gateway/router.py` to include per-deployment latency_s in score diagnostics and verify via unit tests.

## Done Criteria
`pytest -v tests/test_router.py` passes with exit 0 and JSON output from `agent-ratchet route --kind audit --needs independent --json` includes `latency_s`.

## Output
Updated `src/dispatch_gateway/router.py` + passing test log.

## Boundaries
Kind=`code`, Pool=`remote`. Scope strictly to routing diagnostics; do not touch ledger or production configs.

## Domain Pack (Code Execution Pack)
- Markers: `PACK:code | verification`
- Recommended Pool: `remote / worktree`
- Needs: `remote-repo`
- Checklist:
- [ ] Run unit tests and record exit code 0
- [ ] Keep changes scoped to the target repository
- [ ] Record git commit SHA or diff summary in evidence
