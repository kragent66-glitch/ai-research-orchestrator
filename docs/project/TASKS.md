# Task Tracker

## Completed
- [x] Verify repository state, branches, PR #5, PR #6, and CI history.
- [x] Verify all 13 audit findings (A01–A13) on `audit/v0.2-release-review`.
- [x] Add HTTP/GraphQL Projects V2 round-trip, `NoRedirect`, and `MAX_BYTES` regression tests (`tests/test_github_sync.py`).
- [x] Update `CHANGELOG.md` and audit reports (`AUDIT_REPORT.md`, `RELEASE_READINESS.md`, `BLOCKERS.md`).
- [x] Verify 7/7 hosted CI pass on `audit/v0.2-release-review` (`0a2065f`) and merge PR #6 into `feature/github-sync-v0.2` (`c57ddd4`).
- [x] Execute clean-room `build`, `twine check --strict`, isolated wheel tests, sdist-to-wheel reproducibility check, `privacy-scan`, and `v0.1.0` backward-compatibility test.
- [x] Create persistent sanitized project management docs in `docs/project/`.
- [x] Close obsolete Issue #2 (`v0.1.0` release checklist), update Issue #4, and open scoped post-v0.2 issues (#7–#10).
- [x] Reconcile, verify, and merge researcher onboarding [PR #11](https://github.com/mahsagoli91/ai-research-orchestrator/pull/11) into `feature/github-sync-v0.2` (`664eeda`).
- [x] Create an owner-authorized private disposable GitHub repository and private Projects V2 board, execute full live integration plan, and record sanitized evidence in [LIVE_INTEGRATION_EVIDENCE.md](../audit-v0.2-independent/LIVE_INTEGRATION_EVIDENCE.md) (private identifiers omitted from public records).
- [x] Verify GitHub `pypi` environment protections (`required_reviewers: [mahsagoli91]`, branch policy restricted to `main`).
- [x] Merge PR #5 into `main` (`ce856510480d794082fbd21067b0eeb39995e337`), verify 7/7 `main` CI (`47677297882`) and clean-room artifacts, preserve `v0.2.0a1` (`8df3c2a1095660af36dad85c1d0557c5f2ef3a02`) as an unpublished historical checkpoint, and close Issue #4.
- [x] Promote package version to `0.2.0`, sanitize public records, and improve recovery docs from live API observations.

## In Progress / Final Release Preparation (`v0.2.0`)
- [ ] Merge `release/v0.2.0` into `main`, verify 7/7 `main` CI & clean-room `0.2.0` release artifacts, and create reviewed `v0.2.0` tag + draft GitHub release.

## Pending Owner Action (Explicit Publication Boundary)
- [ ] Confirm `main` branch protection / rulesets and PyPI-side Trusted Publisher tuple (`mahsagoli91/ai-research-orchestrator`, `publish.yml`, `pypi`).
- [ ] Run `Publish to PyPI` workflow on `main` (`release_tag=v0.2.0`, `reviewed_commit=<v0.2.0 release SHA>`), approve `pypi` environment deployment, verify `pip install ai-research-orchestrator==0.2.0`, and publish the draft GitHub release.
