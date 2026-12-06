# Project Status

**Updated:** 2026-12-06  
**Project:** `mahsagoli91/ai-research-orchestrator`  
**Published PyPI Version:** `0.1.0` (MIT)  
**Target Release Version:** `0.2.0` (`v0.2.0a1` preserved as unpublished historical checkpoint)

## Branches and Tags

| Item | State | Reference | Notes |
|---|---|---|---|
| `main` | Clean, matches `origin/main` | `6b6ec3f` (+ final release records) | PR #12 merged (`6b6ec3f`); annotated tag `v0.2.0` (`38a92cd`) -> `6b6ec3f` |
| `release/v0.2.0` | Merged via PR #12 | `e6705a3` | Merged into `main` (`6b6ec3f`) |
| `feature/github-sync-v0.2` | Merged via PR #5 | `3a9363f` | Merged into `main` (`ce85651`) |
| `audit/v0.2-release-review` | Merged via PR #6 | `0a2065f` | PR #6 merged into `feature/github-sync-v0.2` (`c57ddd4`) |
| `docs/researcher-onboarding-and-adoption` | Merged via PR #11 | `e40e300` | PR #11 merged into `feature/github-sync-v0.2` (`664eeda`) |
| `v0.2.0a1` tag | Preserved unpublished checkpoint | `8df3c2a` -> `ce85651` | Historical alpha checkpoint; never published to PyPI |
| `v0.2.0` tag & draft release | Prepared, awaiting PyPI publish | `38a92cd` -> `6b6ec3f` | [Draft release](https://github.com/mahsagoli91/ai-research-orchestrator/releases/tag/untagged-d71e44e2826888894272) |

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
  - `main` @ `ce85651`, `7e213a5`, and `6b6ec3f` (release commit): 7/7 jobs passed (`47677297882`, `47677641525`, `47689606120`).
- **GitHub `pypi` Environment:** Verified via API on 2026-12-06: `required_reviewers: [mahsagoli91]` (`prevent_self_review: false`), `custom_branch_policies: true` restricted to `main`.
- **Clean-Room `0.2.0` Release Artifacts (`6b6ec3faf98c8cee97babce117a8d3ddf456b177`):**
  - `ai_research_orchestrator-0.2.0-py3-none-any.whl`: `30832` bytes, `17` members, SPDX `MIT`, SHA-256 `6229d7a54dabf36377234fcc8f11e637e492effe4567cfb9ff464a1c562ee698`.
  - `ai_research_orchestrator-0.2.0.tar.gz`: `104911` bytes, SHA-256 `8898eb432012c8fc57cf0c67d3191bb8d6daaf2aae977edb3323c6dfbff87d92`.
  - `twine check --strict dist/*` passed; sdist-to-wheel rebuild matched member names and uncompressed bytes identically; isolated wheel install (`--no-index`, `python -I`) passed `126/126` tests, both demos, and `privacy-scan` (`0` findings on `72` files); `v0.1.0` backward compatibility verified.

## Remaining Release / Account Items

1. **Account-Level Advisory (Owner action if desired):** `main` branch protection and repository rulesets are currently unset; PyPI-side Trusted Publisher tuple (`mahsagoli91/ai-research-orchestrator`, `publish.yml`, `pypi`) must be confirmed directly on PyPI.
2. **PyPI Publication (`v0.2.0`):** Intentionally stopped prior to publication. Trigger `Publish to PyPI` from `main` with `release_tag=v0.2.0` and `reviewed_commit=6b6ec3faf98c8cee97babce117a8d3ddf456b177`, approve `pypi` deployment, and publish the draft GitHub release.

## Security & Architectural Boundaries

- No automated GitHub writes across independent workspaces share an exclusive lock; GitHub's REST issue creation endpoint provides no conditional-create idempotency key, so two separate workspaces can race. Single authoritative workspace per repository/alias is required.
- Local SQLite database and ResearchProof ledgers are unencrypted and rely on local OS permissions; reviewer labels are unauthenticated workflow identifiers.
- Public records here contain synthetic fixtures and sanitized metadata only.
