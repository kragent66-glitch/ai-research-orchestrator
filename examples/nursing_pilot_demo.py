"""Synthetic cross-border nursing workforce research pilot (Milestone F).

Demonstrates an end-to-end unattended dependency DAG with simulated usage-limit
failover, parallel Git worktree isolation, independent cross-provider review,
ResearchProof claim auditing, and an overnight report using 100% synthetic data.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import tempfile

from research_orchestrator.adapters import AgentRunRequest, AgentRunResult, ExecutionOutcome, SimulatedAdapter
from research_orchestrator.policy import ExecutionPolicy
from research_orchestrator.reporting import format_overnight_report
from research_orchestrator.runtime_state import add_dependency, configure_agent, configure_task
from research_orchestrator.scheduler import AutonomousScheduler
from research_orchestrator.store import Store


class PilotClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 6, 23, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def run_pilot(work_root: Path | None = None) -> dict:
    temp_ctx = tempfile.TemporaryDirectory() if work_root is None else None
    root = Path(temp_ctx.name) if temp_ctx is not None else work_root
    try:
        _git(root, "init")
        _git(root, "config", "user.name", "Synthetic Pilot Runner")
        _git(root, "config", "user.email", "pilot" + "@" + "example.invalid")
        (root / "README.md").write_text("# Synthetic Cross-Border Nursing Workforce Pilot\n", encoding="utf-8")
        _git(root, "add", "README.md")
        _git(root, "commit", "-m", "Initial synthetic pilot repository")

        store = Store(root)
        store.init()

        configure_agent(store, "claude", enabled=True, quota_group="anthropic-claude-subscription", task_preferences=["literature_review", "mathematical_analysis", "verification"])
        configure_agent(store, "codex", enabled=True, quota_group="openai-chatgpt-subscription", task_preferences=["software_implementation", "numerical_experiments", "verification"])
        configure_agent(store, "verifier", adapter="codex", enabled=True, quota_group="openai-qa-pool", task_preferences=["verification"])

        tasks = [
            ("NURS-LIT", "Synthetic credentialing & mobility framing", "Prepare synthetic regulatory parameter table.", "Deliver notes/licensing_framework.md"),
            ("NURS-MODEL", "Cross-border staffing & retention queue model", "Formulate synthetic Markov retention equations.", "Deliver models/retention_queue.md"),
            ("NURS-SIM", "Synthetic sensitivity sweep & ResearchProof ledger", "Compute synthetic parameter table and attach claims.json.", "Deliver results/sensitivity_summary.csv and claims.json"),
            ("NURS-POLICY", "Synthetic regional policy brief outline", "Draft parallel policy brief notes on separate branch.", "Deliver briefs/policy_outline.md"),
        ]
        for tid, title, obj, acc in tasks:
            store.create(tid, title, "Synthetic-Nursing-Workforce", obj, acc)
            store.prompt(tid, f"Synthetic pilot prompt for {tid}: {obj}", "principal-investigator")

        add_dependency(store, "NURS-MODEL", "NURS-LIT")
        add_dependency(store, "NURS-SIM", "NURS-MODEL")
        add_dependency(store, "NURS-POLICY", "NURS-LIT")

        configure_task(store, "NURS-LIT", priority=90, task_type="literature_review", preferred_agents=["claude"])
        configure_task(store, "NURS-MODEL", priority=80, task_type="mathematical_analysis", preferred_agents=["claude"])
        configure_task(store, "NURS-SIM", priority=70, task_type="numerical_experiments", preferred_agents=["codex"])
        configure_task(store, "NURS-POLICY", priority=70, task_type="literature_review", preferred_agents=["claude"])

        state = {"model_claude_hit_limit": False}

        def claude_handler(req: AgentRunRequest) -> AgentRunResult:
            if req.role == "review":
                return AgentRunResult(
                    outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-claude-rev",
                    final_output='<<<ARO_REVIEW_JSON>>>\n{"decision":"pass","note":"Synthetic assumptions and ResearchProof counts verified independently"}\n<<<END_ARO_REVIEW_JSON>>>',
                )
            if req.task_id == "NURS-LIT":
                d = req.cwd / "notes"
                d.mkdir(parents=True, exist_ok=True)
                (d / "licensing_framework.md").write_text("# Synthetic Regulatory Parameters\n- Mutual recognition lag lambda_r in [0.1, 0.4]\n", encoding="utf-8")
                return AgentRunResult(outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-claude-lit", final_output="Completed licensing framing.")
            if req.task_id == "NURS-MODEL" and not state["model_claude_hit_limit"]:
                state["model_claude_hit_limit"] = True
                d = req.cwd / "models"
                d.mkdir(parents=True, exist_ok=True)
                (d / "retention_queue.md").write_text("# Partial Synthetic Derivation\nState equations initialized; sensitivity bounds pending.\n", encoding="utf-8")
                return AgentRunResult(
                    outcome=ExecutionOutcome.USAGE_LIMIT, exit_code=1, session_id="sim-claude-mod",
                    reset_at="2026-12-07T04:00:00+00:00",
                    error_message="Simulated session limit reached · resets 2026-12-07T04:00:00Z",
                )
            if req.task_id == "NURS-POLICY":
                d = req.cwd / "briefs"
                d.mkdir(parents=True, exist_ok=True)
                (d / "policy_outline.md").write_text("# Synthetic Policy Brief\nCross-border onboarding bottlenecks (synthetic scenario).\n", encoding="utf-8")
                return AgentRunResult(outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-claude-pol", final_output="Completed policy brief outline.")
            return AgentRunResult(outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-claude-ok", final_output="Done")

        def codex_handler(req: AgentRunRequest) -> AgentRunResult:
            if req.role == "review":
                return AgentRunResult(
                    outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-codex-rev",
                    final_output='<<<ARO_REVIEW_JSON>>>\n{"decision":"pass","note":"Independent check passed on deliverables"}\n<<<END_ARO_REVIEW_JSON>>>',
                )
            if req.task_id == "NURS-MODEL":
                partial = req.cwd / "models" / "retention_queue.md"
                assert partial.is_file(), "Expected partial retention model preserved across failover"
                partial.write_text(
                    partial.read_text(encoding="utf-8") + "Equilibrium staffing ratio R* derived cleanly (synthetic).\n",
                    encoding="utf-8",
                )
                return AgentRunResult(outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-codex-mod", final_output="Resumed and finished retention queue model.")
            if req.task_id == "NURS-SIM":
                res_dir = req.cwd / "results"
                res_dir.mkdir(parents=True, exist_ok=True)
                csv_path = res_dir / "sensitivity_summary.csv"
                csv_path.write_text("recognition_rate,synthetic_vacancy_index\n0.2,0.18\n0.5,0.11\n", encoding="utf-8")
                ledger = {
                    "schema": 1,
                    "claims": [
                        {
                            "id": "C-SYN-1",
                            "statement": "Higher mutual-recognition rate reduces synthetic vacancy index.",
                            "evidence": ["results/sensitivity_summary.csv"],
                            "reviews": [],
                        }
                    ],
                }
                (req.cwd / "claims.json").write_text(json.dumps(ledger, indent=2), encoding="utf-8")
                return AgentRunResult(outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-codex-sim", final_output="Generated synthetic sensitivity table and ResearchProof ledger.")
            return AgentRunResult(outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-codex-ok", final_output="Done")

        def verifier_handler(req: AgentRunRequest) -> AgentRunResult:
            return AgentRunResult(
                outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-ver-1",
                final_output='<<<ARO_REVIEW_JSON>>>\n{"decision":"pass","note":"Third-agent independent verification passed"}\n<<<END_ARO_REVIEW_JSON>>>',
            )

        clock = PilotClock()
        sched = AutonomousScheduler(
            store,
            ExecutionPolicy(subscription_only=True, max_concurrency=2, workspace_isolation="worktree"),
            adapter_overrides={
                "claude": SimulatedAdapter("claude", quota_group="anthropic-claude-subscription", handler=claude_handler),
                "codex": SimulatedAdapter("codex", quota_group="openai-chatgpt-subscription", handler=codex_handler),
                "verifier": SimulatedAdapter("verifier", quota_group="openai-qa-pool", handler=verifier_handler),
            },
            clock=clock,
            sleep_fn=clock.sleep,
            install_signals=False,
        )
        return sched.run(max_cycles=30)
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


if __name__ == "__main__":
    rep = run_pilot()
    print(format_overnight_report(rep))
