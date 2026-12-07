# Architectural & Release Decisions

1. **Hold PR #5 merge into `main` until live integration evidence exists**
   - *Context:* All 125 mock/unit tests, clean-room packaging checks, and `v0.1.0` compatibility checks pass on `feature/github-sync-v0.2`, but no live GitHub Issues/Projects V2 test has run against an authorized disposable destination.
   - *Decision:* Keep PR #5 open and unmerged until a separately authorized disposable live test completes per `docs/audit-v0.2-independent/LIVE_INTEGRATION_TEST_PLAN.md`. Do not bypass release gates merely because GitHub reports `MERGEABLE`.

2. **Retain package version `0.2.0a1`**
   - *Context:* Current development code targets `0.2.0a1` alpha.
   - *Decision:* Keep `0.2.0a1` until live integration, `pypi` environment hardening, and owner sign-off complete.

3. **Single authoritative workspace per GitHub repository/alias**
   - *Context:* `github_state.py` enforces same-workspace locking via OS file locks (`github-sync.lock`) and durable SQLite intent/binding (`github_issues`), while GitHub's `POST /repos/{owner}/{repo}/issues` has no conditional-create idempotency key.
   - *Decision:* Document and enforce the single-authoritative-workspace boundary rather than claiming cross-workspace exactly-once creation.

4. **Place researcher onboarding & adoption docs in a separate PR targeting `feature/github-sync-v0.2`**
   - *Context:* Keep the audited PR #5 code diff clean and inspectable while advancing Phase VII/VIII documentation and multi-agent demo improvements.
   - *Decision:* Target a dedicated branch (`docs/researcher-onboarding-and-adoption`) at `feature/github-sync-v0.2` so maintainer review of v0.2 core vs. documentation remains modular.

5. **Zero third-party runtime dependencies**
   - *Context:* Researchers install across varied academic environments (macOS, Linux, Windows, Python 3.10+).
   - *Decision:* Keep both `research_orchestrator` and `researchproof` strictly Python standard library only.

6. **Preserve fail-closed read-after-write semantics after live GitHub test**
   - *Context:* Live integration testing on 2026-12-06 observed GitHub REST `/issues` and GraphQL `ProjectV2.items` read-after-write lag right after `POST` / `addProjectV2ItemById`. The adapter failed closed (`New project item is not yet visible; generate a fresh plan`) and converged cleanly on the subsequent `plan` + `apply` without duplicating items.
   - *Decision:* Keep the fail-closed non-retrying behavior in `github_sync.py` and document the observed lag and recovery behavior in `LIVE_INTEGRATION_EVIDENCE.md`, `docs/github-sync.md`, and `docs/troubleshooting.md`.

7. **Promote release version to regular `0.2.0` (published on PyPI) and preserve `v0.2.0a1` as unpublished checkpoint**
   - *Context:* All 13 audit findings are resolved, 126/126 unit tests and 7/7 hosted CI pass, live GitHub REST/GraphQL integration testing passed without software defects, clean-room packaging & `v0.1.0` compatibility passed, and `0.1.0` already established `0.x.y` versioning under `Development Status :: 3 - Alpha` without publishing an intermediate prerelease.
   - *Decision:* Bump package version to `0.2.0`, preserve `v0.2.0a1` (`8df3c2a` -> `ce85651`) as an unpublished historical checkpoint tag, sanitize private test-resource identifiers from public records, and publish `v0.2.0` via Trusted Publishing from `main`.

8. **Additive SQLite runtime schema keeping `PRAGMA user_version = 1`**
   - *Context:* `v0.1.0` and `v0.2.0` assert `PRAGMA user_version == 1` in `Store.transaction()`.
   - *Decision:* Create autonomous scheduler tables (`agent_configs`, `provider_capacity`, `task_dependencies`, `task_settings`, `execution_runs`, `execution_attempts`, `task_leases`, `checkpoints`, `run_controls`) lazily with `CREATE TABLE IF NOT EXISTS` in `runtime_state.py`, maintaining 100% backward compatibility with existing `v0.1.0`/`v0.2.0` workspaces.

9. **Subscription-only fail-closed policy & disabled-by-default Google CLI adapters (`0.3.0.dev0`)**
   - *Context:* Unattended overnight execution must not silently trigger metered API charges, `--bare` API-only modes, or consumer ToS polling violations.
   - *Decision:* Default `ExecutionPolicy` to `subscription_only=True` (`max_additional_spend_usd=0.0`), reject conflicting API/cloud environment variables, strip personal emails/org IDs/paths in memory, keep `antigravity` (`agy`) and `gemini` disabled by default until locally installed/verified, and clearly disclose server-side overage credit limits in preflight & overnight reports.

10. **Strict separation of machine-observed state, AI reports, and human scientific approval**
    - *Context:* Abrupt terminations, invalid checkpoints, or empty exit-0 responses can otherwise masquerade as completed research.
    - *Decision:* Reject malformed checkpoint blocks (`valid=0`), reconcile stale leases into conservative `crash_recovery` checkpoints from machine-observed Git/file evidence, never overwrite conflicting branches automatically, and never invoke `Store.approve()` from the autonomous scheduler.

11. **Manual agent/quota-group reservations, automatic quota/auth recovery & token-efficient orchestration (`0.3.0.dev0`)**
    - *Context:* Researchers occasionally need to reserve a subscription for interactive work without breaking autonomous scheduling, and unattended runs should conserve AI capacity and report only verified provider token metrics.
    - *Decision:* Add additive `agent_reservations` table and `research agents reserve|release|reservations|capacity` commands (timed reservations support bounded waits/auto-expiry while indefinite reservations never trigger empty sleeps); recover `auth_required` quota groups automatically when preflight passes again; compact resumed sessions, machine evidence, and O(1) rework prompts; support `--conserve-math-capacity` and zero-token deterministic ResearchProof pre-review checks; add optional `--proof-ledger` / `--require-human-proof` gate on `research approve` (Issue #8) while leaving Issues #7/#9 and external PRs untouched.
