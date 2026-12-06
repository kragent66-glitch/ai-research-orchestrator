"""Synthetic cross-border nursing workforce research pilot (Milestone F + v0.3 supervision).

Demonstrates an end-to-end unattended dependency DAG with:
- Strict capability gating (advanced_mathematical_reasoning waits for capable agent across windows)
- Cross-window automatic checkpoint resumption (Window 1 -> Window 2)
- Parallel Git worktree isolation for independent tasks
- Usage-limit failover, ResearchProof ledger verification, AI supervisor inconclusive triage,
  and explicit separation of AI-reviewed, delegated-accepted, and human-approved states.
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
from research_orchestrator.runtime_state import (
    add_dependency,
    configure_agent,
    configure_task,
    mark_quota_unavailable,
)
from research_orchestrator.scheduler import AutonomousScheduler
from research_orchestrator.store import Store


class PilotClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 2, 1, 22, 0, 0, tzinfo=timezone.utc)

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

        configure_agent(store, "claude", enabled=True, quota_group="anthropic-claude-subscription", task_preferences=["literature_review", "advanced_mathematical_reasoning", "verification"])
        configure_agent(store, "codex", enabled=True, quota_group="openai-chatgpt-subscription", task_preferences=["software_implementation", "numerical_experiments", "verification"])
        configure_agent(store, "verifier", adapter="codex", enabled=True, quota_group="openai-qa-pool", task_preferences=["verification"])
        configure_agent(store, "supervisor", adapter="claude", enabled=True, quota_group="supervisor-pool", capabilities=["supervision", "verification"], task_preferences=["supervision"])

        tasks = [
            ("NURS-LIT", "Synthetic credentialing & mobility framing", "Prepare synthetic regulatory parameter table.", "Deliver notes/licensing_framework.md"),
            ("NURS-MATH", "Cross-border staffing & retention equilibrium theorem", "Prove uniqueness of synthetic Markov staffing equilibrium.", "Deliver models/retention_theorem.md"),
            ("NURS-SIM", "Synthetic sensitivity sweep & ResearchProof ledger", "Compute synthetic parameter table and attach claims.json.", "Deliver results/sensitivity_summary.csv and claims.json"),
            ("NURS-POLICY", "Synthetic regional policy brief outline", "Draft parallel policy brief notes on separate branch.", "Deliver briefs/policy_outline.md"),
        ]
        for tid, title, obj, acc in tasks:
            store.create(tid, title, "Synthetic-Nursing-Workforce", obj, acc)
            store.prompt(tid, f"Synthetic pilot prompt for {tid}: {obj}", "principal-investigator")

        add_dependency(store, "NURS-MATH", "NURS-LIT")
        add_dependency(store, "NURS-SIM", "NURS-MATH")
        add_dependency(store, "NURS-POLICY", "NURS-LIT")

        configure_task(store, "NURS-LIT", priority=95, task_type="literature_review", preferred_agents=["claude"])
        configure_task(store, "NURS-MATH", priority=85, task_type="advanced_mathematical_reasoning", preferred_agents=["claude"], supervision_required_capabilities=["supervision"])
        configure_task(store, "NURS-SIM", priority=75, task_type="numerical_experiments", preferred_agents=["codex"], delegated_acceptance_mode="human_approved_only")
        configure_task(store, "NURS-POLICY", priority=75, task_type="software_implementation", preferred_agents=["codex"])

        state = {"math_rev_calls": 0}
        clock = PilotClock()

        def claude_handler(req: AgentRunRequest) -> AgentRunResult:
            if req.role == "review":
                return AgentRunResult(
                    outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-claude-rev",
                    final_output='<<<ARO_REVIEW_JSON>>>\n{"decision":"pass","note":"Independent check passed on numerical & ResearchProof artifacts"}\n<<<END_ARO_REVIEW_JSON>>>',
                )
            if req.task_id == "NURS-LIT":
                d = req.cwd / "notes"
                d.mkdir(parents=True, exist_ok=True)
                (d / "licensing_framework.md").write_text("# Synthetic Regulatory Parameters\n- Mutual recognition lag lambda_r in [0.1, 0.4]\n", encoding="utf-8")
                return AgentRunResult(outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-claude-lit", final_output="Completed licensing framing.")
            if req.task_id == "NURS-MATH":
                d = req.cwd / "models"
                d.mkdir(parents=True, exist_ok=True)
                (d / "retention_theorem.md").write_text("# Synthetic Equilibrium Proof\nContraction mapping condition established.\n", encoding="utf-8")
                return AgentRunResult(outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-claude-math", final_output="Completed equilibrium theorem proof.")
            return AgentRunResult(outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-claude-ok", final_output="Done")

        def codex_handler(req: AgentRunRequest) -> AgentRunResult:
            if req.role == "review":
                if req.task_id == "NURS-MATH":
                    state["math_rev_calls"] += 1
                    if state["math_rev_calls"] == 1:
                        return AgentRunResult(
                            outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-codex-rev1",
                            final_output='<<<ARO_REVIEW_JSON>>>\n{"decision":"inconclusive","note":"Clarify spectral radius bound < 1"}\n<<<END_ARO_REVIEW_JSON>>>',
                        )
                return AgentRunResult(
                    outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-codex-rev2",
                    final_output='<<<ARO_REVIEW_JSON>>>\n{"decision":"pass","note":"Independent check passed on deliverables"}\n<<<END_ARO_REVIEW_JSON>>>',
                )
            if req.task_id == "NURS-POLICY":
                d = req.cwd / "briefs"
                d.mkdir(parents=True, exist_ok=True)
                (d / "policy_outline.md").write_text("# Synthetic Policy Brief\nCross-border onboarding bottlenecks (synthetic).\n", encoding="utf-8")
                return AgentRunResult(outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-codex-pol", final_output="Completed policy brief.")
            if req.task_id == "NURS-SIM":
                res_dir = req.cwd / "results"
                res_dir.mkdir(parents=True, exist_ok=True)
                (res_dir / "sensitivity_summary.csv").write_text("recognition_rate,synthetic_vacancy_index\n0.2,0.18\n0.5,0.11\n", encoding="utf-8")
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
                final_output='<<<ARO_REVIEW_JSON>>>\n{"decision":"pass","note":"Independent verification passed"}\n<<<END_ARO_REVIEW_JSON>>>',
            )

        def supervisor_handler(req: AgentRunRequest) -> AgentRunResult:
            if "delegated_acceptance" in req.prompt:
                return AgentRunResult(
                    outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-sup-acc",
                    final_output='<<<ARO_SUPERVISION_JSON>>>\n{"outcome":"accept_delegated","rationale":"Spectral bound verified; unblock downstream simulation"}\n<<<END_ARO_SUPERVISION_JSON>>>',
                )
            return AgentRunResult(
                outcome=ExecutionOutcome.SUCCESS, exit_code=0, session_id="sim-sup-tri",
                final_output='<<<ARO_SUPERVISION_JSON>>>\n{"outcome":"queue_rework","rationale":"Add explicit spectral radius < 1 derivation step"}\n<<<END_ARO_SUPERVISION_JSON>>>',
            )

        overrides = {
            "claude": SimulatedAdapter("claude", quota_group="anthropic-claude-subscription", handler=claude_handler),
            "codex": SimulatedAdapter("codex", quota_group="openai-chatgpt-subscription", handler=codex_handler),
            "verifier": SimulatedAdapter("verifier", quota_group="openai-qa-pool", handler=verifier_handler),
            "supervisor": SimulatedAdapter("supervisor", quota_group="supervisor-pool", handler=supervisor_handler),
        }

        # Window 1: Complete NURS-LIT, then claude hits cooldown -> NURS-POLICY finishes in parallel, NURS-MATH waits cleanly!
        sched1 = AutonomousScheduler(
            store, ExecutionPolicy(subscription_only=True, max_concurrency=2, workspace_isolation="worktree"),
            adapter_overrides=overrides, clock=clock, sleep_fn=clock.sleep, install_signals=False,
        )
        sched1.run(max_cycles=2)  # NURS-LIT runs + verifies

        # Now claude hits cooldown for 20m during a 5m execution window -> codex runs NURS-POLICY, NEVER touches NURS-MATH!
        mark_quota_unavailable(
            store, "anthropic-claude-subscription", "Session limit reached",
            unavailable_until=(clock() + timedelta(minutes=20)).isoformat(),
            error_class="usage_limit", now_dt=clock(),
        )
        rep_w1 = sched1.run(max_hours=5 / 60, max_cycles=20)
        assert rep_w1["run_status"] == "waiting_capacity"

        # Window 2: Capacity recovers cleanly 25m later -> NURS-MATH resumes, AI supervisor triages & accepts, NURS-SIM finishes!
        clock.sleep(1500)
        sched2 = AutonomousScheduler(
            store, ExecutionPolicy(subscription_only=True, max_concurrency=2, workspace_isolation="worktree"),
            adapter_overrides=overrides, clock=clock, sleep_fn=clock.sleep, install_signals=False,
        )
        rep_w2 = sched2.run(max_hours=4.0, max_cycles=30)
        return rep_w2
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


if __name__ == "__main__":
    rep = run_pilot()
    print(format_overnight_report(rep))
