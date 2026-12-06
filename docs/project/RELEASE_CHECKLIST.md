# Release Checklist — v0.2.0

## Pre-Merge & Pre-Release Gates

- [x] Audit PR #6 (`audit/v0.2-release-review`) verified and merged into `feature/github-sync-v0.2` (`c57ddd4`).
- [x] Researcher onboarding PR #11 merged into `feature/github-sync-v0.2` (`664eeda`).
- [x] Full automated suite passes (`126/126` tests, both demos, zero skips).
- [x] Clean-room `python -m build`, `twine check --strict dist/*`, isolated wheel test, and sdist-to-wheel payload match pass.
- [x] `v0.1.0` workspace & ResearchProof ledger backward compatibility verified.
- [x] Publication privacy scan (`research privacy-scan`) reports 0 findings on exported tree.
- [x] **Disposable live GitHub test executed** (`2026-12-06`, see [LIVE_INTEGRATION_EVIDENCE.md](../audit-v0.2-independent/LIVE_INTEGRATION_EVIDENCE.md)).
- [x] **GitHub `pypi` environment hardened & verified** (`required_reviewers: [mahsagoli91]`, branch policy restricted to `main`).
- [x] **PR #5 merged into `main` (`ce856510480d794082fbd21067b0eeb39995e337`)** and `v0.2.0a1` (`8df3c2a1095660af36dad85c1d0557c5f2ef3a02`) preserved as an unpublished historical checkpoint.
- [x] **Version `0.2.0` merged to `main` (`6b6ec3faf98c8cee97babce117a8d3ddf456b177`)**, hosted CI (`47689606120`) & clean-room `0.2.0` artifacts verified, annotated tag `v0.2.0` (`38a92cda56f151964ef9550020a7a139e3128227`) pushed, and draft GitHub release created.
- [ ] **Explicit PyPI publication authorization & trigger** from repository owner.

## Live Integration Test & Environment Status (Verified 2026-12-06)

1. **Disposable Live Integration Test:** Completed against an owner-authorized private disposable repository and private Projects V2 board (private identifiers omitted from public records). See [LIVE_INTEGRATION_EVIDENCE.md](../audit-v0.2-independent/LIVE_INTEGRATION_EVIDENCE.md).
2. **GitHub `pypi` Environment Protections:** Verified via API:
   - `name`: `pypi`
   - `required_reviewers`: `mahsagoli91` (`prevent_self_review: false`, appropriate for single-maintainer approval)
   - `deployment_branch_policy`: `custom_branch_policies: true`, restricted strictly to `main`.
3. **Owner Account-Level Items for Awareness:**
   - Repository `main` branch currently has no branch protection or ruleset configured (`HTTP 404` / `[]`).
   - PyPI-side Trusted Publisher tuple (`mahsagoli91/ai-research-orchestrator`, `publish.yml`, `pypi`) must be confirmed on PyPI directly.

## Post-Approval Tag & Publication Steps (`v0.2.0`)

Annotated tag `v0.2.0` (`38a92cda56f151964ef9550020a7a139e3128227`) points to reviewed commit `6b6ec3faf98c8cee97babce117a8d3ddf456b177`, and the draft GitHub release is prepared (`https://github.com/mahsagoli91/ai-research-orchestrator/releases/tag/untagged-d71e44e2826888894272`). To publish:

1. Under **Actions -> Publish to PyPI -> Run workflow**, select branch `main` and enter:
   - `release_tag`: `v0.2.0`
   - `reviewed_commit`: `6b6ec3faf98c8cee97babce117a8d3ddf456b177`
2. Inspect the `build` job artifacts/checksums and approve the `pypi` environment deployment.
3. Verify installation in a fresh venv and publish the draft GitHub release:
   ```sh
   python -m pip install ai-research-orchestrator==0.2.0
   research --version
   ```

## Draft Release Notes (`v0.2.0`)

> **v0.2.0**
>
> Opt-in, local-first status export to GitHub Issues and Projects V2, plus security, concurrency, workspace-privacy hardening, and researcher onboarding documentation.
>
> ### Highlights
> - **Opt-in GitHub Issues & Projects V2 export:** `research github plan`, `reconcile`, and `apply` export only explicitly configured opaque task aliases and workflow states (`draft`, `ready`, `running`, `waiting`, `review`, `approved`) after SHA-256 dry-run approval. No local titles, prompts, handoffs, evidence, or notes leave the workspace.
> - **Durable issue association & recovery:** Local `github_issues` SQLite table binds repository ID and alias to verified issue number/node ID, commits pending create intent before `POST`, enforces single-workspace OS locking (`github-sync.lock`), and requires explicit `github reconcile` on ambiguous outcomes.
> - **Workspace & ledger hardening:** `research init` repairs incomplete `.research/.gitignore` rules before creating/opening SQLite and warns (without leaking filenames) if Git already indexes `.research/` payloads. ResearchProof adds exclusive writer locking, stale-snapshot rejection, physical file deduplication, and portable filename checks.
> - **Researcher adoption & documentation:** Added 5-minute quick start, multi-agent onboarding guide, troubleshooting/recovery guide, architecture overview, and `examples/multi_agent_research_demo.py`.
> - **Release & packaging:** Added SPDX `MIT` metadata, updated Trusted Publishing workflow (`pypa/gh-action-pypi-publish` v1.14.3) with `reviewed_commit` and distribution checksum verification, verified `v0.1.0` backward compatibility, and completed disposable live GitHub API verification.
>
> **Note:** Alpha-stage software (`Development Status :: 3 - Alpha`). Use one authoritative local workspace per synchronized repository/alias.

---

## Upcoming `v0.3.0` Release Gates (`0.3.0.dev0` Active Track)

- [x] Provider compatibility matrix ([provider-compatibility.md](../provider-compatibility.md)) verified.
- [x] Deterministic autonomous scheduler, subscription-only billing preflight, failover, Git worktrees, crash recovery, and `overnight-report` implemented.
- [x] Complete simulated failure suite + regression tests (`150/150` tests pass), synthetic nursing pilot (`examples/nursing_pilot_demo.py`), and bounded live `claude` + `codex` subscription smoke test pass.
- [ ] Hosted cross-platform CI passes 7/7 on PR branch and `main`.
- [ ] Explicit owner review & version bump `0.3.0.dev0` -> `0.3.0` prior to creating any `v0.3.0` tag or PyPI publish.
