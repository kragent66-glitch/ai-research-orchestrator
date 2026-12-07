# Development Plan

## Milestone 1 — v0.1.0 (Published)
- Local-first SQLite task/prompt/handoff/review/approval workflow (`research`), bundled `ResearchProof`, and `privacy-scan` (`0.1.0`, `995cb35`).

## Milestone 2 — v0.2.0 Stabilization & GitHub Sync (Published on PyPI)
- Opt-in one-way GitHub Issues and Projects V2 status export (`github plan`, `reconcile`, `apply`), PR #6 audit hardening (A01–A13), PR #11 onboarding docs, live disposable GitHub verification, and `v0.2.0` PyPI release (`6b6ec3f`, `v0.2.0a1` kept as unpublished alpha checkpoint).

## Milestone 3 — v0.3 (`0.3.0.dev0`): Autonomous Capacity-Aware Multi-Agent Execution (Milestones A–G)
- **Milestone A (Feasibility):** Verified compatibility matrix for Claude Code, OpenAI Codex, Google Antigravity (`agy`), and Gemini CLI ([provider-compatibility.md](../provider-compatibility.md)).
- **Milestone B (Minimal Autonomous Execution):** Stdlib scheduler (`scheduler.py`), additive SQLite schema (`runtime_state.py`), subscription-only billing policy (`policy.py`), and adapters (`adapters.py`).
- **Milestone C (Failover):** Usage-limit & reset-time detection, shared `quota_group` cooldowns, partial artifact preservation, and controlled waiting states.
- **Milestone D (Unattended Execution & Verification):** Dependency DAG, priorities, crash/stale-lease recovery, machine-vs-AI checkpoints (`checkpoint.py`), cross-provider read-only verification loops with ResearchProof integration, and `overnight-report` (`reporting.py`).
- **Milestone E (Parallel Execution & Isolation):** Git worktree isolation (`aro/<task_id>`), exclusive task leases & heartbeats, conflict escalation without silent overwrite (`isolation.py`).
- **Milestone F (Synthetic Research Pilot):** Cross-border nursing workforce synthetic DAG pilot (`examples/nursing_pilot_demo.py`).
- **Milestone G (Release Readiness & Reservations/Token Efficiency):** `172/172` simulated/unit/regression tests, bounded live `claude`+`codex` smoke test, independent technical/security review ([audit-v0.3-readiness.md](../audit-v0.3-readiness.md), [audit-v0.3-independent-codex.md](../audit-v0.3-independent-codex.md)), manual agent/quota-group reservations, automatic quota/auth recovery, compact session/rework prompts, optional `approve --proof-ledger` gate (Issue #8), privacy scan, clean-room packaging, and `v0.1.0`/`v0.2.0` compatibility.

## Later / Contributor Track
- Workspace diagnostics `research doctor` (Issue #7) and computational experiment manifests (Issue #9 / external PR #15): left to external contributors; LaTeX consistency checks and opt-in `agy`/`gemini` runtime testing when locally installed.
