# Project Status

**Updated:** 2026-12-06  
**Project:** `mahsagoli91/ai-research-orchestrator`  
**Published PyPI Version:** `0.2.0` (`0.1.0` also published, MIT)  
**Latest Release Baseline (Published):** `0.2.0` (`6b6ec3f` / tag `v0.2.0`)  
**Active Development Branch:** `feature/reservations-token-efficiency-v0.3` (`0.3.0.dev0`)

## Branches and Tags

| Item | State | Reference | Notes |
|---|---|---|---|
| `main` | Published `v0.2.0` + merged PR #13 & PR #14 | `b4963c9` | PR #12 (`v0.2.0`), PR #13, and PR #14 merged; annotated tag `v0.2.0` (`38a92cd`) -> `6b6ec3f` |
| `feature/reservations-token-efficiency-v0.3` | Active `0.3.0.dev0` reservations, recovery, token efficiency & proof gate | Feature PR -> `main` | Adds manual reservations, auto quota/auth recovery telemetry, compact session/rework prompts, math capacity conservation, deterministic proof precheck, and `approve --proof-ledger` (Issue #8) |
| `v0.2.0a1` tag | Preserved unpublished checkpoint | `8df3c2a` -> `ce85651` | Historical alpha checkpoint; never published to PyPI |
| `v0.2.0` tag & PyPI release | **Published on PyPI** | `38a92cd` -> `6b6ec3f` | Published via Trusted Publishing from `main` |

## Verified Checks (`0.3.0.dev0` + `v0.2.0` Baseline)

- **`v0.2.0` Release Baseline (Preserved):** `126/126` unit tests, disposable live GitHub Issues/Projects V2 verification, 7/7 hosted CI (`47689606120`), clean-room packaging (`twine check --strict`, SHA-256 `6229d7a...` wheel).
- **`0.3.0.dev0` Autonomous Execution Suite:** All unit/adapter/scheduler tests pass (including 16 Section-14 failure modes, `faulthandler` hang-freedom checks, regression guards for futile cooldown waits & frozen clocks, and `v0.1.0` SQLite backward compatibility).
- **Synthetic Cross-Border Nursing Pilot (`examples/nursing_pilot_demo.py`):** Completed 4-task DAG (`NURS-LIT`, `NURS-MODEL`, `NURS-POLICY`, `NURS-SIM`) with simulated usage-limit failover, parallel Git worktrees, cross-provider review, ResearchProof audit, and `$0.00` additional spend.
- **Bounded Live CLI Smoke Run (`claude` + `codex`):** `agents doctor` verified local subscription auth with zero PII leaks; live `claude 2.1.326` implemented `LIVE-1` (`11.93s`) and live `codex-cli 0.172.0` independently verified (`18.83s`, `pass`), `$0.00` extra spend. See [audit-v0.3-readiness.md](../audit-v0.3-readiness.md).

## Explicit Publication Boundaries

1. **`v0.2.0`:** Published on PyPI and preserved intact (`6b6ec3faf98c8cee97babce117a8d3ddf456b177`, tag `v0.2.0`); `v0.2.0a1` remains the unpublished historical alpha checkpoint.
2. **`0.3.0.dev0`:** Development branch/PR only; do NOT create a `v0.3.0` release tag or publish to PyPI until maintainer review confirms.
