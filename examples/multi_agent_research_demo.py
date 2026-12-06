"""Reproducible synthetic multi-agent academic research demonstration.

Simulates a non-confidential numerical study where:
1. A lead researcher initializes a workspace, creates a task, and saves an exact prompt.
2. Agent A (e.g. Claude Code) starts the task, writes partial synthetic results, and records
   a structured `waiting` handoff when interrupted by a session limit.
3. Agent B (e.g. OpenAI Codex) resumes the exact prompt and continuation context, completes
   the synthetic experiment script output, verifies a clean tree, and records a `review` handoff.
4. Reviewer C independently inspects the handoff and ResearchProof evidence ledger and records
   a passing review (demonstrating self-review rejection first).
5. Lead Researcher D records final approval after verifying both task reviews and the
   ResearchProof audit pass.

All data, identifiers, and reviewer labels are synthetic for evaluation only.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from research_orchestrator.cli import main


def run() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        prompt_file = root / "prompt.txt"
        prompt_file.write_text(
            "Compute the mean of synthetic measurements [10, 20, 30] and write results.csv.\n"
            "Do not approve without an independent verification pass.\n",
            encoding="utf-8",
        )

        def call(*args: str, expected: int = 0) -> None:
            code = main(["--root", str(root), *args])
            if code != expected:
                raise RuntimeError(f"Command {args!r} exited {code}, expected {expected}")

        # 1. Initialize workspace and task specification
        call("init")
        call(
            "task", "create", "EXP-1",
            "--title", "Synthetic mean calculation",
            "--project", "Synthetic Benchmark Study",
            "--objective", "Compute sample mean of [10, 20, 30] and record reproducible evidence",
            "--acceptance", "CSV artifact matches mean=20.0, ResearchProof passes, separate review passes",
        )
        call("prompt", "save", "EXP-1", "--file", str(prompt_file), "--author", "researcher-d")

        # 2. Agent A starts and is interrupted mid-task
        call("task", "start", "EXP-1", "--agent", "agent-a-claude")
        waiting_handoff = root / "handoff-waiting.json"
        waiting_handoff.write_text(
            json.dumps({
                "agent": "agent-a-claude",
                "prompt_revision": 1,
                "status": "waiting",
                "last_action": "Validated synthetic input measurements [10, 20, 30].",
                "remaining_work": "Write results.csv, compute mean, and prepare ResearchProof ledger.",
                "continuation_prompt": "Compute mean of [10, 20, 30], write results.csv, and submit review handoff.",
                "expected_deliverables": "results.csv and claims.json",
                "next_action": "Resume with second coding agent",
                "blocker": "Simulated context/usage limit reached",
                "resume_at": "2026-12-06T12:00:00Z",
                "next_agent": "agent-b-codex",
                "uncommitted_changes": "none",
            }),
            encoding="utf-8",
        )
        call("handoff", "save", "EXP-1", "--file", str(waiting_handoff))

        # 3. Agent B resumes from durable state and produces deliverables + ResearchProof evidence
        call("resume", "EXP-1", "--format", "json")
        call("task", "start", "EXP-1", "--agent", "agent-b-codex")

        measurements = [10, 20, 30]
        mean_value = sum(measurements) / len(measurements)
        evidence_dir = root / "evidence"
        evidence_dir.mkdir()
        csv_file = evidence_dir / "results.csv"
        csv_file.write_text(f"values,mean\n\"10,20,30\",{mean_value:.1f}\n", encoding="utf-8")

        ledger_file = root / "claims.json"
        ledger_file.write_text(
            json.dumps({
                "schema": 1,
                "claims": [{
                    "id": "C-MEAN",
                    "statement": "The arithmetic mean of synthetic measurements [10, 20, 30] is 20.0.",
                    "evidence": ["evidence/results.csv"],
                    "reviews": [],
                }],
            }, indent=2),
            encoding="utf-8",
        )

        review_handoff = root / "handoff-review.json"
        review_handoff.write_text(
            json.dumps({
                "agent": "agent-b-codex",
                "prompt_revision": 1,
                "status": "review",
                "last_action": "Computed mean=20.0, wrote evidence/results.csv and claims.json.",
                "remaining_work": "Independent review of results.csv and claims.json, then researcher approval.",
                "continuation_prompt": "Verify mean of [10, 20, 30] == 20.0 against evidence/results.csv.",
                "expected_deliverables": "Verified results.csv and passing ResearchProof audit",
                "next_action": "Independent review by reviewer-c",
                "uncommitted_changes": "none",
            }),
            encoding="utf-8",
        )
        call("handoff", "save", "EXP-1", "--file", str(review_handoff))

        # 4. Enforce separation of duties: implementing agents cannot self-review
        call(
            "verify", "EXP-1",
            "--handoff-id", "2",
            "--reviewer", "agent-a-claude",
            "--decision", "pass",
            "--note", "Self-review attempt should fail",
            expected=2,
        )
        call(
            "verify", "EXP-1",
            "--handoff-id", "2",
            "--reviewer", "agent-b-codex",
            "--decision", "pass",
            "--note", "Self-review attempt should fail",
            expected=2,
        )

        # Separate reviewer checks both the arithmetic/CSV and records a ResearchProof human pass
        assert mean_value == 20.0
        assert main(["proof", "audit", str(ledger_file)]) == 1
        assert main([
            "proof", "record", str(ledger_file), "C-MEAN",
            "--reviewer", "reviewer-c",
            "--kind", "human",
            "--decision", "pass",
            "--note", "Synthetic arithmetic check: (10+20+30)/3 = 20.0 in evidence/results.csv",
        ]) == 0
        assert main(["proof", "audit", str(ledger_file), "--require-human"]) == 0

        call(
            "verify", "EXP-1",
            "--handoff-id", "2",
            "--reviewer", "reviewer-c",
            "--decision", "pass",
            "--note", "Independently verified results.csv and ResearchProof ledger.",
        )

        # 5. Researcher approves after independent review and evidence audit pass
        call(
            "approve", "EXP-1",
            "--handoff-id", "2",
            "--researcher", "researcher-d",
            "--note", "Accepted synthetic demonstration deliverables.",
        )
        call("status")
        call("history", "EXP-1")
        print("Multi-agent synthetic research demonstration passed.")


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print(f"Demo failed: {exc}", file=sys.stderr)
        sys.exit(1)
