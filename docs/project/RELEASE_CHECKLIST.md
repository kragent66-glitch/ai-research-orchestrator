# Release Checklist — v0.2.0a1

## Pre-Merge & Pre-Release Gates

- [x] Audit PR #6 (`audit/v0.2-release-review`) verified and merged into `feature/github-sync-v0.2` (`c57ddd4`).
- [x] Researcher onboarding PR #11 merged into `feature/github-sync-v0.2` (`664eeda`).
- [x] Full automated suite passes (`126/126` tests, both demos, zero skips).
- [x] Clean-room `python -m build`, `twine check --strict dist/*`, isolated wheel test, and sdist-to-wheel payload match pass.
- [x] `v0.1.0` workspace & ResearchProof ledger backward compatibility verified.
- [x] Publication privacy scan (`research privacy-scan`) reports 0 findings on exported tree.
- [x] **Disposable live GitHub test executed** (`2026-12-06`, see [LIVE_INTEGRATION_EVIDENCE.md](../audit-v0.2-independent/LIVE_INTEGRATION_EVIDENCE.md)).
- [x] **GitHub `pypi` environment hardened & verified** (`required_reviewers: [mahsagoli91]`, branch policy restricted to `main`).
- [x] **PR #5 merged into `main` (`ce856510480d794082fbd21067b0eeb39995e337`)**, hosted CI verified green (`47677297882`), clean-room `main` artifacts verified, annotated tag `v0.2.0a1` (`8df3c2a1095660af36dad85c1d0557c5f2ef3a02`) pushed, and draft GitHub pre-release created.
- [ ] **Explicit PyPI publication authorization & trigger** from repository owner.

## Live Integration Test & Environment Status (Verified 2026-12-06)

1. **Disposable Live Integration Test:** Completed against private `mahsagoli91/ai-research-orchestrator-integration-test` (`1486005004`) and private `ARO Integration Test` (`PVT_kwHOBbO8zM4Bu2Co`). See [LIVE_INTEGRATION_EVIDENCE.md](../audit-v0.2-independent/LIVE_INTEGRATION_EVIDENCE.md).
2. **GitHub `pypi` Environment Protections:** Verified via API:
   - `name`: `pypi`
   - `required_reviewers`: `mahsagoli91` (`prevent_self_review: false`, appropriate for single-maintainer approval)
   - `deployment_branch_policy`: `custom_branch_policies: true`, restricted to `main` (`69770627`).
3. **Owner Account-Level Items for Awareness:**
   - Repository `main` branch currently has no branch protection or ruleset configured (`HTTP 404` / `[]`).
   - PyPI-side Trusted Publisher tuple (`mahsagoli91/ai-research-orchestrator`, `publish.yml`, `pypi`) must be confirmed on PyPI directly.

## Post-Approval Tag & Publication Steps (`v0.2.0a1`)

Annotated tag `v0.2.0a1` (`8df3c2a1095660af36dad85c1d0557c5f2ef3a02`) already points to reviewed commit `ce856510480d794082fbd21067b0eeb39995e337`, and a draft GitHub pre-release is prepared. To publish:

1. Under **Actions -> Publish to PyPI -> Run workflow**, select branch `main` and enter:
   - `release_tag`: `v0.2.0a1`
   - `reviewed_commit`: `ce856510480d794082fbd21067b0eeb39995e337`
2. Inspect the `build` job artifacts/checksums and approve the `pypi` environment deployment.
3. Verify installation in a fresh venv and publish the draft GitHub pre-release:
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
