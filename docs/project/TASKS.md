# Task Tracker

## Completed
- [x] Verify repository state, branches, PR #5, PR #6, and CI history.
- [x] Verify all 13 audit findings (A01–A13) on `audit/v0.2-release-review`.
- [x] Add HTTP/GraphQL Projects V2 round-trip, `NoRedirect`, and `MAX_BYTES` regression tests (`tests/test_github_sync.py`).
- [x] Update `CHANGELOG.md` and audit reports (`AUDIT_REPORT.md`, `RELEASE_READINESS.md`, `BLOCKERS.md`).
- [x] Verify 7/7 hosted CI pass on `audit/v0.2-release-review` (`0a2065f`) and merge PR #6 into `feature/github-sync-v0.2` (`c57ddd4`).
- [x] Execute clean-room `build`, `twine check --strict`, isolated wheel tests (125/125), sdist-to-wheel reproducibility check, `privacy-scan`, and `v0.1.0` backward-compatibility test.
- [x] Create persistent sanitized project management docs in `docs/project/`.

## Blocked (Awaiting Owner Authorization / Configuration)
- [ ] Execute [LIVE_INTEGRATION_TEST_PLAN.md](../audit-v0.2-independent/LIVE_INTEGRATION_TEST_PLAN.md) against an explicitly authorized disposable GitHub repository and Projects V2 board.
- [ ] Harden GitHub `pypi` environment protection rules (restrict deployments to `main`, require reviewer, disable bypass).
- [ ] Maintainer review and merge of PR #5 into `main` once the live test gate passes.
- [ ] Create annotated `v0.2.0a1` tag, GitHub prerelease, and run `Publish to PyPI` workflow after explicit publication authorization.

## Active / Next
- [x] Close obsolete Issue #2 (`v0.1.0` release checklist) and update Issue #4 (`v0.2` GitHub sync).
- [x] Open well-scoped post-v0.2 GitHub issues (#7–#10) for `research doctor`, evidence-linked `approve`, computational experiment manifest example, and CLI ergonomics.
- [x] Publish researcher onboarding, troubleshooting, architecture, multi-agent demo, and outreach draft in follow-up [PR #11](https://github.com/mahsagoli91/ai-research-orchestrator/pull/11) targeting `feature/github-sync-v0.2`.
- [ ] Review and merge PR #11 into `feature/github-sync-v0.2` if desired before or after the disposable live GitHub test.
