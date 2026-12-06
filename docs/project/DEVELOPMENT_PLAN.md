# Development Plan

## Milestone 1 — v0.1.0 (Completed)
- Local-first SQLite task/prompt/handoff/review/approval workflow (`research`).
- Bundled ResearchProof SHA-256 claim and evidence audit ledger (`researchproof` / `research proof`).
- Heuristic `privacy-scan` for publication staging trees.
- Released to PyPI as `0.1.0` (`995cb35`).

## Milestone 2 — v0.2.0a1 Stabilization & Release (Current)
- Opt-in one-way GitHub Issues and Projects V2 status export (`github plan`, `github reconcile`, `github apply`) with opaque UUID hex aliases and SHA-256 approval digests.
- Integrated PR #6 independent audit fixes (A01–A13): patched `gh-action-pypi-publish` (`v1.14.3`), tag/commit and artifact checksum verification, durable `github_issues` bindings, same-workspace OS locking, `.research/.gitignore` protection + tracked-index warning, ResearchProof writer lock + physical file identity checks, and date-range validation.
- **Pending gate:** Execute live disposable GitHub Issues/Projects V2 validation, harden `pypi` environment protections, merge PR #5 into `main`, and obtain maintainer approval for `v0.2.0a1` tag/publish.

## Milestone 3 — Researcher Adoption & Multi-Agent Ergonomics (In Progress on separate branch)
- 5-minute researcher quick-start tutorial, cross-agent onboarding instructions (Claude Code, Codex, Antigravity, Gemini, ChatGPT), troubleshooting/recovery guide, architecture overview, and draft pilot evaluation guide.
- Reproducible multi-agent interrupted-handoff + ResearchProof demonstration (`examples/multi_agent_research_demo.py`).
- Issue templates and scoped post-v0.2 community/contributor issues.

## Milestone 4 — v0.3 (Proposed)
- Workspace diagnostics (`research doctor`).
- Optional ResearchProof ledger verification gate during `research approve` (`--proof-ledger`).
- Reproducible computational experiment manifest & claim-ledger example.
- CLI ergonomics: filtered `status`, `prompt diff`, and guided `handoff init` template generation.

## Later (Proposed)
- LaTeX/manuscript consistency checks, optional lightweight local web/TUI viewer (only if justified by researcher feedback), and MCP/agent-adapter utilities without adding heavy runtime dependencies.
