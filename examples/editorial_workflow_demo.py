"""End-to-end synthetic academic editorial workflow demonstration.

Demonstrates:
- Initializing editorial configuration and importing ACADEMIC_WRITING_STANDARDS.md verbatim
- Persistent research lifecycle transitions and human-gated activation
- 10-dimension editorial assessment prior to editing
- Capability-aware routing (economical prose agent vs mathematical rigor agent)
- Immutable baseline capture, Git worktree isolation, post-editorial verification,
  ResearchProof check, all 9 deliverables, scientific concern flagging, rework, and acceptance.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from research_orchestrator.adapters import AgentRunRequest, AgentRunResult, ExecutionOutcome, SimulatedAdapter
from research_orchestrator.editorial import (
    accept_editorial_pass,
    flag_scientific_concern,
    generate_editorial_report,
    init_editorial,
    rework_editorial_pass,
    run_assessment,
    start_editorial_pass,
    verify_editorial_pass,
)
from research_orchestrator.editorial_state import recommend_lifecycle_phase, set_lifecycle_phase
from research_orchestrator.policy import (
    CAPABILITY_ADVANCED_MATH,
    CAPABILITY_EDITORIAL_PROSE,
    CAPABILITY_MATHEMATICAL_ANALYSIS,
    CAPABILITY_MATHEMATICAL_EXPOSITION,
    CAPABILITY_VERIFICATION,
    ExecutionPolicy,
)
from research_orchestrator.runtime_state import configure_agent
from research_orchestrator.scheduler import AutonomousScheduler
from research_orchestrator.store import Store
from researchproof.cli import load as proof_load, record as proof_record


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def run_demo() -> dict:
    examples_dir = Path(__file__).resolve().parent / "editorial"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _git(root, "init")
        _git(root, "config", "user.name", "Synthetic Demo Researcher")
        _git(root, "config", "user.email", "demo-researcher" + "@" + "example.invalid")

        shutil.copy2(examples_dir / "manuscript.tex", root / "manuscript.tex")
        shutil.copy2(examples_dir / "ecompanion.tex", root / "ecompanion.tex")
        (root / "evidence").mkdir()
        shutil.copy2(examples_dir / "evidence" / "result_summary.txt", root / "evidence" / "result_summary.txt")
        shutil.copy2(examples_dir / "claims.json", root / "claims.json")

        ledger_path = root / "claims.json"
        proof_record(ledger_path, proof_load(ledger_path), "ED-C1", "demo-reviewer", "human", "pass", "Synthetic figures verified.")

        _git(root, "add", ".")
        _git(root, "commit", "-m", "Baseline synthetic manuscript and proof ledger")

        store = Store(root)
        store.init()

        # Configure economical prose agent vs scarce mathematical rigor agent
        configure_agent(
            store,
            "prose_worker",
            adapter="simulated",
            enabled=True,
            quota_group="econ-pool",
            capabilities=[CAPABILITY_EDITORIAL_PROSE, CAPABILITY_VERIFICATION],
        )
        configure_agent(
            store,
            "math_specialist",
            adapter="simulated",
            enabled=True,
            quota_group="math-pool",
            capabilities=[
                CAPABILITY_EDITORIAL_PROSE,
                CAPABILITY_MATHEMATICAL_EXPOSITION,
                CAPABILITY_MATHEMATICAL_ANALYSIS,
                CAPABILITY_ADVANCED_MATH,
                CAPABILITY_VERIFICATION,
            ],
        )
        configure_agent(
            store,
            "claude",
            enabled=False,
        )
        configure_agent(
            store,
            "codex",
            enabled=False,
        )

        # 1. Initialize editorial config + import reference ACADEMIC_WRITING_STANDARDS.md
        init_res = init_editorial(
            store,
            manuscript_path="manuscript.tex",
            companion_path="ecompanion.tex",
            proof_ledger_path="claims.json",
            project="dispatch-paper",
            use_reference_standards=True,
            journal="operations-research",
        )

        # 2. AI recommends moving to editorial refinement; human explicitly activates it
        rec = recommend_lifecycle_phase(
            store,
            "editorial_refinement",
            actor="research-assistant",
            evidence={"claims_status": "all_current_pass", "summary": "Theorem and benchmark evidence complete."},
            project="dispatch-paper",
        )
        assert not rec["applied"]
        set_lifecycle_phase(
            store,
            "editorial_refinement",
            actor="lead-researcher",
            actor_kind="human",
            reason="Scientific results and ResearchProof ledger verified; begin editorial refinement.",
            project="dispatch-paper",
        )

        # 3. Run 10-dimension editorial assessment
        assessment = run_assessment(store, project="dispatch-paper")

        # 4. Start a targeted prose pass (Introduction) and a math-sensitive notation pass
        prose_pass = start_editorial_pass(
            store,
            pass_type="prose",
            sections=["Introduction"],
            project="dispatch-paper",
            researcher="lead-researcher",
            note="Remove generic AI phrasing in Introduction while preserving contributions and citations.",
        )
        notation_pass = start_editorial_pass(
            store,
            pass_type="notation",
            sections=["Model Formulation"],
            project="dispatch-paper",
            researcher="lead-researcher",
            note="Simplify superscripts in Model Formulation.",
        )

        def handle_prose(req: AgentRunRequest) -> AgentRunResult:
            if req.role == "implement":
                ms = req.cwd / "manuscript.tex"
                text = ms.read_text(encoding="utf-8")
                text = text.replace(
                    "In this paper, we delve into the pivotal and multifaceted challenge of stochastic dispatch in service operations.",
                    "Service dispatch under uncertain arrival windows requires balancing immediate assignment costs against future capacity.",
                )
                text = text.replace(
                    "Our work sheds light on the intricate interplay between server capacity and arrival uncertainty.",
                    "We characterize how finite server capacity interacts with arrival-window uncertainty.",
                )
                ms.write_text(text, encoding="utf-8")
                return AgentRunResult(
                    outcome=ExecutionOutcome.SUCCESS,
                    exit_code=0,
                    final_output='<<<ARO_CHECKPOINT_JSON>>>\n{"completed_actions": ["Refined Introduction prose"], "ready_for_review": true}\n<<<END_ARO_CHECKPOINT_JSON>>>',
                )
            return AgentRunResult(
                outcome=ExecutionOutcome.SUCCESS,
                exit_code=0,
                final_output='<<<ARO_REVIEW_JSON>>>\n{"decision": "pass", "note": "Introduction prose refined without altering claims or citations."}\n<<<END_ARO_REVIEW_JSON>>>',
            )

        def handle_math(req: AgentRunRequest) -> AgentRunResult:
            if req.role == "implement":
                return AgentRunResult(
                    outcome=ExecutionOutcome.SUCCESS,
                    exit_code=0,
                    final_output='<<<ARO_CHECKPOINT_JSON>>>\n{"completed_actions": ["Audited notation"], "ready_for_review": true}\n<<<END_ARO_CHECKPOINT_JSON>>>',
                )
            return AgentRunResult(
                outcome=ExecutionOutcome.SUCCESS,
                exit_code=0,
                final_output='<<<ARO_REVIEW_JSON>>>\n{"decision": "pass", "note": "Notation equivalence verified."}\n<<<END_ARO_REVIEW_JSON>>>',
            )

        sched = AutonomousScheduler(
            store,
            ExecutionPolicy(conserve_scarce_capabilities=True, max_concurrency=1),
            adapter_overrides={
                "prose_worker": SimulatedAdapter("prose_worker", handler=handle_prose),
                "math_specialist": SimulatedAdapter("math_specialist", handler=handle_math),
            },
            install_signals=False,
        )
        run_res = sched.run(max_cycles=12)

        # Verify which agent executed each pass
        prose_hist = store.history(prose_pass["pass"]["edit_task_id"])
        notation_hist = store.history(notation_pass["pass"]["edit_task_id"])

        # 5. Post-editorial verification & 9 deliverables report
        ver = verify_editorial_pass(store, prose_pass["pass"]["id"])
        rep = generate_editorial_report(store, prose_pass["pass"]["id"])

        # 6. Flag a scientific concern on the notation pass, request rework on prose, then accept prose
        sci_flag = flag_scientific_concern(
            store,
            notation_pass["pass"]["id"],
            title="Verify stationary service-time assumption scope",
            objective="Check whether Theorem 1 extends if service times are state-dependent.",
            acceptance="Formal note or extended proof reviewed independently.",
        )
        rework_res = rework_editorial_pass(
            store,
            prose_pass["pass"]["id"],
            researcher="lead-researcher",
            reason="Also tighten short sentences in paragraph 2 of Introduction.",
            sections=["Introduction"],
        )
        # Re-run scheduler to execute and independently review the rework revision before accepting
        sched.run(max_cycles=6)
        ver2 = verify_editorial_pass(store, prose_pass["pass"]["id"])
        accepted = accept_editorial_pass(
            store,
            prose_pass["pass"]["id"],
            researcher="lead-researcher",
            note="Prose improvements accepted after independent verification.",
        )

        summary = {
            "standards_hash": init_res["standards"]["standards_hash"],
            "assessment_dimensions": len(assessment["dimensions"]),
            "revision_plan_steps": len(assessment["revision_plan"]),
            "prose_implementer": prose_hist["handoffs"][0]["agent"] if prose_hist["handoffs"] else None,
            "notation_implementer": notation_hist["handoffs"][0]["agent"] if notation_hist["handoffs"] else None,
            "deliverables_count": len(rep["deliverables"]),
            "deliverables": sorted(rep["deliverables"].keys()),
            "scientific_flag_task": sci_flag["scientific_task_id"],
            "rework_prompt_revision": rework_res["new_prompt_revision"],
            "prose_pass_final_status": accepted["status"],
            "scheduler_cycles": run_res.get("cycles"),
            "verification_modified": ver["verification"]["manuscript_modified"],
        }
        print(json.dumps(summary, indent=2))
        return summary


if __name__ == "__main__":
    run_demo()
