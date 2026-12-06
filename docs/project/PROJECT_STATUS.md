# Project Status

**Updated:** 2026-12-06  
**Project:** `mahsagoli91/ai-research-orchestrator`  
**Released PyPI Version:** `0.1.0` (MIT)  
**Active Development Version:** `0.2.0a1`

## Branches and Pull Requests

| Item | State | Reference | Notes |
|---|---|---|---|
| `main` | Clean, matches `origin/main` | `ce85651` (+ final release records) | PR #5 merged (`ce85651`); annotated tag `v0.2.0a1` (`8df3c2a`) -> `ce85651` |
| `feature/github-sync-v0.2` | Merged via PR #5 | `3a9363f` | Merged into `main` (`ce85651`) |
| `audit/v0.2-release-review` | Merged via PR #6 | `0a2065f` | PR #6 merged into `feature/github-sync-v0.2` (`c57ddd4`) |
| `docs/researcher-onboarding-and-adoption` | Merged via PR #11 | `e40e300` | PR #11 merged into `feature/github-sync-v0.2` (`664eeda`) |
| `v0.2.0a1` tag & draft pre-release | Prepared, awaiting PyPI publish | `8df3c2a` -> `ce85651` | [Draft pre-release](https://github.com/mahsagoli91/ai-research-orchestrator/releases/tag/untagged-95e97fc0aa1b53065660) |

## GitHub Issues

- **Closed:** [#2](https://github.com/mahsagoli91/ai-research-orchestrator/issues/2) (`v0.1.0` checklist), [#4](https://github.com/mahsagoli91/ai-research-orchestrator/issues/4) (`v0.2` GitHub sync)
- **Open (Pilot / Post-v0.2):** [#3](https://github.com/mahsagoli91/ai-research-orchestrator/issues/3) (pilot feedback), [#7](https://github.com/mahsagoli91/ai-research-orchestrator/issues/7) (`research doctor`), [#8](https://github.com/mahsagoli91/ai-research-orchestrator/issues/8) (v0.3 proof-gated `approve`), [#9](https://github.com/mahsagoli91/ai-research-orchestrator/issues/9) (reproducible computational experiment manifest example), [#10](https://github.com/mahsagoli91/ai-research-orchestrator/issues/10) (CLI ergonomics)

## Verified Checks (as of `664eeda`)

- **Local Unit Tests:** 126/126 passed (`PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v`), including HTTP/GraphQL Projects V2 round-trip, `NoRedirect`, `MAX_BYTES`, and `examples/multi_agent_research_demo.py`.
- **Synthetic End-to-End Demos:** `examples/demo.py` and `examples/multi_agent_research_demo.py` passed.
- **Disposable Live GitHub Integration Test:** **PASSED** (`2026-12-06T17:03:02Z`–`17:05:17Z` UTC) against private repo `mahsagoli91/ai-research-orchestrator-integration-test` (`1486005004`) and private board `ARO Integration Test` (`PVT_kwHOBbO8zM4Bu2Co`). See [LIVE_INTEGRATION_EVIDENCE.md](../audit-v0.2-independent/LIVE_INTEGRATION_EVIDENCE.md).
- **Privacy Scan:** `research privacy-scan` on clean source export and checkout returned 0 findings.
- **Hosted CI:**
  - `audit/v0.2-release-review` @ `0a2065f`: 7/7 jobs passed (`47673535204` PR, `47673529634` push).
  - `feature/github-sync-v0.2` @ `c57ddd4`: 7/7 jobs passed (`47673700412` PR, `47673696123` push).
  - `feature/github-sync-v0.2` @ `e592327`: 7/7 jobs passed (`47673912675` PR, `47673907713` push).
  - `feature/github-sync-v0.2` @ `8c1738b`: 7/7 jobs passed (`47674471646` PR, `47674466513` push).
  - `docs/researcher-onboarding-and-adoption` @ `bfbd60f` & `e40e300`: 7/7 jobs passed (`47674286303`, `47674281457`, `47675726762`, `47675722243`).
  - `feature/github-sync-v0.2` @ `664eeda`: 7/7 jobs passed (`47675884493` PR, `47675880428` push).
  - `feature/github-sync-v0.2` @ `3a9363f`: 7/7 jobs passed (`47677122855` PR, `47677118738` push).
  - `main` @ `ce85651` (release commit): 7/7 jobs passed (`47677297882` push).
- **GitHub `pypi` Environment:** Verified via API on 2026-12-06: `required_reviewers: [mahsagoli91]` (`prevent_self_review: false`), `custom_branch_policies: true` restricted to `main`.
- **Clean-Room Release Artifacts (`ce856510480d794082fbd21067b0eeb39995e337`):**
  - `ai_research_orchestrator-0.2.0a1-py3-none-any.whl`: `30895` bytes, `17` members, SPDX `MIT`, SHA-256 `f6920fe419db92be59e430e54d9b16a2867edefe008e453aaa6dca408c29e33e`.
  - `ai_research_orchestrator-0.2.0a1.tar.gz`: `104255` bytes, SHA-256 `3736c39972d28ae0d9b396aec0c52a662e3aef2ea555bc37c62696054e11abe1`.
  - `twine check --strict dist/*` passed; sdist-to-wheel rebuild matched member names and uncompressed bytes identically; isolated wheel install passed `126/126` tests, both demos, and `privacy-scan` (`0` findings on `72` files).
  - `v0.1.0` backward compatibility verified.

## Remaining Release / Account Items

1. **Account-Level Advisory (Owner action if desired):** `main` branch protection and repository rulesets are currently unset; PyPI-side Trusted Publisher tuple (`mahsagoli91/ai-research-orchestrator`, `publish.yml`, `pypi`) must be confirmed directly on PyPI.
2. **PyPI Publication (`v0.2.0a1`):** Intentionally stopped prior to publication. Trigger `Publish to PyPI` from `main` with `release_tag=v0.2.0a1` and `reviewed_commit=ce856510480d794082fbd21067b0eeb39995e337`, approve `pypi` deployment, and publish the draft GitHub pre-release.

## Security & Architectural Boundaries

- No automated GitHub writes across independent workspaces share an exclusive lock; GitHub's REST issue creation endpoint provides no conditional-create idempotency key, so two separate workspaces can race. Single authoritative workspace per repository/alias is required.
- Local SQLite database and ResearchProof ledgers are unencrypted and rely on local OS permissions; reviewer labels are unauthenticated workflow identifiers.
- Public records here contain synthetic fixtures and sanitized metadata only.
