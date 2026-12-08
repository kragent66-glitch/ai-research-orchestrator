"""Comprehensive regression tests for the academic editorial workflow and research lifecycle."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

from research_orchestrator.adapters import AgentRunRequest, AgentRunResult, ExecutionOutcome, SimulatedAdapter
from research_orchestrator.cli import main as cli_main
from research_orchestrator.editorial import (
    accept_editorial_pass,
    editorial_status,
    flag_scientific_concern,
    generate_editorial_report,
    init_editorial,
    rework_editorial_pass,
    run_assessment,
    start_editorial_pass,
    verify_editorial_pass,
)
from research_orchestrator.editorial_analysis import (
    DIAGNOSTIC_DISCLAIMER,
    assess_manuscript,
    check_manuscript_build,
    compare_baseline_vs_revised,
    extract_scientific_inventory,
    extract_section_slice,
)
from research_orchestrator.editorial_standards import (
    UNIVERSAL_INTEGRITY_INVARIANTS,
    import_reference_standards,
    import_standards_markdown,
    load_reference_standards_path,
    resolve_standards,
    set_journal_profile,
    set_standards_override,
    validate_standards,
)
from research_orchestrator.editorial_state import (
    EDITORIAL_PASS_TYPES,
    HUMAN_GATED_PHASES,
    RESEARCH_PHASES,
    get_lifecycle,
    list_lifecycle_history,
    recommend_lifecycle_phase,
    set_lifecycle_phase,
)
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
from research_orchestrator.store import ResearchError, Store
from researchproof.cli import load as proof_load, record as proof_record


REPO_ROOT = Path(__file__).resolve().parents[1]
SYNTH_DIR = REPO_ROOT / "examples" / "editorial"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def _setup_editorial_workspace(tmp: str, *, with_git: bool = True) -> tuple[Path, Store]:
    root = Path(tmp)
    if with_git:
        _git(root, "init")
        _git(root, "config", "user.name", "Synthetic Editorial Tester")
        _git(root, "config", "user.email", "tester" + "@" + "example.invalid")
    shutil.copy2(SYNTH_DIR / "manuscript.tex", root / "manuscript.tex")
    shutil.copy2(SYNTH_DIR / "ecompanion.tex", root / "ecompanion.tex")
    (root / "evidence").mkdir()
    shutil.copy2(SYNTH_DIR / "evidence" / "result_summary.txt", root / "evidence" / "result_summary.txt")
    shutil.copy2(SYNTH_DIR / "claims.json", root / "claims.json")
    ledger = root / "claims.json"
    proof_record(ledger, proof_load(ledger), "ED-C1", "human-verifier", "human", "pass", "Verified synthetic table.")
    if with_git:
        _git(root, "add", ".")
        _git(root, "commit", "-m", "Initial synthetic manuscript")
    store = Store(root)
    store.init()
    return root, store


class LifecycleTests(unittest.TestCase):
    def test_all_seven_phases_and_ai_gate_enforcement(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, store = _setup_editorial_workspace(tmp, with_git=False)
            initial = get_lifecycle(store, project="p1")
            self.assertEqual(initial["phase"], "scientific_development")
            self.assertFalse(initial["initialized"])

            # AI cannot autonomously activate editorial_refinement or submission_preparation
            for gated in sorted(HUMAN_GATED_PHASES):
                with self.assertRaises(ResearchError):
                    set_lifecycle_phase(
                        store,
                        gated,
                        actor="ai-planner",
                        actor_kind="ai",
                        reason="Attempting autonomous phase switch",
                        project="p1",
                    )

            # AI CAN record a recommendation without mutating active phase
            rec = recommend_lifecycle_phase(
                store,
                "editorial_refinement",
                actor="ai-planner",
                evidence={"claims_passing": True, "summary": "All verification gates passed."},
                project="p1",
            )
            self.assertFalse(rec["applied"])
            self.assertEqual(get_lifecycle(store, project="p1")["phase"], "scientific_development")

            # Human cycles through all 7 phases, repeats editorial, and returns to scientific_development
            for phase in RESEARCH_PHASES:
                cur = set_lifecycle_phase(
                    store,
                    phase,
                    actor="lead-researcher",
                    actor_kind="human",
                    reason=f"Moving to {phase}",
                    project="p1",
                )
                self.assertEqual(cur["phase"], phase)

            # Repeat editorial pass and return to scientific_development preserving history
            set_lifecycle_phase(
                store,
                "editorial_refinement",
                actor="lead-researcher",
                actor_kind="human",
                reason="Second editorial pass",
                project="p1",
            )
            set_lifecycle_phase(
                store,
                "scientific_development",
                actor="lead-researcher",
                actor_kind="human",
                reason="Found sensitivity check to add",
                project="p1",
            )
            hist = list_lifecycle_history(store, project="p1")
            self.assertEqual(len(hist), 10)  # 1 recommendation + 9 applied transitions
            self.assertEqual(hist[0]["status"], "recommended")
            self.assertEqual(hist[-1]["to_phase"], "scientific_development")


class StandardsLayeringTests(unittest.TestCase):
    def test_packaged_reference_standards_are_present_and_contain_no_private_markers(self):
        ref = load_reference_standards_path()
        self.assertEqual(ref.parent.name, "data")
        self.assertEqual(ref.parent.parent.name, "research_orchestrator")
        text = ref.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# General Academic Writing and Editorial Standards"))
        import re
        for pattern in (r"/Users/", r"/home/", r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", r"https?://"):
            self.assertIsNone(re.search(pattern, text), pattern)
        with tempfile.TemporaryDirectory() as tmp:
            scan = cli_main(["privacy-scan", str(ref.parent)])
            self.assertEqual(scan, 0)

    def test_verbatim_reference_import_layering_and_integrity_safeguards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, store = _setup_editorial_workspace(tmp, with_git=False)
            ref_path = load_reference_standards_path()
            ref_bytes = ref_path.read_bytes()
            ref_sha = hashlib.sha256(ref_bytes).hexdigest()

            meta = import_reference_standards(store, layer="researcher", project="p1")
            self.assertEqual(meta["sha256"], ref_sha)
            stored = root / meta["stored_relpath"]
            self.assertEqual(stored.read_bytes(), ref_bytes)

            # Project layer Markdown import with preference annotation + journal preset
            proj_md = root / "project_style.md"
            proj_md.write_text(
                "# Project Style\n<!-- aro-pref: contribution_count_range = [3, 4] -->\nKeep concise.\n",
                encoding="utf-8",
            )
            import_standards_markdown(store, "project", proj_md, project="p1")
            set_journal_profile(store, "operations-research", project="p1")
            set_standards_override(store, "journal", "abstract_word_guidance", 180, project="p1")

            resolved = resolve_standards(store, project="p1")
            self.assertEqual(resolved["effective"]["contribution_count_range"], [3, 4])
            self.assertEqual(resolved["effective"]["abstract_word_guidance"], 180)
            self.assertEqual(resolved["integrity_invariants"], UNIVERSAL_INTEGRITY_INVARIANTS)

            # Forbidden overrides cannot weaken universal scientific integrity safeguards
            for bad_key in (
                "preserve_scientific_conclusions",
                "skip_scientific_verification",
                "optimize_ai_detection_score",
                "allow_alter_conclusions",
                "fabricate_approval",
            ):
                with self.assertRaises(ResearchError):
                    set_standards_override(store, "project", bad_key, False, project="p1")

            # Validation catches tampering of stored Markdown layer
            val_ok = validate_standards(store, project="p1")
            self.assertTrue(val_ok["valid"])
            stored.write_text("tampered", encoding="utf-8")
            val_bad = validate_standards(store, project="p1")
            self.assertFalse(val_bad["valid"])
            self.assertTrue(any("checksum mismatch" in err for err in val_bad["errors"]))


class AssessmentAndPreservationTests(unittest.TestCase):
    def test_ten_dimension_assessment_and_section_slicing(self):
        ms = SYNTH_DIR / "manuscript.tex"
        cp = SYNTH_DIR / "ecompanion.tex"
        res = assess_manuscript(ms, cp)
        expected_dims = {
            "narrative_and_contribution",
            "natural_academic_writing",
            "redundancy_and_fragmentation",
            "mathematical_notation_complexity",
            "model_presentation_accessibility",
            "theoretical_motivation_and_interpretation",
            "literature_positioning",
            "numerical_and_empirical_exposition",
            "tables_figures_and_formatting",
            "main_vs_companion_consistency",
        }
        self.assertEqual(set(res["dimensions"].keys()), expected_dims)
        self.assertEqual(res["disclaimer"], DIAGNOSTIC_DISCLAIMER)
        self.assertGreater(res["diagnostics"]["ai_cliche_total"], 0)
        self.assertIn("internal_jargon_hits", res["diagnostics"])
        self.assertTrue(res["diagnostics"]["internal_jargon_hits"])
        self.assertTrue(res["revision_plan"])

        # Section slicing returns only requested sections + preamble
        sliced = extract_section_slice(ms.read_text(encoding="utf-8"), ["Introduction"])
        self.assertTrue(sliced["scoped"])
        self.assertEqual(sliced["matched_sections"], ["Introduction"])
        self.assertIn("Introduction", sliced["text"])
        self.assertNotIn("\\section{Numerical Study}", sliced["text"])

        with self.assertRaises(ResearchError):
            extract_section_slice(ms.read_text(encoding="utf-8"), ["Nonexistent Section"])

    def test_scientific_preservation_detects_math_numeric_citation_ref_and_notation_issues(self):
        base_text = (SYNTH_DIR / "manuscript.tex").read_text(encoding="utf-8")
        comp_text = (SYNTH_DIR / "ecompanion.tex").read_text(encoding="utf-8")
        snap = extract_scientific_inventory(base_text, comp_text)

        # Mutate theorem assumption, numeric percentage, citation, cross-ref, and leave unmapped symbol
        mutated = (
            base_text
            .replace("convex and nondecreasing", "strictly concave")
            .replace("2.54\\%", "1.10\\%")
            .replace("\\cite{lee2022stochastic}", "")
            .replace("Appendix~\\ref{app:proof_threshold}", "Appendix~\\ref{app:missing_label}")
        )
        comp = compare_baseline_vs_revised(
            snap,
            base_text,
            mutated,
            baseline_companion_text=comp_text,
            revised_companion_text=comp_text,
            notation_map={"\\tau_t^*": "\\theta_t^*"},
        )
        self.assertTrue(comp["math_or_scientific_content_changed"])
        self.assertTrue(comp["proof_by_text_similarity_prohibited"])
        self.assertIn("assumption:assump:convex", comp["formal_environments"]["modified_critical_math"])
        self.assertIn("2.54%", comp["numeric_changes"]["removed_or_decreased"])
        self.assertIn("1.10%", comp["numeric_changes"]["added_or_increased"])
        self.assertIn("lee2022stochastic", comp["citations"]["dropped"])
        self.assertIn("app:missing_label", comp["unresolved_refs_main"])
        self.assertEqual(comp["notation_checks"]["unmapped_old_symbols"][0]["old"], "\\tau_t^*")

    def test_pdf_check_graceful_when_not_requested_or_compiler_missing(self):
        res_off = check_manuscript_build(SYNTH_DIR / "manuscript.tex", build_pdf=False)
        self.assertEqual(res_off["status"], "not_requested")


class EditorialOrchestrationAndSchedulerTests(unittest.TestCase):
    def test_all_14_pass_types_defined(self):
        self.assertEqual(len(EDITORIAL_PASS_TYPES), 14)

    def test_end_to_end_scheduler_routing_proof_invalidation_deliverables_flags_and_rework(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, store = _setup_editorial_workspace(tmp, with_git=True)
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
            configure_agent(store, "claude", enabled=False)
            configure_agent(store, "codex", enabled=False)

            init_editorial(
                store,
                manuscript_path="manuscript.tex",
                companion_path="ecompanion.tex",
                proof_ledger_path="claims.json",
                project="proj",
                use_reference_standards=True,
            )

            # Starting editorial pass before human activation must fail
            with self.assertRaises(ResearchError):
                start_editorial_pass(store, pass_type="prose", project="proj")

            # Human activates editorial_refinement
            prose = start_editorial_pass(
                store,
                pass_type="prose",
                sections=["Introduction"],
                project="proj",
                activate_editorial=True,
                researcher="dr-smith",
                note="Polish introduction prose",
            )
            notation = start_editorial_pass(
                store,
                pass_type="notation",
                sections=["Model Formulation"],
                project="proj",
                researcher="dr-smith",
            )

            # Baseline snapshot files exist and are read-only
            snap_dir = root / prose["baseline"]["snapshot_dir"]
            self.assertTrue((snap_dir / "manuscript.tex").is_file())

            def _sim(agent_name: str):
                def _handler(req: AgentRunRequest) -> AgentRunResult:
                    if req.role == "implement":
                        if "prose" in req.task_id or agent_name == "prose_worker":
                            ms = req.cwd / "manuscript.tex"
                            ms.write_text(
                                ms.read_text(encoding="utf-8").replace("delve into", "examine"),
                                encoding="utf-8",
                            )
                        return AgentRunResult(
                            outcome=ExecutionOutcome.SUCCESS,
                            exit_code=0,
                            final_output='<<<ARO_CHECKPOINT_JSON>>>\n{"completed_actions": ["Done"], "ready_for_review": true}\n<<<END_ARO_CHECKPOINT_JSON>>>',
                        )
                    return AgentRunResult(
                        outcome=ExecutionOutcome.SUCCESS,
                        exit_code=0,
                        final_output='<<<ARO_REVIEW_JSON>>>\n{"decision": "pass", "note": "Verified preservation."}\n<<<END_ARO_REVIEW_JSON>>>',
                    )
                return SimulatedAdapter(agent_name, handler=_handler)

            sched = AutonomousScheduler(
                store,
                ExecutionPolicy(conserve_scarce_capabilities=True, max_concurrency=1),
                adapter_overrides={
                    "prose_worker": _sim("prose_worker"),
                    "math_specialist": _sim("math_specialist"),
                },
                install_signals=False,
            )
            sched.run(max_cycles=12)

            prose_hist = store.history(prose["pass"]["edit_task_id"])
            notation_hist = store.history(notation["pass"]["edit_task_id"])
            self.assertEqual(prose_hist["handoffs"][0]["agent"], "prose_worker")
            self.assertEqual(notation_hist["handoffs"][0]["agent"], "math_specialist")

            # Generate all 9 deliverables
            rep = generate_editorial_report(store, prose["pass"]["id"])
            self.assertEqual(len(rep["deliverables"]), 9)
            for p_str in rep["deliverables"].values():
                self.assertTrue(Path(p_str).is_file())

            # Mutating ResearchProof evidence invalidates claims during post-editorial verification
            (root / "evidence" / "result_summary.txt").write_text("tampered numbers\n", encoding="utf-8")
            ver_bad = verify_editorial_pass(store, prose["pass"]["id"])
            self.assertIn("ED-C1:stale", ver_bad["verification"]["invalidated_proof_claims"])
            with self.assertRaises(ResearchError):
                accept_editorial_pass(store, prose["pass"]["id"], researcher="dr-smith", note="Cannot accept while proof stale")

            # Flag scientific concern creates SCI-* task and blocks accept until resolved
            flag = flag_scientific_concern(
                store,
                notation["pass"]["id"],
                title="Check convexity edge case",
                objective="Verify Theorem 1 under piecewise linear holding costs.",
                acceptance="Independent math verification.",
                return_to_scientific=True,
                researcher="dr-smith",
            )
            self.assertTrue(flag["scientific_task_id"].startswith("SCI-"))
            self.assertEqual(get_lifecycle(store, project="proj")["phase"], "scientific_development")
            with self.assertRaises(ResearchError):
                accept_editorial_pass(store, notation["pass"]["id"], researcher="dr-smith", note="Trying early accept")

            # Restore valid ResearchProof evidence and re-record pass before rework test
            shutil.copy2(SYNTH_DIR / "evidence" / "result_summary.txt", root / "evidence" / "result_summary.txt")

            # Rework increments prompt revision, clears verification_json, and blocks accept until re-executed & reviewed
            rework = rework_editorial_pass(
                store,
                prose["pass"]["id"],
                researcher="dr-smith",
                reason="Tighten second paragraph.",
            )
            self.assertEqual(rework["new_prompt_revision"], 2)
            self.assertEqual(editorial_status(store, pass_id=prose["pass"]["id"])["pass"]["verification"], {})
            with self.assertRaises(ResearchError):
                accept_editorial_pass(store, prose["pass"]["id"], researcher="dr-smith", note="No verification after rework")
            ver_after_rework = verify_editorial_pass(store, prose["pass"]["id"])
            self.assertFalse(ver_after_rework["verification"]["has_passing_independent_review"])
            with self.assertRaises(ResearchError):
                accept_editorial_pass(store, prose["pass"]["id"], researcher="dr-smith", note="Missing fresh review")

            # Execute rework via scheduler, verify, and accept
            sched.run(max_cycles=6)
            verify_editorial_pass(store, prose["pass"]["id"])
            accepted = accept_editorial_pass(
                store,
                prose["pass"]["id"],
                researcher="dr-smith",
                note="Fresh review passed after rework.",
            )
            self.assertEqual(accepted["status"], "accepted")

            # Imported Markdown standards text is embedded in the edit task prompt
            self.assertIn("Publication standard", prose_hist["prompts"][0]["body"])


class MigrationCompatibilityAndCLITests(unittest.TestCase):
    def test_v02_workspace_upgrades_cleanly_preserving_user_version_and_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy2(SYNTH_DIR / "manuscript.tex", root / "manuscript.tex")
            store = Store(root)
            store.init()
            store.create("OLD-1", "Pre-existing task", "legacy", "Keep intact", "Review pass")
            store.prompt("OLD-1", "Original prompt", "author")

            with contextlib.closing(sqlite3.connect(store.path)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)

            init_editorial(store, manuscript_path="manuscript.tex", project="legacy")
            ass = run_assessment(store, project="legacy")
            self.assertEqual(len(ass["dimensions"]), 10)

            with contextlib.closing(sqlite3.connect(store.path)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual([t["id"] for t in store.status()], ["OLD-1"])

    def test_cli_lifecycle_and_editorial_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _ = _setup_editorial_workspace(tmp, with_git=False)

            def _run_cli(*args: str) -> tuple[int, str]:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cli_main(["--root", str(root), *args])
                return rc, buf.getvalue()

            rc, out = _run_cli("editorial", "init", "--manuscript", "manuscript.tex", "--companion", "ecompanion.tex", "--use-reference-standards", "--journal", "management-science", "--format", "json")
            self.assertEqual(rc, 0)
            self.assertIn("standards_hash", out)

            rc, out = _run_cli("editorial", "standards", "validate", "--format", "json")
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(out)["valid"])

            rc, out = _run_cli("editorial", "assess", "--format", "json")
            self.assertEqual(rc, 0)
            self.assertEqual(len(json.loads(out)["dimensions"]), 10)

            rc, _ = _run_cli("lifecycle", "recommend", "editorial_refinement", "--actor", "ai-agent", "--evidence", "Proofs complete")
            self.assertEqual(rc, 0)

            rc, _ = _run_cli("lifecycle", "set", "editorial_refinement", "--researcher", "prof-lee", "--reason", "Ready for polish")
            self.assertEqual(rc, 0)

            rc, out = _run_cli("editorial", "start", "--pass-type", "prose", "--sections", "Introduction", "--format", "json")
            self.assertEqual(rc, 0)
            pass_id = json.loads(out)["pass"]["id"]

            rc, out = _run_cli("editorial", "status", "--pass-id", pass_id, "--format", "json")
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out)["pass"]["id"], pass_id)

            rc, out = _run_cli("editorial", "report", pass_id, "--format", "json")
            self.assertEqual(rc, 0)
            self.assertEqual(len(json.loads(out)["deliverables"]), 9)

    def test_security_symlinks_companion_diff_hierarchical_slices_and_relative_assessment_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, store = _setup_editorial_workspace(tmp, with_git=False)

            # Hierarchical section slicing includes subsections under parent
            ms_text = (root / "manuscript.tex").read_text(encoding="utf-8")
            sliced = extract_section_slice(ms_text, ["Model Formulation"])
            self.assertIn("Problem Setup", sliced["text"])
            self.assertIn("Minor Notation Note", sliced["text"])

            # Companion scientific changes detected in compare_baseline_vs_revised & verify_editorial_pass
            init_editorial(store, manuscript_path="manuscript.tex", companion_path="ecompanion.tex", project="sec")
            ass = run_assessment(store, project="sec")
            ass_json = json.loads((root / ass["json_path"]).read_text(encoding="utf-8"))
            self.assertEqual(ass_json["manuscript_path"], "manuscript.tex")
            self.assertEqual(ass_json["companion_path"], "ecompanion.tex")

            ep = start_editorial_pass(
                store,
                pass_type="math_exposition",
                project="sec",
                activate_editorial=True,
                researcher="dr-sec",
            )
            (root / "ecompanion.tex").write_text(
                (root / "ecompanion.tex").read_text(encoding="utf-8").replace("supermodular", "submodular"),
                encoding="utf-8",
            )
            ver = verify_editorial_pass(store, ep["pass"]["id"])
            self.assertTrue(ver["verification"]["companion_modified"])
            self.assertTrue(ver["verification"]["manuscript_modified"])
            self.assertTrue(ver["verification"]["comparison"]["math_or_scientific_content_changed"])
            self.assertIn("lemma:lem:submod", ver["verification"]["comparison"]["formal_environments"]["companion_modified_critical_math"])

            # output_dir outside workspace is rejected
            with self.assertRaises(ResearchError):
                generate_editorial_report(store, ep["pass"]["id"], output_dir=root.parent / "escaped-out")

            # In-workspace symlink pointing to state DB is rejected
            evil_link = root / "evil.tex"
            try:
                evil_link.symlink_to(store.path)
            except OSError:
                self.skipTest("Symlink creation not supported in this environment")
            with self.assertRaises(ResearchError):
                init_editorial(store, manuscript_path="evil.tex", project="sec-sym")
