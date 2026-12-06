# Changelog

## 0.3.0.dev0 — Unreleased (Autonomous Execution Milestones A–G)

- **Autonomous Capacity-Aware Scheduler (`scheduler.py`, `runtime_state.py`):** Deterministic Python scheduler using additive SQLite tables while preserving `PRAGMA user_version=1` compatibility with `v0.1.0` and `v0.2.0` workspaces. Supports dependency DAGs (`task depend`), task priorities/preferences (`task configure`), exclusive leases with heartbeats, bounded cooldown waiting, and `run-status` / `pause` / `resume-run` / `stop` controls.
- **Agent Adapters & Subscription-Only Policy (`adapters.py`, `policy.py`):** Implemented `ClaudeCodeAdapter` and `CodexAdapter` with billing-mode preflight, conflicting API env-var rejection, zero-spend default policy (`max_additional_spend_usd = 0.0`), in-memory PII/credential redaction, streaming NDJSON/JSONL runners, conservative failure classification, and guarded disabled-by-default `AntigravityAdapter` and `GeminiCLIAdapter`.
- **Failover, Crash Recovery & Isolation (`isolation.py`, `checkpoint.py`, `reporting.py`):** Added Git worktree isolation (`aro/<task_id>`), uncommitted patch preservation, branch conflict escalation (never silently overwriting), separated machine-observed vs. AI-reported checkpoints, ResearchProof ledger inspection during independent verification, bounded rework cycles, and `overnight-report`.
- **Documentation, Tests & Synthetic Pilot:** Added [Provider compatibility matrix](docs/provider-compatibility.md), [Autonomous execution guide](docs/autonomous-execution.md), [v0.3 release-readiness audit](docs/audit-v0.3-readiness.md), [examples/nursing_pilot_demo.py](examples/nursing_pilot_demo.py), and unit/scheduler regression suites (`tests/test_adapters.py`, `tests/test_scheduler.py`).


## 0.2.0 — 2026-12-06

- Optional one-way status export to explicitly allowed GitHub repositories and ProjectV2 boards.
- Dry-run approval digest, conflict checks, opaque task aliases and mocked API/HTTP/GraphQL tests.
- Durable local GitHub issue identity binding (`github_issues` table), explicit `github reconcile` command, pending creation tracking, and same-workspace OS locking (`github-sync.lock`).
- No automatic issue closure, PR merges or private research text export.
- Audit hardening (A01–A13):
  - Pin patched `pypa/gh-action-pypi-publish` (`v1.14.3`), require reviewed commit SHA at publish dispatch, and verify distribution identities and SHA-256 checksums across build and publish jobs.
  - Recheck local config/status and remote repository/project state during `apply`; refuse unexpected project defaults, incomplete inventories, internal visibility, redirects, and oversized responses.
  - Protect ResearchProof ledgers with an exclusive writer lock, stale-snapshot rejection, nonportable evidence filename rejection, and physical file identity deduplication.
  - Harden workspace initialization (`init`) to recover empty SQLite reservations, preserve existing `.gitignore` bytes while ensuring catch-all coverage before DB creation, and warn (without leaking filenames) if Git already indexes `.research/` payloads.
  - Redact sensitive filenames in `privacy-scan`, flag SQLite companion files, and validate `weekly-report` date ranges cleanly.
- Documentation & onboarding: added 5-minute researcher quick start, multi-agent onboarding guide, troubleshooting & recovery guide (incorporating live GitHub API read-after-write and default board-workflow observations), architecture overview, and `examples/multi_agent_research_demo.py`.
- SPDX license metadata, source distribution examples/docs, build and installed-wheel checks, `v0.1.0` backward-compatibility verification, live disposable GitHub integration verification, and a manually triggered Trusted Publishing workflow.
- *(Note: `v0.2.0a1` was preserved as an unpublished historical alpha checkpoint tag prior to finalizing `0.2.0`.)*


## 0.1.0 — initial alpha
- Local SQLite task state, exact prompt revisions, structured interrupted-session handoffs, and explicit review/approval workflow.
- Status, weekly reports, JSON history, and local privacy screening.
- ResearchProof 0.1.0 bundled with its original CLI and regression tests.
- Synthetic examples, agent instructions, documentation, and CI test configuration.
