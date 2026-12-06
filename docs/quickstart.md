# Five-Minute Researcher Quick Start

This guide helps you track a research task across AI coding assistants (Claude Code, Codex, Antigravity, Gemini, ChatGPT) and human reviewers without losing the exact prompt, intermediate progress, or verification evidence.

No programming framework or cloud account is required—just Python 3.10+.

## 1. Install in an isolated environment

```sh
python -m venv .venv
# macOS / Linux:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

python -m pip install ai-research-orchestrator==0.1.0
research --version
```

*(If installing `0.2.0` from a source checkout prior to PyPI publication—or when testing unreleased changes—run `python -m pip install .` from the repository root; once published, install `ai-research-orchestrator==0.2.0`.)*

## 2. Initialize a private workspace

Choose the folder for your research project. Everything you record stays locally in `.research/state.sqlite3`, protected by `.research/.gitignore`.

```sh
research --root my-study init
```

## 3. Define one task and save the exact prompt

Create a task with a clear objective and acceptance criteria, then store the exact prompt text from a file (so formatting and line breaks are preserved verbatim):

```sh
research --root my-study task create LIT-1 \
  --title "Check regression table consistency" \
  --project "Demo Study" \
  --objective "Verify Table 2 values match scripts/fit.py output" \
  --acceptance "Exact numerical match and independent human check"

cat <<'EOF' > prompt.txt
Inspect scripts/fit.py and verify every coefficient in Table 2.
Do not edit the manuscript directly; write a short verification note.
EOF

research --root my-study prompt save LIT-1 --file prompt.txt --author researcher-a
```

## 4. Start with Agent A, then hand off when interrupted

Suppose Agent A hits a usage limit or needs to pause:

```sh
research --root my-study task start LIT-1 --agent claude-session-1
```

Save a structured handoff (`handoff-waiting.json`) before switching tools:

```json
{
  "agent": "claude-session-1",
  "prompt_revision": 1,
  "status": "waiting",
  "last_action": "Checked rows 1-3 of Table 2 against fit.py.",
  "remaining_work": "Check rows 4-6 and confirm standard errors.",
  "continuation_prompt": "Verify rows 4-6 of Table 2 against scripts/fit.py and submit a review handoff.",
  "expected_deliverables": "Verification note covering all rows",
  "next_action": "Resume with a second agent session",
  "blocker": "Session usage limit reached",
  "next_agent": "codex-session-2",
  "uncommitted_changes": "none"
}
```

```sh
research --root my-study handoff save LIT-1 --file handoff-waiting.json
```

## 5. Resume cleanly in Agent B

When a new session starts (in any AI tool or by a human collaborator), read the exact specification and continuation prompt:

```sh
research --root my-study resume LIT-1
```

Assign the new agent and submit a `review` handoff once `uncommitted_changes` is `"none"`:

```sh
research --root my-study task start LIT-1 --agent codex-session-2
research --root my-study handoff save LIT-1 --file handoff-review.json
```

## 6. Record independent review and researcher approval

The toolkit rejects self-review (`verify` refuses any reviewer label matching an implementing agent in the current prompt revision) and blocks `approve` until a passing review exists for that exact handoff ID:

```sh
research --root my-study verify LIT-1 \
  --handoff-id 2 \
  --reviewer reviewer-c \
  --decision pass \
  --note "Checked all six rows independently against scripts/fit.py output."

research --root my-study approve LIT-1 \
  --handoff-id 2 \
  --researcher lead-researcher \
  --note "Verified deliverables and approved task."
```

> **Important:** `verify` and `approve` record your decisions; they do not prove mathematical or scientific correctness. Always inspect files and outputs yourself.

## 7. Next steps

- Run `research --root my-study weekly-report` to see waiting follow-ups, deadlines, awaiting reviews, and stale tasks.
- Pair deliverables with SHA-256 evidence fingerprints via [ResearchProof](researchproof.md).
- Coordinate multiple AI tools using the copy-ready prompts in [Agent onboarding](agent-onboarding.md).
