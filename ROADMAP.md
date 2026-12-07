# Roadmap

- **v0.1 (`0.1.0`, published):** Local task state, prompt versions, handoffs, review/approval gates, reports, bundled ResearchProof, publication screening.
- **v0.2 (`0.2.0`, published on PyPI):** Optional GitHub issue/ProjectV2 status export with explicit approval, opaque aliases, durable issue associations, conflict checks, workspace `.gitignore` protection, researcher onboarding docs, and live disposable-destination verification (`v0.2.0a1` preserved as an unpublished historical alpha checkpoint).
- **v0.3 (`0.3.0.dev0`, autonomous capacity-aware execution — active development):**
  - Deterministic stdlib-only Python scheduler with additive SQLite runtime tables (`PRAGMA user_version=1` compatible), strict role capability eligibility, `advanced_mathematical_reasoning` waiting/resumption, delegated acceptance states (`ai_reviewed` vs. `delegated_accepted` vs. `human_approved`), AI supervisor & `decisions` registry.
  - Agent adapters with subscription-only billing preflight, dual-key paid opt-in guard, PII/credential/PEM redaction, stdin prompt delivery, `rate_limit_event` reset-time extraction, and conservative error classification (`ClaudeCodeAdapter`, `CodexAdapter`; guarded disabled-by-default `AntigravityAdapter` and `GeminiCLIAdapter`).
  - Usage-limit failover across shared quota groups, machine-evidence vs. AI-report checkpoints, stale-lease crash recovery, Git worktree isolation, conflict escalation, bounded independent verification loops, manual agent/quota-group reservations, automatic quota/auth recovery, token-efficient orchestration, optional `--proof-ledger` gate on `research approve` (Issue #8), and `research overnight-report`.
- **Later (proposed):** Computational experiment manifests (Issue #9), workspace diagnostics `research doctor` (Issue #7), LaTeX consistency auditing, and reproducible experiment tooling without heavy runtime dependencies.

Future release timing depends on real validation and maintainer review rather than fixed dates.
