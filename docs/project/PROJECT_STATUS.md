# Project Status

**Updated:** 2026-12-06  
**Project:** `mahsagoli91/ai-research-orchestrator`  
**Released PyPI Version:** `0.1.0` (MIT)  
**Active Development Version:** `0.2.0a1`

## Branches and Pull Requests

| Item | State | Reference | Notes |
|---|---|---|---|
| `main` | Clean, matches `origin/main` | `995cb35` (`v0.1.0`) | Published v0.1.0 release |
| `feature/github-sync-v0.2` | Active development branch (PR #5) | `c57ddd4` (+ pending project-management docs commit) | Holds v0.2 GitHub sync + integrated PR #6 audit fixes |
| `audit/v0.2-release-review` | Merged via PR #6 | `0a2065f` | PR #6 marked ready and merged into `feature/github-sync-v0.2` after 7/7 CI pass |
| PR #5 (`feature/github-sync-v0.2` -> `main`) | **Open (Held on live-test gate)** | [PR #5](https://github.com/mahsagoli91/ai-research-orchestrator/pull/5) | Do not merge into `main` until authorized disposable live GitHub test passes |

## Verified Checks (as of `c57ddd4`)

- **Local Unit Tests:** 125/125 passed (`PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v`), including HTTP/GraphQL Projects V2 round-trip, `NoRedirect`, and `MAX_BYTES` response-limit tests.
- **Synthetic End-to-End Demo:** `examples/demo.py` passed.
- **Privacy Scan:** `research privacy-scan` on clean source export scanned 57 files with 0 findings.
- **Hosted CI (`audit/v0.2-release-review` @ `0a2065f`):** 7/7 jobs passed on both `pull_request` (run `47673535204`) and `push` (run `47673529634`) across `ubuntu-latest`, `windows-latest`, `macos-latest` (`3.10`, `3.12`) and `package`.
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
