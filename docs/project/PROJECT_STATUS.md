# Project Status

**Updated:** 2026-12-06  
**Project:** `mahsagoli91/ai-research-orchestrator`  
**Published PyPI Version:** `0.1.0` (MIT)  
**Target Release Version:** `0.2.0` (`v0.2.0a1` preserved as unpublished historical checkpoint)

## Branches and Tags

| Item | State | Reference | Notes |
|---|---|---|---|
| `main` | Active release branch | `release/v0.2.0` -> `main` | Includes PR #5 (`ce85651`) + `0.2.0` release prep |
| `feature/github-sync-v0.2` | Merged via PR #5 | `3a9363f` | Merged into `main` (`ce85651`) |
| `audit/v0.2-release-review` | Merged via PR #6 | `0a2065f` | PR #6 merged into `feature/github-sync-v0.2` (`c57ddd4`) |
| `docs/researcher-onboarding-and-adoption` | Merged via PR #11 | `e40e300` | PR #11 merged into `feature/github-sync-v0.2` (`664eeda`) |
| `v0.2.0a1` tag | Preserved unpublished checkpoint | `8df3c2a` -> `ce85651` | Historical alpha checkpoint; never published to PyPI |
| `v0.2.0` tag & draft release | Pending `release/v0.2.0` merge | Target `main` | Prepared on `main` after CI verification |

## GitHub Issues

- **Closed:** [#2](https://github.com/mahsagoli91/ai-research-orchestrator/issues/2) (`v0.1.0` checklist), [#4](https://github.com/mahsagoli91/ai-research-orchestrator/issues/4) (`v0.2` GitHub sync)
- **Open (Pilot / Post-v0.2):** [#3](https://github.com/mahsagoli91/ai-research-orchestrator/issues/3) (pilot feedback), [#7](https://github.com/mahsagoli91/ai-research-orchestrator/issues/7) (`research doctor`), [#8](https://github.com/mahsagoli91/ai-research-orchestrator/issues/8) (v0.3 proof-gated `approve`), [#9](https://github.com/mahsagoli91/ai-research-orchestrator/issues/9) (reproducible computational experiment manifest example), [#10](https://github.com/mahsagoli91/ai-research-orchestrator/issues/10) (CLI ergonomics)

## Verified Checks

- **Local Unit Tests:** 126/126 passed (`PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v`), including HTTP/GraphQL Projects V2 round-trip, `NoRedirect`, `MAX_BYTES`, and `examples/multi_agent_research_demo.py`.
- **Synthetic End-to-End Demos:** `examples/demo.py` and `examples/multi_agent_research_demo.py` passed.
- **Disposable Live GitHub Integration Test:** **PASSED** (`2026-12-06T17:03:02Z`–`17:05:17Z` UTC) against an owner-authorized private disposable repository and private Projects V2 board (private identifiers omitted from public records). See [LIVE_INTEGRATION_EVIDENCE.md](../audit-v0.2-independent/LIVE_INTEGRATION_EVIDENCE.md).
- **Privacy Scan:** `research privacy-scan` on clean source export and checkout returned 0 findings.
- **Hosted CI:**
  - `audit/v0.2-release-review` @ `0a2065f`: 7/7 jobs passed (`47673535204` PR, `47673529634` push).
  - `feature/github-sync-v0.2` @ `c57ddd4`, `e592327`, `8c1738b`, `664eeda`, `3a9363f`: 7/7 jobs passed.
  - `docs/researcher-onboarding-and-adoption` @ `bfbd60f`, `e40e300`: 7/7 jobs passed.
  - `main` @ `ce85651` and `7e213a5`: 7/7 jobs passed (`47677297882`, `47677641525`).
- **GitHub `pypi` Environment:** Verified via API on 2026-12-06: `required_reviewers: [mahsagoli91]` (`prevent_self_review: false`), `custom_branch_policies: true` restricted to `main`.
- **Clean-Room Packaging & Compatibility:** `python -m build`, `twine check --strict dist/*`, isolated wheel install, sdist-to-wheel uncompressed byte match, `privacy-scan` (0 findings), and `v0.1.0` backward compatibility verified (re-verified for `0.2.0` on release commit).

## Remaining Release / Account Items

1. **Account-Level Advisory (Owner action if desired):** `main` branch protection and repository rulesets are currently unset; PyPI-side Trusted Publisher tuple (`mahsagoli91/ai-research-orchestrator`, `publish.yml`, `pypi`) must be confirmed directly on PyPI.
2. **PyPI Publication (`v0.2.0`):** Intentionally stopped prior to publication. Trigger `Publish to PyPI` from `main` with `release_tag=v0.2.0` and the exact `reviewed_commit` SHA, approve `pypi` deployment, and publish the draft GitHub release.

## Security & Architectural Boundaries

- No automated GitHub writes across independent workspaces share an exclusive lock; GitHub's REST issue creation endpoint provides no conditional-create idempotency key, so two separate workspaces can race. Single authoritative workspace per repository/alias is required.
- Local SQLite database and ResearchProof ledgers are unencrypted and rely on local OS permissions; reviewer labels are unauthenticated workflow identifiers.
- Public records here contain synthetic fixtures and sanitized metadata only.
