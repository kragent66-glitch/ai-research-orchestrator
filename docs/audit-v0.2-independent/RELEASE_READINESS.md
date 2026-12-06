# Release readiness

**READY FOR `v0.2.0` TAG AND DRAFT RELEASE — PYPI PUBLICATION REMAINS AN EXPLICIT OWNER ACTION**

Updated 2026-12-06 after merging PR #6 (`c57ddd4`), merging researcher onboarding PR #11 (`664eeda`), completing the disposable live GitHub Issues & Projects V2 integration test, verifying `pypi` environment protections, merging PR #5 (`ce85651`), and promoting the release version from the unpublished `0.2.0a1` checkpoint to `0.2.0`.

| Gate | Evidence | Disposition |
|---|---|---|
| Local workflow and evidence integrity | 126/126 unit tests and both synthetic demos (`examples/demo.py`, `examples/multi_agent_research_demo.py`) pass. Reviewed legacy `v0.1.0` schema-1 fixtures. | **Passed** |
| Issue association (A12) | Durable issue binding, pending intent, same-workspace exclusion, and live reconciliation passed both mock and live disposable tests. Cross-workspace race remains a documented boundary. | **Passed** (single authoritative workspace model) |
| Live GitHub integration | Full synthetic exercise passed against an owner-authorized private disposable repository and private Projects V2 board (private identifiers omitted from public records). See [LIVE_INTEGRATION_EVIDENCE.md](LIVE_INTEGRATION_EVIDENCE.md). | **Passed** |
| Wheel and sdist | Clean-room builds, strict Twine checks, isolated wheel install, sdist-to-wheel payload match, and `v0.1.0` compatibility all pass. Re-verify on exact `v0.2.0` release commit. | **Passed** (re-verified on `main` for `0.2.0`) |
| API contract | Five REST operations and four GraphQL documents validated against published schemas and exercised live. | **Passed** |
| CI | 7/7 hosted jobs (Ubuntu/Windows/macOS × Python 3.10/3.12 + `package`) passed across audit, onboarding, and `main` commits (`ce85651`, `7e213a5`). Re-verify on `0.2.0` release commit. | **Passed** |
| Workspace Git privacy (A13) | Temporary repository tests and `privacy-scan` (0 findings) pass. | **Passed** |
| Publishing | Patched `v1.14.3` action pin, `reviewed_commit` check, artifact digest check. GitHub `pypi` environment verified: `required_reviewers: [mahsagoli91]`, branch policy restricted strictly to `main`. | **Environment verified** (PyPI-side Trusted Publisher tuple & actual OIDC run remain owner-verified at publish time) |
| Maintainer authorization | Owner authorized PR #5 merge into `main`, evaluation/promotion to regular `v0.2.0`, preservation of `v0.2.0a1` as an unpublished historical checkpoint, and release preparation; actual PyPI publish held for owner trigger/approval. | **Approved through tag prep** |
