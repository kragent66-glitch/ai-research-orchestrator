# Release readiness

**READY FOR MERGE TO `main` AND `v0.2.0a1` TAG PREPARATION — PYPI PUBLICATION REMAINS AN EXPLICIT OWNER ACTION**

Updated 2026-12-06 after merging PR #6 (`c57ddd4`), merging researcher onboarding PR #11 (`664eeda`), completing the disposable live GitHub Issues & Projects V2 integration test, and verifying `pypi` environment protections.

| Gate | Evidence | Disposition |
|---|---|---|
| Local workflow and evidence integrity | 126/126 unit tests and both synthetic demos (`examples/demo.py`, `examples/multi_agent_research_demo.py`) pass. Reviewed legacy `v0.1.0` schema-1 fixtures. | **Passed** |
| Issue association (A12) | Durable issue binding, pending intent, same-workspace exclusion, and live reconciliation passed both mock and live disposable tests. Cross-workspace race remains a documented boundary. | **Passed** (single authoritative workspace model) |
| Live GitHub integration | Full synthetic exercise passed against disposable private repo `mahsagoli91/ai-research-orchestrator-integration-test` (`1486005004`) and private board `ARO Integration Test` (`PVT_kwHOBbO8zM4Bu2Co`). See [LIVE_INTEGRATION_EVIDENCE.md](LIVE_INTEGRATION_EVIDENCE.md). | **Passed** |
| Wheel and sdist | Clean-room builds, strict Twine checks, isolated wheel install (`0.2.0a1`), sdist-to-wheel payload match, and `v0.1.0` compatibility all pass. Re-verify at exact merged `main` tag commit. | **Passed** (re-verify on `main` commit) |
| API contract | Five REST operations and four GraphQL documents validated against published schemas and exercised live. | **Passed** |
| CI | 7/7 hosted jobs (Ubuntu/Windows/macOS × Python 3.10/3.12 + `package`) passed on `0a2065f`, `c57ddd4`, `e592327`, `8c1738b`, `bfbd60f`, and `664eeda`. | **Passed** (re-verify on merged `main` commit) |
| Workspace Git privacy (A13) | Temporary repository tests and `privacy-scan` (0 findings) pass. | **Passed** |
| Publishing | Patched `v1.14.3` action pin, `reviewed_commit` check, artifact digest check. GitHub `pypi` environment verified: `required_reviewers: [mahsagoli91]`, branch policy restricted strictly to `main`. | **Environment verified** (PyPI-side Trusted Publisher tuple & actual OIDC run remain owner-verified at publish time) |
| Maintainer authorization | Owner authorized PR #11 merge, disposable live test, PR #5 merge into `main`, and `v0.2.0a1` tag/release-note preparation; actual PyPI publish held for separate owner trigger/approval. | **Approved through tag prep** |
