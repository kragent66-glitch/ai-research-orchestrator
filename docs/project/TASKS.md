# Task Tracker

## Completed (`v0.1.0` & `v0.2.0` Preserved History)
- [x] `v0.1.0` core workflow, ResearchProof, and `privacy-scan` published (`995cb35`).
- [x] `v0.2.0` GitHub status sync, audit A01–A13 (PR #6), onboarding docs (PR #11), live disposable GitHub verification (PR #5), and `0.2.0` release prep/tag (`6b6ec3f` / `v0.2.0`).

## Completed (`v0.3.0.dev0` Milestones A–G)
- [x] Milestone A: Provider compatibility matrix ([docs/provider-compatibility.md](../provider-compatibility.md)).
- [x] Milestone B–C: Adapters (`claude`, `codex`, disabled-by-default `antigravity`/`gemini`, `simulated`), subscription-only policy, redaction, shared quota cooldowns, and failover.
- [x] Milestone D–E: Dependency DAG, priorities, leases/heartbeats, crash recovery, machine-vs-AI checkpoints, Git worktree isolation, conflict detection, independent review loop, `overnight-report`, and CLI subcommands.
- [x] Hang root-cause investigation & fix: eliminated futile cooldown waiting on review-blocked tasks, added interruptible waiting + frozen-clock guard, scoped failure tracking to active prompt revision, and bounded all test clocks/cycles.
- [x] Milestone F: Synthetic cross-border nursing workforce pilot (`examples/nursing_pilot_demo.py`).
- [x] Bounded live `claude` + `codex` subscription smoke test (`$0.00` extra spend, zero PII leaks).
- [x] Milestone G docs, independent readiness audit ([docs/audit-v0.3-readiness.md](../audit-v0.3-readiness.md)), privacy scan, packaging check, and PR CI verification.

## Pending Owner Actions (Publication Boundaries Preserved)
- [ ] (`v0.2.0` release): Trigger `Publish to PyPI` from `main` for `release_tag=v0.2.0`, `reviewed_commit=6b6ec3faf98c8cee97babce117a8d3ddf456b177` when ready.
- [ ] (`v0.3.0` release): Not requested yet; review `0.3.0.dev0` before tagging or publishing any `0.3.x` release.
