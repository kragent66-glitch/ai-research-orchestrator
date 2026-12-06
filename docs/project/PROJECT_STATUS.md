# Project Status

**Updated:** 2026-12-06  
**Project:** `mahsagoli91/ai-research-orchestrator`  
**Released PyPI Version:** `0.1.0` (MIT)  
**Active Development Version:** `0.2.0a1`

## Branches and Pull Requests

| Item | State | Reference | Notes |
|---|---|---|---|
| `main` | Clean, matches `origin/main` | `995cb35` (`v0.1.0`) | Published v0.1.0 release (PR #5 ready to merge) |
| `feature/github-sync-v0.2` | Active development branch (PR #5) | `664eeda` (+ live-test evidence & release prep) | Holds v0.2 GitHub sync, PR #6 audit fixes, `docs/project/`, and PR #11 onboarding docs |
| `audit/v0.2-release-review` | Merged via PR #6 | `0a2065f` | PR #6 merged into `feature/github-sync-v0.2` (`c57ddd4`) |
| `docs/researcher-onboarding-and-adoption` | Merged via PR #11 | `e40e300` | PR #11 merged into `feature/github-sync-v0.2` (`664eeda`) |
| PR #5 (`feature/github-sync-v0.2` -> `main`) | **Ready to merge** | [PR #5](https://github.com/mahsagoli91/ai-research-orchestrator/pull/5) | All pre-merge gates passed including disposable live GitHub test |

## GitHub Issues

- **Closed:** [#2](https://github.com/mahsagoli91/ai-research-orchestrator/issues/2) (`v0.1.0` release checklist completed)
- **Open (v0.2 / Pilot):** [#3](https://github.com/mahsagoli91/ai-research-orchestrator/issues/3) (pilot feedback), [#4](https://github.com/mahsagoli91/ai-research-orchestrator/issues/4) (v0.2 GitHub sync — updated with audit/CI/packaging status)
- **Open (Post-v0.2 Roadmap / Good First Issues):** [#7](https://github.com/mahsagoli91/ai-research-orchestrator/issues/7) (`research doctor`), [#8](https://github.com/mahsagoli91/ai-research-orchestrator/issues/8) (v0.3 proof-gated `approve`), [#9](https://github.com/mahsagoli91/ai-research-orchestrator/issues/9) (reproducible computational experiment manifest example), [#10](https://github.com/mahsagoli91/ai-research-orchestrator/issues/10) (CLI ergonomics)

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
- **GitHub `pypi` Environment:** Verified via API on 2026-12-06: `required_reviewers: [mahsagoli91]` (`prevent_self_review: false`), `custom_branch_policies: true` restricted to `main`.
- **Clean-Room Packaging & Compatibility (`c57ddd4`, re-verified at `664eeda` wheel build):**
  - `python -m build` + `twine check --strict dist/*` passed (`0.2.0a1` wheel: 17 members, SPDX `MIT`, `LICENSE` + `NOTICE.md`).
  - Rebuilding wheel from sdist produced identical member names and uncompressed bytes.
  - Isolated wheel install (`--no-index`, `python -I`, `PYTHONPATH` unset) passed all tests and demos.
  - `v0.1.0` backward compatibility verified.

## Remaining Release / Account Items

1. **Merge PR #5 into `main` & verify `main` CI/artifacts + tag `v0.2.0a1`** (Authorized; in progress).
2. **Account-Level Advisory (Owner action if desired):** `main` branch protection and repository rulesets are currently unset; PyPI-side Trusted Publisher tuple must be confirmed directly on PyPI.
3. **PyPI Publication (`v0.2.0a1`):** Intentionally stopped prior to publication; awaits explicit owner dispatch/approval.

## Security & Architectural Boundaries

- No automated GitHub writes across independent workspaces share an exclusive lock; GitHub's REST issue creation endpoint provides no conditional-create idempotency key, so two separate workspaces can race. Single authoritative workspace per repository/alias is required.
- Local SQLite database and ResearchProof ledgers are unencrypted and rely on local OS permissions; reviewer labels are unauthenticated workflow identifiers.
- Public records here contain synthetic fixtures and sanitized metadata only.
