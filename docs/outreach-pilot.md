# Draft Pilot Outreach & Evaluation Guide

*(Internal draft for maintainer review before sharing externally. Do not send automatically or claim unverified adoption.)*

## Short Invitation Template

**Subject:** Pilot invitation: local-first workflow tracking for multi-agent academic research (`ai-research-orchestrator`)

Hi [Colleague / Lab],

I am developing an open-source, MIT-licensed CLI toolkit called **AI Research Orchestrator** (`ai-research-orchestrator`, Python 3.10+, zero third-party dependencies) to solve a practical problem in AI-assisted research: keeping exact prompts, interrupted-session handoffs, and independent review records intact when work spans multiple sessions or tools (Claude Code, Codex, Gemini, ChatGPT, Antigravity) and human collaborators.

Key design choices:
- **Local-first & privacy-oriented:** Task specifications, prompts, handoffs, and review notes live locally in SQLite (`.research/state.sqlite3`) and are never sent to model providers or GitHub by default.
- **Explicit handoff & review gates:** Tasks cannot silently switch owners mid-run, self-reviews by implementing agent labels are rejected, and researcher approval requires a current passing review on the exact handoff ID.
- **Evidence fingerprinting (`ResearchProof`):** Links claims to SHA-256 hashes of supporting files so any edit automatically marks older reviews `stale`.

If you would like to try a 5-minute synthetic walkthrough on a non-confidential project or toy repository:
1. Repository & quick start: `https://github.com/mahsagoli91/ai-research-orchestrator`
2. Five-minute tutorial: `docs/quickstart.md`
3. Reproducible multi-agent demo: `python examples/multi_agent_research_demo.py`

Sanitized usability feedback, friction points, and bug reports are very welcome in Issue #3 (`Pilot feedback: cross-agent handoffs and local research state`). Please never post private manuscripts, credentials, or real research workspaces.

Best regards,  
[Maintainer]

## Pilot Evaluation Questions

1. Were you able to install and run `examples/multi_agent_research_demo.py` or `docs/quickstart.md` in under 5 minutes?
2. Which AI coding tools or human collaborators participated in your test workflow?
3. Where did handoff creation, `resume`, `verify`, or `researchproof` feel cumbersome or unclear?
4. Did any error message fail to explain how to recover cleanly?
5. What single improvement in v0.3 would save you the most time in real research work?
