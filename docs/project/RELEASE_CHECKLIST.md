# Release Checklist — v0.2.0a1

## Pre-Merge & Pre-Release Gates

- [x] Audit PR #6 (`audit/v0.2-release-review`) verified and merged into `feature/github-sync-v0.2` (`c57ddd4`).
- [x] Full automated suite passes (`125/125` tests, `examples/demo.py`, zero skips).
- [x] Clean-room `python -m build`, `twine check --strict dist/*`, isolated wheel test, and sdist-to-wheel payload match pass.
- [x] `v0.1.0` workspace & ResearchProof ledger backward compatibility verified.
- [x] Publication privacy scan (`research privacy-scan`) reports 0 findings on exported tree.
- [ ] **Disposable live GitHub test executed** (Owner authorization required — see below).
- [ ] **GitHub `pypi` environment hardened** (Owner action required — see below).
- [ ] **PR #5 merged into `main`** and hosted CI verified green on merged `main` commit.
- [ ] **Explicit PyPI publication authorization** from repository owner.

## Owner Action 1: Disposable Live GitHub Test Authorization

To close the live integration gate without touching any real academic project or production dashboard, provide or authorize:

1. **Disposable GitHub repository:** An empty dedicated test repository (recommended `private` first, e.g. `mahsagoli91/aro-sync-sandbox`), with **Issues enabled**.
2. **Disposable Projects V2 board:** A dedicated board owned by the same authorized user/org, with a single-select field named `Research status` containing exactly six options: `draft`, `ready`, `running`, `waiting`, `review`, `approved` (with default board workflows initially disabled).
3. **Least-privilege disposable token (`GITHUB_TOKEN`):**
   - For Issues-only: Repository `Metadata: read` + `Issues: read/write` scoped solely to the disposable repository.
   - For Projects V2: Classic PAT `project` scope (or `repo` + `project` if private repo) or an org-scoped token/app installation covering both the disposable repo and board.
4. **Cleanup permission:** Confirm whether the test issues/board items may remain archived/closed or should be manually deleted by the owner afterward.

Run procedure: [LIVE_INTEGRATION_TEST_PLAN.md](../audit-v0.2-independent/LIVE_INTEGRATION_TEST_PLAN.md).

## Owner Action 2: Harden `pypi` Environment & Trusted Publisher

Read-only API inspection (`gh api repos/mahsagoli91/ai-research-orchestrator/environments`) on 2026-12-06 observed:
- `name`: `pypi`
- `protection_rules`: `[]`
- `deployment_branch_policy`: `null`

Before running `Publish to PyPI`:
1. In GitHub **Settings -> Environments -> `pypi`**:
   - Enable **Required reviewers** (add maintainer/trusted reviewer).
   - Set **Deployment branches and tags** to **Selected branches and tags** -> allow only `main`.
   - Disable administrator bypass if available.
2. On PyPI (`ai-research-orchestrator` -> Manage -> Publishing), verify the Trusted Publisher tuple matches:
   - Owner: `mahsagoli91`
   - Repository: `ai-research-orchestrator`
   - Workflow: `publish.yml`
   - Environment: `pypi`

## Post-Approval Tag & Publication Steps (Only After Gates & Explicit Authorization)

1. Verify `main` is at the merged, CI-green commit (`COMMIT_SHA=$(git rev-parse main)`).
2. Create signed/annotated tag:
   ```sh
   git tag -a v0.2.0a1 "$COMMIT_SHA" -m "ai-research-orchestrator v0.2.0a1"
   git push origin v0.2.0a1
   ```
3. Create GitHub **Pre-release** for `v0.2.0a1` using the draft notes below.
4. Trigger **Actions -> Publish to PyPI -> Run workflow** from branch `main` with:
   - `release_tag`: `v0.2.0a1`
   - `reviewed_commit`: `<exact 40-char SHA of main>`
5. Inspect built artifacts/logs, approve the `pypi` environment deployment, then verify in a fresh venv:
   ```sh
   python -m pip install --pre ai-research-orchestrator==0.2.0a1
   research --version
   ```

## Draft Release Notes (`v0.2.0a1`)

> **v0.2.0a1 (Alpha Pre-Release)**
>
> Opt-in, local-first status export to GitHub Issues and Projects V2, plus security, concurrency, and workspace-privacy hardening.
>
> ### Highlights
> - **Opt-in GitHub Issues & Projects V2 export:** `research github plan`, `reconcile`, and `apply` export only explicitly configured opaque task aliases and workflow states (`draft`, `ready`, `running`, `waiting`, `review`, `approved`) after SHA-256 dry-run approval. No local titles, prompts, handoffs, evidence, or notes leave the workspace.
> - **Durable issue association & recovery:** Local `github_issues` SQLite table binds repository ID and alias to verified issue number/node ID, commits pending create intent before `POST`, enforces single-workspace OS locking (`github-sync.lock`), and requires explicit `github reconcile` on ambiguous outcomes.
> - **Workspace & ledger hardening:** `research init` repairs incomplete `.research/.gitignore` rules before creating/opening SQLite and warns (without leaking filenames) if Git already indexes `.research/` payloads. ResearchProof adds exclusive writer locking, stale-snapshot rejection, physical file deduplication, and portable filename checks.
> - **Release & packaging:** Added SPDX `MIT` metadata, updated Trusted Publishing workflow (`pypa/gh-action-pypi-publish` v1.14.3) with `reviewed_commit` and distribution checksum verification, and verified backward compatibility with `v0.1.0` workspaces.
>
> **Note:** Alpha pre-release for evaluation. Use one authoritative local workspace per synchronized repository/alias.
