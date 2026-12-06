# Project Status

**Updated:** 2026-12-06  
**Project:** `mahsagoli91/ai-research-orchestrator`  
**Released PyPI Version:** `0.1.0` (MIT)  
**Active Development Version:** `0.2.0a1`

## Branches and Pull Requests

| Item | State | Reference | Notes |
|---|---|---|---|
| `main` | Clean, matches `origin/main` | `995cb35` (`v0.1.0`) | Published v0.1.0 release |
| `feature/github-sync-v0.2` | Active development branch (PR #5) | `e592327` (+ updated records) | Holds v0.2 GitHub sync, integrated PR #6 audit fixes, and `docs/project/` |
| `audit/v0.2-release-review` | Merged via PR #6 | `0a2065f` | PR #6 marked ready and merged into `feature/github-sync-v0.2` (`c57ddd4`) after 7/7 CI pass |
| `docs/researcher-onboarding-and-adoption` | Open PR #11 -> `feature/github-sync-v0.2` | `bfbd60f` | Adds researcher quickstart, multi-agent onboarding, troubleshooting, architecture, outreach draft, issue templates, and `examples/multi_agent_research_demo.py` (126/126 tests; 7/7 CI pass) |
| PR #5 (`feature/github-sync-v0.2` -> `main`) | **Open (Held on live-test gate)** | [PR #5](https://github.com/mahsagoli91/ai-research-orchestrator/pull/5) | Do not merge into `main` until authorized disposable live GitHub test passes |

## GitHub Issues

- **Closed:** [#2](https://github.com/mahsagoli91/ai-research-orchestrator/issues/2) (`v0.1.0` release checklist completed)
- **Open (v0.2 / Pilot):** [#3](https://github.com/mahsagoli91/ai-research-orchestrator/issues/3) (pilot feedback), [#4](https://github.com/mahsagoli91/ai-research-orchestrator/issues/4) (v0.2 GitHub sync — updated with audit/CI/packaging status)
- **Open (Post-v0.2 Roadmap / Good First Issues):** [#7](https://github.com/mahsagoli91/ai-research-orchestrator/issues/7) (`research doctor`), [#8](https://github.com/mahsagoli91/ai-research-orchestrator/issues/8) (v0.3 proof-gated `approve`), [#9](https://github.com/mahsagoli91/ai-research-orchestrator/issues/9) (reproducible computational experiment manifest example), [#10](https://github.com/mahsagoli91/ai-research-orchestrator/issues/10) (CLI ergonomics)

## Verified Checks (as of `c57ddd4`)

- **Local Unit Tests:** 125/125 passed (`PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v`), including HTTP/GraphQL Projects V2 round-trip, `NoRedirect`, and `MAX_BYTES` response-limit tests.
- **Synthetic End-to-End Demo:** `examples/demo.py` passed.
- **Privacy Scan:** `research privacy-scan` on clean source export scanned 57 files with 0 findings.
- **Hosted CI:**
  - `audit/v0.2-release-review` @ `0a2065f`: 7/7 jobs passed (`47673535204` PR, `47673529634` push).
  - `feature/github-sync-v0.2` @ `c57ddd4`: 7/7 jobs passed (`47673700412` PR, `47673696123` push).
  - `feature/github-sync-v0.2` @ `e592327`: 7/7 jobs passed (`47673912675` PR, `47673907713` push).
  - `docs/researcher-onboarding-and-adoption` @ `bfbd60f` (PR #11): 7/7 jobs passed (`47674286303` PR, `47674281457` push).
- **Clean-Room Packaging & Compatibility (`c57ddd4`):**
  - `python -m build` + `twine check --strict dist/*` passed (`0.2.0a1` wheel: 17 members, SPDX `MIT`, `LICENSE` + `NOTICE.md`).
  - Rebuilding wheel from sdist produced identical member names and uncompressed bytes.
  - Isolated wheel install (`--no-index`, `python -I`, `PYTHONPATH` unset) passed all 125 tests, `examples/demo.py`, `research --version` (`0.2.0a1`), and `researchproof --help`.
  - `v0.1.0` backward compatibility verified: workspace and ResearchProof ledger created by PyPI `ai-research-orchestrator==0.1.0` remained usable under `0.2.0a1` and readable back under `0.1.0`.

## Remaining Release Blockers

1. **Authorized Disposable Live GitHub Test:** Requires owner authorization of a dedicated disposable GitHub repository and Projects V2 board per [LIVE_INTEGRATION_TEST_PLAN.md](../audit-v0.2-independent/LIVE_INTEGRATION_TEST_PLAN.md).
2. **GitHub `pypi` Environment Protection:** Read-only inspection on 2026-12-06 observed `protection_rules: []` and `deployment_branch_policy: null` on the `pypi` environment. Owner must restrict deployments to `main` and configure required reviewers before any PyPI release.
3. **Maintainer Sign-off & PyPI Publication Authorization:** Explicit owner review/approval of PR #5 and subsequent authorization to tag and publish `0.2.0a1`.

## Security & Architectural Boundaries

- No automated GitHub writes across independent workspaces share an exclusive lock; GitHub's REST issue creation endpoint provides no conditional-create idempotency key, so two separate workspaces can race. Single authoritative workspace per repository/alias is required.
- Local SQLite database and ResearchProof ledgers are unencrypted and rely on local OS permissions; reviewer labels are unauthenticated workflow identifiers.
- Public records here contain synthetic fixtures and sanitized metadata only.
