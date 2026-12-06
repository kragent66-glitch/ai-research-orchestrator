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
- [x] Create disposable private repository `mahsagoli91/ai-research-orchestrator-integration-test` and private Projects V2 board `ARO Integration Test`, execute full live integration plan, and record sanitized evidence in [LIVE_INTEGRATION_EVIDENCE.md](../audit-v0.2-independent/LIVE_INTEGRATION_EVIDENCE.md).
- [x] Verify GitHub `pypi` environment protections (`required_reviewers: [mahsagoli91]`, branch policy restricted to `main`).
- [x] Merge PR #5 into `main` (`ce856510480d794082fbd21067b0eeb39995e337`), verify 7/7 `main` CI (`47677297882`) and clean-room release artifacts, create annotated tag `v0.2.0a1` (`8df3c2a1095660af36dad85c1d0557c5f2ef3a02`), create draft GitHub pre-release, and close Issue #4.

## Pending Owner Action (Explicit Publication Boundary)
- [ ] Confirm `main` branch protection / rulesets and PyPI-side Trusted Publisher tuple (`mahsagoli91/ai-research-orchestrator`, `publish.yml`, `pypi`).
- [ ] Run `Publish to PyPI` workflow on `main` (`release_tag=v0.2.0a1`, `reviewed_commit=ce856510480d794082fbd21067b0eeb39995e337`), approve `pypi` environment deployment, verify `pip install --pre ai-research-orchestrator==0.2.0a1`, and publish the draft GitHub pre-release.
