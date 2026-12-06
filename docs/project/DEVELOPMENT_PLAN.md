# Development Plan

## Milestone 1 — v0.1.0 (Completed)
- Local-first SQLite task/prompt/handoff/review/approval workflow (`research`).
- Bundled ResearchProof SHA-256 claim and evidence audit ledger (`researchproof` / `research proof`).
- Heuristic `privacy-scan` for publication staging trees.
- Released to PyPI as `0.1.0` (`995cb35`).

## Milestone 2 — v0.2.0 Stabilization & Release (Release-Ready)
- Opt-in one-way GitHub Issues and Projects V2 status export (`github plan`, `github reconcile`, `github apply`) with opaque UUID hex aliases and SHA-256 approval digests.
- Integrated PR #6 independent audit fixes (A01–A13), PR #11 researcher onboarding docs and multi-agent demo, live disposable GitHub integration verification, and `pypi` environment verification (`v0.2.0a1` preserved as an unpublished historical checkpoint).
- **Remaining owner action:** Trigger `Publish to PyPI` for `v0.2.0` and approve `pypi` environment deployment.

## Milestone 3 — Researcher Adoption & Multi-Agent Ergonomics (Completed for v0.2.0)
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
