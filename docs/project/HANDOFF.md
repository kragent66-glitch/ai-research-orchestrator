# Session Handoff

## Current State (2026-12-06)
- **Published `v0.2.0` Release Line:** `v0.2.0` (`6b6ec3faf98c8cee97babce117a8d3ddf456b177`, tag `v0.2.0`) is published on PyPI (`v0.2.0a1` preserved as an unpublished historical alpha checkpoint).
- **`0.3.0.dev0` Autonomous Execution, Capabilities, Supervision, Reservations & Token Efficiency:** Implemented deterministic capability-aware scheduler (`scheduler.py`), additive SQLite schema with `decisions` & `agent_reservations` tables (`runtime_state.py`), dual-key paid opt-in & redaction policy (`policy.py`), stdin-based provider adapters with token extraction (`adapters.py`), Git worktree isolation & non-deleting safety (`isolation.py`), compact machine-vs-AI checkpoints & O(1) rework prompts (`checkpoint.py`), read-only AI supervisor (`supervision.py`), overnight reporting (`reporting.py`), optional `research approve --proof-ledger` gate (`store.py`, `cli.py`, Issue #8), synthetic nursing pilot (`examples/nursing_pilot_demo.py`), and remediated all 11 findings from an independent OpenAI Codex read-only technical audit (`docs/audit-v0.3-independent-codex.md`).
- **Maintainer Boundaries Left to Contributors:** Issues #7 (`research doctor`), Issue #9 / external PR #15 remain untouched for external contributors.
- **Verification:** Full simulated/regression suite (zero skips), `v0.2.0` lossless upgrade test, all 3 synthetic demos, `privacy-scan` (0 findings), clean-room packaging (`python -m build`, `twine check --strict`, isolated wheel install), and cross-platform CI verified before merging to `main`.

## Explicit Publication Boundaries
1. Do NOT create a `v0.3.0` release tag or publish any `0.3.x` release to PyPI without explicit owner dispatch of `Publish to PyPI`.
2. Preserve published `v0.1.0` and `v0.2.0` releases on PyPI and the unpublished `v0.2.0a1` historical checkpoint tag.
3. Before ever tagging a `0.3.0` release, bump `0.3.0.dev0` -> `0.3.0`, run maintainer review, and re-run release gates.

## Continuation Prompt
Inspect `docs/project/PROJECT_STATUS.md`, `docs/audit-v0.3-independent-codex.md`, `docs/audit-v0.3-readiness.md`, and `git status -sb` on `main`. Confirm when maintainer review of `0.3.0.dev0` approves tagging/publishing `v0.3.0`.
