# Project Status

**Updated:** 2026-12-06  
**Project:** `mahsagoli91/ai-research-orchestrator`  
**Published PyPI Version:** `0.1.0` (MIT)  
**Prepared Release Version (Preserved):** `0.2.0` (`6b6ec3f` / tag `v0.2.0`, unpublished draft)  
**Active Development Branch:** `feature/autonomous-execution-v0.3` (`0.3.0.dev0`)

## Branches and Tags

| Item | State | Reference | Notes |
|---|---|---|---|
| `main` | Preserves `v0.2.0` release line | `f7e85f8` | PR #12 merged (`6b6ec3f`); annotated tag `v0.2.0` (`38a92cd`) -> `6b6ec3f` |
| `feature/autonomous-execution-v0.3` | Active `0.3.0.dev0` Milestones A–G | Feature PR -> `main` | Adds autonomous capacity-aware scheduler, adapters, isolation, verification, and synthetic nursing pilot |
| `v0.2.0a1` tag | Preserved unpublished checkpoint | `8df3c2a` -> `ce85651` | Historical alpha checkpoint; never published to PyPI |
| `v0.2.0` tag & draft release | Preserved, awaiting owner PyPI publish | `38a92cd` -> `6b6ec3f` | [Draft release](https://github.com/mahsagoli91/ai-research-orchestrator/releases/tag/untagged-d71e44e2826888894272) |

## Verified Checks (`0.3.0.dev0` + `v0.2.0` Baseline)

- **`v0.2.0` Release Baseline (Preserved):** `126/126` unit tests, disposable live GitHub Issues/Projects V2 verification, 7/7 hosted CI (`47689606120`), clean-room packaging (`twine check --strict`, SHA-256 `6229d7a...` wheel).
- **`0.3.0.dev0` Autonomous Execution Suite:** All unit/adapter/scheduler tests pass (including 16 Section-14 failure modes, `faulthandler` hang-freedom checks, regression guards for futile cooldown waits & frozen clocks, and `v0.1.0` SQLite backward compatibility).
- **Synthetic Cross-Border Nursing Pilot (`examples/nursing_pilot_demo.py`):** Completed 4-task DAG (`NURS-LIT`, `NURS-MODEL`, `NURS-POLICY`, `NURS-SIM`) with simulated usage-limit failover, parallel Git worktrees, cross-provider review, ResearchProof audit, and `$0.00` additional spend.
- **Bounded Live CLI Smoke Run (`claude` + `codex`):** `agents doctor` verified local subscription auth with zero PII leaks; live `claude 2.1.326` implemented `LIVE-1` (`11.93s`) and live `codex-cli 0.172.0` independently verified (`18.83s`, `pass`), `$0.00` extra spend. See [audit-v0.3-readiness.md](../audit-v0.3-readiness.md).

## Explicit Publication Boundaries

1. **`v0.2.0`:** Intentionally stopped before PyPI publication until owner triggers `Publish to PyPI` (`release_tag=v0.2.0`, `reviewed_commit=6b6ec3faf98c8cee97babce117a8d3ddf456b177`).
2. **`0.3.0.dev0`:** Development branch/PR only; do NOT create a `v0.3.0` release tag or publish to PyPI until maintainer review confirms.
