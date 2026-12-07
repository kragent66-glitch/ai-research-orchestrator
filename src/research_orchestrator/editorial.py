"""Academic editorial workflow orchestration built on existing Store, scheduler, and ResearchProof primitives."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from pathlib import Path
from typing import Any
import uuid

from researchproof.cli import LedgerError, audit as proof_audit, load as proof_load

from .editorial_analysis import (
    DIAGNOSTIC_DISCLAIMER,
    assess_manuscript,
    check_manuscript_build,
    compare_baseline_vs_revised,
    compute_writing_diagnostics,
    extract_scientific_inventory,
    extract_section_slice,
)
from .editorial_standards import (
    UNIVERSAL_INTEGRITY_INVARIANTS,
    import_reference_standards,
    import_standards_markdown,
    resolve_standards,
    set_journal_profile,
)
from .editorial_state import (
    EDITORIAL_PASS_TYPES,
    ensure_editorial_schema,
    get_baseline,
    get_editorial_config,
    get_editorial_pass,
    get_lifecycle,
    list_editorial_passes,
    recommend_lifecycle_phase,
    set_lifecycle_phase,
    upsert_editorial_config,
)
from .isolation import current_branch, head_commit, is_git_repo, prepare_task_workspace
from .policy import (
    CAPABILITY_MATHEMATICAL_ANALYSIS,
    CAPABILITY_VERIFICATION,
    redact_sensitive,
)
from .runtime_state import add_dependency, configure_task, ensure_runtime_schema, record_decision
from .store import ResearchError, Store, nonempty, now


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _assert_no_symlinks_under(root: Path, candidate: Path) -> None:
    """Reject symlinks anywhere along candidate relative to root before calling resolve()."""
    root_resolved = root.resolve()
    raw = candidate if candidate.is_absolute() else (root / candidate)
    if raw.is_symlink():
        raise ResearchError(f"Symlink path disallowed: {candidate}")
    # Walk parents up to root (or root_resolved)
    for parent in raw.parents:
        if parent == root or parent == root_resolved:
            break
        if parent.is_symlink():
            raise ResearchError(f"Symlink parent directory disallowed: {candidate}")


def _resolve_workspace_file(store: Store, raw_path: str | Path) -> Path:
    p = Path(raw_path)
    candidate = p if p.is_absolute() else (store.root / p)
    _assert_no_symlinks_under(store.root, candidate)
    resolved = candidate.resolve()
    if not resolved.is_relative_to(store.root.resolve()):
        raise ResearchError(f"Path must stay inside workspace root: {raw_path}")
    if resolved.is_symlink() or not resolved.is_file():
        raise ResearchError(f"Expected a regular workspace file: {raw_path}")
    return resolved


def _resolve_workspace_dir(store: Store, raw_path: str | Path) -> Path:
    p = Path(raw_path)
    candidate = p if p.is_absolute() else (store.root / p)
    _assert_no_symlinks_under(store.root, candidate)
    resolved = candidate.resolve()
    if not resolved.is_relative_to(store.root.resolve()):
        raise ResearchError(f"Directory path must stay inside workspace root: {raw_path}")
    return resolved


def _relpath(store: Store, path: Path) -> str:
    return path.resolve().relative_to(store.root.resolve()).as_posix()


def _audit_proof_snapshot(store: Store, proof_ledger_path: str | Path | None) -> dict[str, Any]:
    if not proof_ledger_path:
        for cand in ("claims.json", "proof.json"):
            if (store.root / cand).is_file():
                proof_ledger_path = cand
                break
    if not proof_ledger_path:
        return {"present": False}
    lp = _resolve_workspace_file(store, proof_ledger_path)
    try:
        data = proof_load(lp)
        rep = proof_audit(lp, data)
        return {
            "present": True,
            "ledger_relpath": _relpath(store, lp),
            "ledger_sha256": _sha256_file(lp),
            "all_current_pass": bool(rep.get("all_current_pass")),
            "claims": rep.get("claims", []),
        }
    except (LedgerError, OSError, json.JSONDecodeError) as exc:
        return {
            "present": True,
            "ledger_relpath": _relpath(store, lp),
            "error": redact_sensitive(str(exc)),
        }


def init_editorial(
    store: Store,
    *,
    manuscript_path: str | Path | None = None,
    companion_path: str | Path | None = None,
    proof_ledger_path: str | Path | None = None,
    project: str = "default",
    standards_file: str | Path | None = None,
    use_reference_standards: bool = False,
    journal: str = "",
) -> dict[str, Any]:
    """Initialize editorial configuration, optional standards import, and default lifecycle phase."""
    ms_rel = _relpath(store, _resolve_workspace_file(store, manuscript_path)) if manuscript_path else None
    cp_rel = _relpath(store, _resolve_workspace_file(store, companion_path)) if companion_path else None
    pl_rel = _relpath(store, _resolve_workspace_file(store, proof_ledger_path)) if proof_ledger_path else None

    cfg = upsert_editorial_config(
        store,
        project=project,
        manuscript_path=ms_rel,
        companion_path=cp_rel,
        proof_ledger_path=pl_rel,
        journal=journal or None,
    )
    if journal:
        set_journal_profile(store, journal, project=project)
    if use_reference_standards:
        import_reference_standards(store, "researcher", project=project)
    if standards_file:
        import_standards_markdown(store, "project", Path(standards_file), project=project)

    lc = get_lifecycle(store, project=project)
    if not lc["initialized"]:
        lc = set_lifecycle_phase(
            store,
            "scientific_development",
            actor="researcher",
            actor_kind="human",
            reason="Initialized editorial configuration",
            project=project,
        )
    return {
        "config": get_editorial_config(store, project=project),
        "lifecycle": lc,
        "standards": resolve_standards(store, project=project),
    }


def run_assessment(
    store: Store,
    *,
    manuscript_path: str | Path | None = None,
    companion_path: str | Path | None = None,
    sections: list[str] | None = None,
    project: str = "default",
) -> dict[str, Any]:
    """Run an independent 10-dimension editorial assessment without altering the manuscript."""
    cfg = get_editorial_config(store, project=project)
    ms_arg = manuscript_path or cfg.get("manuscript_path")
    if not ms_arg:
        raise ResearchError("No manuscript path provided or configured; pass --manuscript or run `research editorial init`")
    ms_file = _resolve_workspace_file(store, ms_arg)
    cp_arg = companion_path or cfg.get("companion_path")
    cp_file = _resolve_workspace_file(store, cp_arg) if cp_arg else None

    result = assess_manuscript(ms_file, cp_file, sections=sections)
    result["manuscript_path"] = _relpath(store, ms_file)
    result["companion_path"] = _relpath(store, cp_file) if cp_file else None
    ass_id = f"EDA-{uuid.uuid4().hex[:8].upper()}"
    out_dir = store.directory / "editorial" / "assessments" / ass_id
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    json_path = out_dir / "assessment.json"
    md_path = out_dir / "assessment.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md_lines = [
        f"# Editorial Assessment ({ass_id})",
        "",
        f"- **Manuscript:** `{_relpath(store, ms_file)}`",
        f"- **Companion:** `{_relpath(store, cp_file) if cp_file else 'none'}`",
        f"- **Disclaimer:** {DIAGNOSTIC_DISCLAIMER}",
        "",
        "## Dimensions",
        "",
    ]
    for dim_name, dim_info in result["dimensions"].items():
        md_lines.append(f"### {dim_name} — `{dim_info['status']}` (recommended pass: `{dim_info['recommended_pass']}`)")
        for f in dim_info["findings"]:
            md_lines.append(f"- {f}")
        md_lines.append("")
    md_lines.append("## Prioritized Revision Plan")
    md_lines.append("")
    if result["revision_plan"]:
        for step in result["revision_plan"]:
            md_lines.append(
                f"{step['priority']}. **{step['recommended_pass']}** [{step['capability_tier']}] ({step['status']}): "
                + "; ".join(step["findings"])
            )
    else:
        md_lines.append("No priority revisions identified by deterministic checks.")
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    ts = now()
    with store.transaction() as db:
        ensure_editorial_schema(db)
        db.execute(
            """INSERT INTO editorial_assessments(
                id, project, manuscript_path, companion_path, sections_json,
                scores_json, findings_json, revision_plan_json, report_path, created
               ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                ass_id,
                project,
                _relpath(store, ms_file),
                _relpath(store, cp_file) if cp_file else None,
                json.dumps(sections or [], ensure_ascii=False),
                json.dumps(result["diagnostics"], ensure_ascii=False),
                json.dumps(result["dimensions"], ensure_ascii=False),
                json.dumps(result["revision_plan"], ensure_ascii=False),
                _relpath(store, md_path),
                ts,
            ),
        )
    return {
        "assessment_id": ass_id,
        "report_path": _relpath(store, md_path),
        "json_path": _relpath(store, json_path),
        **result,
    }


def create_baseline(
    store: Store,
    *,
    manuscript_path: str | Path,
    companion_path: str | Path | None = None,
    proof_ledger_path: str | Path | None = None,
    project: str = "default",
) -> dict[str, Any]:
    """Capture an immutable manuscript baseline with file hashes, Git commit, claims, and reviews."""
    ms_file = _resolve_workspace_file(store, manuscript_path)
    cp_file = _resolve_workspace_file(store, companion_path) if companion_path else None

    baseline_id = f"EDB-{uuid.uuid4().hex[:8].upper()}"
    snap_dir = store.directory / "editorial" / "baselines" / baseline_id
    snap_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

    ms_snap = snap_dir / ms_file.name
    shutil.copy2(ms_file, ms_snap)
    os.chmod(ms_snap, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)

    file_hashes = {_relpath(store, ms_file): _sha256_file(ms_file)}
    ms_text = ms_file.read_text(encoding="utf-8")
    cp_text: str | None = None
    if cp_file:
        cp_name = cp_file.name if cp_file.name != ms_file.name else f"companion_{cp_file.name}"
        cp_snap = snap_dir / cp_name
        shutil.copy2(cp_file, cp_snap)
        os.chmod(cp_snap, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        file_hashes[_relpath(store, cp_file)] = _sha256_file(cp_file)
        cp_text = cp_file.read_text(encoding="utf-8")

    scientific_snapshot = extract_scientific_inventory(ms_text, cp_text)
    scientific_snapshot["diagnostics"] = compute_writing_diagnostics(ms_text)
    proof_snapshot = _audit_proof_snapshot(store, proof_ledger_path)

    git_commit = head_commit(store.root) if is_git_repo(store.root) else None
    git_branch = current_branch(store.root) if is_git_repo(store.root) else None

    with store.transaction() as db:
        ensure_editorial_schema(db)
        rev_rows = db.execute(
            """SELECT r.id, r.task, r.revision, r.handoff_id, r.reviewer, r.decision, r.note, r.created
               FROM reviews r JOIN tasks t ON t.id = r.task
               WHERE t.project=? ORDER BY r.id""",
            (project,),
        ).fetchall()
        review_snapshot = [dict(r) for r in rev_rows]
        ts = now()
        db.execute(
            """INSERT INTO editorial_baselines(
                id, project, manuscript_path, companion_path, git_commit, git_branch,
                file_hashes_json, scientific_snapshot_json, proof_snapshot_json, review_snapshot_json,
                snapshot_dir, created
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                baseline_id,
                project,
                _relpath(store, ms_file),
                _relpath(store, cp_file) if cp_file else None,
                git_commit,
                git_branch,
                json.dumps(file_hashes, ensure_ascii=False),
                json.dumps(scientific_snapshot, ensure_ascii=False),
                json.dumps(proof_snapshot, ensure_ascii=False),
                json.dumps(review_snapshot, ensure_ascii=False),
                _relpath(store, snap_dir),
                ts,
            ),
        )
    return get_baseline(store, baseline_id)


def _build_editorial_prompt(
    *,
    pass_id: str,
    pass_type: str,
    baseline: dict[str, Any],
    standards: dict[str, Any],
    ms_rel: str,
    cp_rel: str | None,
    section_slice: dict[str, Any],
    note: str,
) -> str:
    p_meta = EDITORIAL_PASS_TYPES[pass_type]
    lines = [
        f"ACADEMIC EDITORIAL PASS {pass_id} — Type: {pass_type} ({p_meta['title']})",
        f"Description: {p_meta['description']}",
        f"Manuscript: {ms_rel}" + (f" | Companion: {cp_rel}" if cp_rel else ""),
        f"Baseline ID: {baseline['id']} (commit={baseline.get('git_commit') or 'non-git'})",
        f"Standards Hash: {standards['standards_hash']}",
    ]
    if section_slice["scoped"]:
        lines.append("Target Sections (ONLY edit these sections): " + ", ".join(section_slice["matched_sections"]))
    else:
        lines.append("Target Scope: Entire manuscript")
    if note:
        lines.append(f"Researcher Notes: {note}")

    lines.append(
        "\nMANDATORY SCIENTIFIC PRESERVATION & INTEGRITY RULES:\n"
        + "\n".join(f"- {k}: {v}" for k, v in UNIVERSAL_INTEGRITY_INVARIANTS.items())
        + "\n- Preserve all mathematical assumptions, theorem claims, proofs, numerical values, and citations.\n"
        "- If notation changes, produce a complete old->new symbol mapping JSON.\n"
        "- Document relocated, condensed, or removed material.\n"
        "- If a genuine scientific flaw or change in conclusions is discovered, DO NOT silently change it; flag it for a separate scientific task.\n"
        "- Do NOT optimize readability scores or notation counts at the expense of scientific clarity or attempt AI-detection evasion."
    )
    eff = {k: v for k, v in standards["effective"].items() if k != "integrity_invariants"}
    lines.append("\nEffective Editorial Preferences:\n" + json.dumps(eff, ensure_ascii=False, indent=2))
    guides = standards.get("markdown_guides") or {}
    for layer_name, guide_text in guides.items():
        if guide_text.strip():
            lines.append(f"\nImported Standards Guide ({layer_name}):\n{guide_text[:4000]}")
    if section_slice["scoped"]:
        lines.append("\nScoped Manuscript Context:\n" + section_slice["text"][:8000])
    return "\n".join(lines)


def start_editorial_pass(
    store: Store,
    *,
    pass_type: str,
    manuscript_path: str | Path | None = None,
    companion_path: str | Path | None = None,
    sections: list[str] | None = None,
    proof_ledger_path: str | Path | None = None,
    project: str = "default",
    max_attempts: int = 3,
    max_review_cycles: int = 2,
    researcher: str | None = None,
    activate_editorial: bool = False,
    note: str = "",
) -> dict[str, Any]:
    """Establish an immutable baseline, isolated branch, and capability-routed edit/verify tasks."""
    clean_type = str(pass_type or "").strip().casefold()
    if clean_type not in EDITORIAL_PASS_TYPES:
        raise ResearchError(
            f"Unknown pass_type '{pass_type}'. Valid types: {', '.join(sorted(EDITORIAL_PASS_TYPES))}"
        )

    lc = get_lifecycle(store, project=project)
    allowed_phases = ("editorial_refinement", "post_editorial_verification", "researcher_review")
    if lc["phase"] not in allowed_phases:
        if activate_editorial:
            if not researcher or not researcher.strip():
                raise ResearchError("--activate-editorial requires --researcher <name>")
            lc = set_lifecycle_phase(
                store,
                "editorial_refinement",
                actor=researcher.strip(),
                actor_kind="human",
                reason=note.strip() or f"Activated editorial refinement for {clean_type} pass",
                project=project,
            )
        else:
            raise ResearchError(
                f"Project '{project}' is in lifecycle phase '{lc['phase']}'. "
                "A human researcher must explicitly activate 'editorial_refinement' first "
                "(`research lifecycle set editorial_refinement --researcher <name> --reason ...` or pass `--activate-editorial --researcher <name>`)."
            )

    cfg = get_editorial_config(store, project=project)
    ms_arg = manuscript_path or cfg.get("manuscript_path")
    if not ms_arg:
        raise ResearchError("No manuscript path provided or configured")
    ms_file = _resolve_workspace_file(store, ms_arg)
    cp_arg = companion_path or cfg.get("companion_path")
    cp_file = _resolve_workspace_file(store, cp_arg) if cp_arg else None
    pl_arg = proof_ledger_path or cfg.get("proof_ledger_path")

    ms_text = ms_file.read_text(encoding="utf-8")
    section_slice = extract_section_slice(ms_text, sections)

    baseline = create_baseline(
        store,
        manuscript_path=ms_file,
        companion_path=cp_file,
        proof_ledger_path=pl_arg,
        project=project,
    )
    standards = resolve_standards(store, project=project)

    token = uuid.uuid4().hex[:6].upper()
    pass_id = f"EDP-{token}"
    edit_tid = f"ED-{token}"
    verify_tid = f"EDV-{token}"

    p_meta = EDITORIAL_PASS_TYPES[clean_type]
    ms_rel = _relpath(store, ms_file)
    cp_rel = _relpath(store, cp_file) if cp_file else None

    edit_prompt = _build_editorial_prompt(
        pass_id=pass_id,
        pass_type=clean_type,
        baseline=baseline,
        standards=standards,
        ms_rel=ms_rel,
        cp_rel=cp_rel,
        section_slice=section_slice,
        note=note,
    )
    verify_prompt = (
        f"POST-EDITORIAL SCIENTIFIC VERIFICATION — Pass {pass_id} ({clean_type})\n"
        f"Edit Task: {edit_tid} | Baseline: {baseline['id']}\n"
        f"Edited Branch: aro/{edit_tid} | Edited Worktree (when Git isolated): .research/worktrees/{edit_tid}\n"
        f"Manuscript: {ms_rel}" + (f" | Companion: {cp_rel}" if cp_rel else "") + "\n"
        "Compare baseline vs revised artifacts strictly (inspect the edited branch/worktree, not unmodified HEAD):\n"
        "- Verify mathematical equivalence where notation changed.\n"
        "- Verify theorem assumptions, claims, proofs, and numerical consistency.\n"
        "- Check compiled PDF / formatting and ResearchProof ledger freshness.\n"
        "- Never treat text similarity as proof of scientific equivalence.\n"
    )

    store.create(
        edit_tid,
        f"Editorial {clean_type}: {ms_file.name}",
        project,
        f"Execute '{clean_type}' editorial refinement on {ms_rel} preserving all scientific content.",
        "Revised manuscript preserves assumptions, proofs, numbers, and citations; passes post-editorial verification.",
    )
    author = (researcher or "researcher").strip()
    store.prompt(edit_tid, edit_prompt, author)
    configure_task(
        store,
        edit_tid,
        priority=40,
        task_type=f"editorial_{clean_type}",
        required_capabilities=list(p_meta["required_capabilities"]),
        review_required_capabilities=list(p_meta["review_required_capabilities"]),
        max_attempts=max_attempts,
        max_review_cycles=max_review_cycles,
        review_required=True,
        delegated_acceptance_mode="ai_reviewed_delegated",
        autonomous_decision_policy="human_only" if p_meta["math_sensitive"] else "supervisor_routine",
    )

    store.create(
        verify_tid,
        f"Post-editorial verification ({clean_type}): {ms_file.name}",
        project,
        f"Independently verify scientific preservation after editorial pass {pass_id}.",
        "Scientific equivalence, proofs, numerical values, and cross-references verified independently.",
    )
    store.prompt(verify_tid, verify_prompt, author)
    add_dependency(store, verify_tid, edit_tid)
    configure_task(
        store,
        verify_tid,
        priority=35,
        task_type="post_editorial_verification",
        required_capabilities=list(p_meta["review_required_capabilities"]),
        review_required_capabilities=list(p_meta["review_required_capabilities"]),
        max_attempts=max_attempts,
        max_review_cycles=max_review_cycles,
        review_required=True,
        delegated_acceptance_mode="human_approved_only",
        autonomous_decision_policy="human_only",
    )

    prep = prepare_task_workspace(store.root, edit_tid, isolation_mode="worktree" if is_git_repo(store.root) else "shared")

    ts = now()
    with store.transaction() as db:
        ensure_editorial_schema(db)
        db.execute(
            """INSERT INTO editorial_passes(
                id, project, pass_type, sections_json, baseline_id, edit_task_id, verify_task_id,
                standards_hash, branch, status, created, updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                pass_id,
                project,
                clean_type,
                json.dumps(section_slice["matched_sections"], ensure_ascii=False),
                baseline["id"],
                edit_tid,
                verify_tid,
                standards["standards_hash"],
                prep.branch,
                "active",
                ts,
                ts,
            ),
        )
    return {
        "pass": get_editorial_pass(store, pass_id),
        "baseline": baseline,
        "worktree": str(prep.working_dir),
        "branch": prep.branch,
        "isolated": prep.isolated,
        "capability_tier": "mathematical_rigor" if p_meta["math_sensitive"] else "economical_prose",
    }


def _locate_revised_files(store: Store, ep: dict[str, Any], baseline: dict[str, Any]) -> tuple[Path, Path | None]:
    wt_dir = store.root / ".research" / "worktrees" / ep["edit_task_id"]
    base_dir = wt_dir if (not wt_dir.is_symlink() and wt_dir.is_dir()) else store.root
    ms_rel = baseline["manuscript_path"]
    ms_cand = base_dir / ms_rel
    if ms_cand.exists():
        _assert_no_symlinks_under(base_dir, ms_cand)
        ms_file = ms_cand
    else:
        ms_file = _resolve_workspace_file(store, ms_rel)
    if ms_file.is_symlink() or not ms_file.is_file():
        raise ResearchError(f"Revised manuscript not found or unsafe: {ms_rel}")

    cp_rel = baseline.get("companion_path")
    cp_file: Path | None = None
    if cp_rel:
        cand = base_dir / cp_rel
        if cand.exists():
            _assert_no_symlinks_under(base_dir, cand)
            if cand.is_file():
                cp_file = cand
        elif (store.root / cp_rel).exists():
            cp_file = _resolve_workspace_file(store, cp_rel)
    return ms_file, cp_file


def _evaluate_verification(
    store: Store,
    ep: dict[str, Any],
    baseline: dict[str, Any],
    *,
    notation_map_path: str | Path | None = None,
    build_pdf: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], str | None]:
    snap_dir = _resolve_workspace_dir(store, baseline["snapshot_dir"])
    base_ms_snap = snap_dir / Path(baseline["manuscript_path"]).name
    if base_ms_snap.is_symlink() or not base_ms_snap.is_file():
        raise ResearchError("Baseline manuscript snapshot is missing or unsafe")
    base_ms_text = base_ms_snap.read_text(encoding="utf-8")

    base_cp_text: str | None = None
    if baseline.get("companion_path"):
        cp_name = Path(baseline["companion_path"]).name
        if cp_name == Path(baseline["manuscript_path"]).name:
            cp_name = f"companion_{cp_name}"
        cp_snap = snap_dir / cp_name
        if cp_snap.exists():
            if cp_snap.is_symlink() or not cp_snap.is_file():
                raise ResearchError("Baseline companion snapshot is unsafe")
            base_cp_text = cp_snap.read_text(encoding="utf-8")

    rev_ms_file, rev_cp_file = _locate_revised_files(store, ep, baseline)
    rev_ms_text = rev_ms_file.read_text(encoding="utf-8")
    rev_cp_text = rev_cp_file.read_text(encoding="utf-8") if rev_cp_file else None

    notation_map: dict[str, str] | None = None
    nmap_rel: str | None = ep.get("notation_map_path")
    if notation_map_path:
        nmap_file = _resolve_workspace_file(store, notation_map_path)
        try:
            parsed_map = json.loads(nmap_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ResearchError(f"Invalid notation map JSON: {exc}") from exc
        if not isinstance(parsed_map, dict):
            raise ResearchError("Notation map must be a JSON object")
        notation_map = {str(k): str(v) for k, v in parsed_map.items()}
        nmap_rel = _relpath(store, nmap_file)
    elif nmap_rel:
        cand = _resolve_workspace_file(store, nmap_rel)
        try:
            parsed_map = json.loads(cand.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ResearchError(f"Invalid stored notation map JSON: {exc}") from exc
        if not isinstance(parsed_map, dict):
            raise ResearchError("Stored notation map must be a JSON object")
        notation_map = {str(k): str(v) for k, v in parsed_map.items()}

    comparison = compare_baseline_vs_revised(
        baseline["scientific_snapshot"],
        base_ms_text,
        rev_ms_text,
        baseline_companion_text=base_cp_text,
        revised_companion_text=rev_cp_text,
        notation_map=notation_map,
    )
    diag_before = baseline["scientific_snapshot"].get("diagnostics") or compute_writing_diagnostics(base_ms_text)
    diag_after = compute_writing_diagnostics(rev_ms_text)
    pdf_check = check_manuscript_build(rev_ms_file, build_pdf=build_pdf)

    cfg = get_editorial_config(store, project=ep["project"])
    ledger_rel = (baseline.get("proof_snapshot") or {}).get("ledger_relpath") or cfg.get("proof_ledger_path")
    proof_check = _audit_proof_snapshot(store, ledger_rel)
    invalidated_claims: list[str] = []
    if proof_check.get("present") and "claims" in proof_check:
        for cl in proof_check["claims"]:
            if cl.get("status") != "current-pass":
                invalidated_claims.append(f"{cl.get('id')}:{cl.get('status')}")

    rev_ms_hash = _sha256_file(rev_ms_file)
    base_ms_hash = baseline["file_hashes"].get(baseline["manuscript_path"])
    main_modified = rev_ms_hash != base_ms_hash

    companion_modified = False
    rev_cp_hash = None
    base_cp_hash = None
    if baseline.get("companion_path"):
        base_cp_hash = baseline["file_hashes"].get(baseline["companion_path"])
        if rev_cp_file is None:
            companion_modified = True
        else:
            rev_cp_hash = _sha256_file(rev_cp_file)
            companion_modified = rev_cp_hash != base_cp_hash
    manuscript_modified = main_modified or companion_modified

    edit_hist = store.history(ep["edit_task_id"])
    verify_hist = store.history(ep["verify_task_id"])
    statuses = {t["id"]: t for t in store.status()}
    edit_task = statuses[ep["edit_task_id"]]
    verify_task = statuses[ep["verify_task_id"]]

    def _current_pass(task_row: dict[str, Any], hist: dict[str, Any]) -> bool:
        if task_row["status"] not in ("review", "approved"):
            return False
        cur_rev = task_row["revision"]
        cur_hid = task_row.get("handoff_id")
        if cur_hid is None:
            return False
        cur_revs = [
            r for r in hist.get("reviews", [])
            if r["revision"] == cur_rev and r["handoff_id"] == cur_hid
        ]
        latest = {r["reviewer"].strip().casefold(): r for r in cur_revs}
        active = list(latest.values())
        return bool(active) and all(r["decision"] == "pass" for r in active)

    edit_reviews = edit_hist.get("reviews", [])
    verify_reviews = verify_hist.get("reviews", [])
    has_passing_independent_review = _current_pass(edit_task, edit_hist) or _current_pass(verify_task, verify_hist)
    stale_task_reviews = [
        f"task_review#{r['id']}(task={r['task']},rev={r['revision']})"
        for r in (edit_reviews + verify_reviews)
        if (r["task"] == ep["edit_task_id"] and (r["revision"] != edit_task["revision"] or r["handoff_id"] != edit_task.get("handoff_id")))
        or (r["task"] == ep["verify_task_id"] and (r["revision"] != verify_task["revision"] or r["handoff_id"] != verify_task.get("handoff_id")))
    ]

    invalidated_records = []
    if manuscript_modified:
        for r in baseline.get("review_snapshot", []):
            invalidated_records.append(f"baseline_review#{r['id']}(task={r['task']},reviewer={r['reviewer']})")

    verification = {
        "verified_at": now(),
        "manuscript_modified": manuscript_modified,
        "main_modified": main_modified,
        "companion_modified": companion_modified,
        "baseline_manuscript_sha256": base_ms_hash,
        "revised_manuscript_sha256": rev_ms_hash,
        "baseline_companion_sha256": base_cp_hash,
        "revised_companion_sha256": rev_cp_hash,
        "comparison": {k: v for k, v in comparison.items() if k not in ("diff_text", "companion_diff_text")},
        "diff_stats": comparison["diff_stats"],
        "companion_diff_stats": comparison["companion_diff_stats"],
        "diagnostics_before": diag_before,
        "diagnostics_after": diag_after,
        "pdf_build": pdf_check,
        "researchproof": proof_check,
        "invalidated_proof_claims": invalidated_claims,
        "invalidated_baseline_reviews": invalidated_records,
        "stale_task_reviews": stale_task_reviews,
        "has_passing_independent_review": has_passing_independent_review,
        "fresh_independent_review_required": not has_passing_independent_review,
        "disclaimer": DIAGNOSTIC_DISCLAIMER,
    }
    return verification, comparison, nmap_rel


def verify_editorial_pass(
    store: Store,
    pass_id: str,
    *,
    notation_map_path: str | Path | None = None,
    build_pdf: bool = False,
) -> dict[str, Any]:
    """Run post-editorial deterministic checks, ResearchProof validation, and review-freshness audit."""
    ep = get_editorial_pass(store, pass_id)
    baseline = get_baseline(store, ep["baseline_id"])
    verification, comparison, nmap_rel = _evaluate_verification(
        store,
        ep,
        baseline,
        notation_map_path=notation_map_path,
        build_pdf=build_pdf,
    )

    flagged = bool(
        verification["invalidated_proof_claims"]
        or comparison["unresolved_refs_main"]
        or comparison["unresolved_refs_companion"]
    )
    has_open_sci_flags = False
    if ep.get("scientific_flags"):
        statuses = {t["id"]: t["status"] for t in store.status()}
        has_open_sci_flags = any(statuses.get(f["scientific_task_id"]) != "approved" for f in ep["scientific_flags"])

    if flagged:
        next_status = "verification_flagged"
    elif has_open_sci_flags:
        next_status = "scientific_concern_flagged"
    elif ep["status"] == "accepted":
        next_status = "accepted"
    else:
        next_status = "verified"

    with store.transaction() as db:
        ensure_editorial_schema(db)
        db.execute(
            """UPDATE editorial_passes SET
                notation_map_path=?, verification_json=?, status=?, updated=?
               WHERE id=?""",
            (
                nmap_rel,
                json.dumps(verification, ensure_ascii=False),
                next_status,
                now(),
                ep["id"],
            ),
        )
    cur_lc = get_lifecycle(store, project=ep["project"])
    if cur_lc["phase"] == "editorial_refinement":
        set_lifecycle_phase(
            store,
            "post_editorial_verification",
            actor="editorial_verifier",
            actor_kind="ai",
            reason=f"Post-editorial deterministic verification completed for {ep['id']}",
            project=ep["project"],
            evidence={"pass_id": ep["id"], "manuscript_modified": verification["manuscript_modified"]},
        )
    return {
        "pass_id": ep["id"],
        "diff_text": comparison["diff_text"],
        "companion_diff_text": comparison.get("companion_diff_text", ""),
        "verification": verification,
    }


def generate_editorial_report(
    store: Store,
    pass_id: str,
    *,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Generate all 9 required deliverables for an editorial pass."""
    ep = get_editorial_pass(store, pass_id)
    baseline = get_baseline(store, ep["baseline_id"])
    if not ep.get("verification"):
        ver_res = verify_editorial_pass(store, pass_id)
        ep = get_editorial_pass(store, pass_id)
    else:
        verification, comparison, _ = _evaluate_verification(store, ep, baseline)
        ver_res = {
            "pass_id": ep["id"],
            "diff_text": comparison["diff_text"],
            "companion_diff_text": comparison.get("companion_diff_text", ""),
            "verification": verification,
        }

    rev_ms_file, rev_cp_file = _locate_revised_files(store, ep, baseline)

    dest = (
        _resolve_workspace_dir(store, output_dir)
        if output_dir
        else store.directory / "editorial" / "passes" / ep["id"] / "deliverables"
    )
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    revised_dir = dest / "revised"
    revised_dir.mkdir(mode=0o700, exist_ok=True)
    shutil.copy2(rev_ms_file, revised_dir / rev_ms_file.name)
    if rev_cp_file:
        cp_dest_name = rev_cp_file.name if rev_cp_file.name != rev_ms_file.name else f"companion_{rev_cp_file.name}"
        shutil.copy2(rev_cp_file, revised_dir / cp_dest_name)

    # 2. Preserved baseline reference
    (dest / "baseline_ref.json").write_text(
        json.dumps(
            {
                "baseline_id": baseline["id"],
                "snapshot_dir": baseline["snapshot_dir"],
                "git_commit": baseline.get("git_commit"),
                "git_branch": baseline.get("git_branch"),
                "file_hashes": baseline["file_hashes"],
                "proof_snapshot": baseline["proof_snapshot"],
                "review_snapshot": baseline["review_snapshot"],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # 3. Original-versus-revised diff
    diff_out = ver_res["diff_text"]
    if ver_res.get("companion_diff_text"):
        diff_out = (diff_out + "\n\n" + ver_res["companion_diff_text"]).strip()
    (dest / "manuscript.diff").write_text(diff_out + "\n", encoding="utf-8")

    # 4. Editorial change log
    changelog = ep.get("changelog") or []
    cl_lines = [
        f"# Editorial Change Log — {ep['id']} ({ep['pass_type']})",
        "",
        f"- **Baseline:** `{baseline['id']}`",
        f"- **Diff Stats:** +{ver_res['verification']['diff_stats']['added_lines']} / -{ver_res['verification']['diff_stats']['removed_lines']} lines",
        "",
        "## Recorded Changes & Relocated/Condensed Material",
    ]
    if changelog:
        for entry in changelog:
            cl_lines.append(f"- {json.dumps(entry, ensure_ascii=False)}")
    else:
        cl_lines.append("- Automatic diff recorded in `manuscript.diff`.")
    (dest / "editorial_changelog.md").write_text("\n".join(cl_lines) + "\n", encoding="utf-8")

    # 5. Notation mapping (if applicable)
    comp = ver_res["verification"]["comparison"]
    nmap = comp.get("notation_checks", {}).get("mappings") or {}
    (dest / "notation_mapping.json").write_text(
        json.dumps(comp.get("notation_checks", {}), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    nm_lines = [f"# Notation Mapping — {ep['id']}", ""]
    if nmap:
        for old_s, new_s in nmap.items():
            nm_lines.append(f"- `{old_s}` -> `{new_s}`")
    else:
        nm_lines.append("No notation symbol changes recorded for this pass.")
    (dest / "notation_mapping.md").write_text("\n".join(nm_lines) + "\n", encoding="utf-8")

    # 6. Before-and-after readability and complexity assessment
    rc_payload = {
        "before": ver_res["verification"]["diagnostics_before"],
        "after": ver_res["verification"]["diagnostics_after"],
        "disclaimer": DIAGNOSTIC_DISCLAIMER,
    }
    (dest / "readability_complexity_report.json").write_text(
        json.dumps(rc_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (dest / "readability_complexity_report.md").write_text(
        "\n".join([
            f"# Readability & Complexity Diagnostics — {ep['id']}",
            "",
            f"> {DIAGNOSTIC_DISCLAIMER}",
            "",
            f"- **Words:** {rc_payload['before']['word_count']} -> {rc_payload['after']['word_count']}",
            f"- **Avg sentence words:** {rc_payload['before']['avg_sentence_words']} -> {rc_payload['after']['avg_sentence_words']}",
            f"- **AI cliché hits:** {rc_payload['before']['ai_cliche_total']} -> {rc_payload['after']['ai_cliche_total']}",
            f"- **Distinct math symbols:** {rc_payload['before']['math_complexity']['distinct_symbol_tokens']} -> {rc_payload['after']['math_complexity']['distinct_symbol_tokens']}",
            "",
        ]),
        encoding="utf-8",
    )

    # 7. Scientific preservation report
    pres_payload = {
        "scientific_equivalence_status": comp["scientific_equivalence_status"],
        "proof_by_text_similarity_prohibited": True,
        "formal_environments": comp["formal_environments"],
        "numeric_changes": comp["numeric_changes"],
        "citations": comp["citations"],
        "unresolved_refs_main": comp["unresolved_refs_main"],
        "unresolved_refs_companion": comp["unresolved_refs_companion"],
        "invalidated_proof_claims": ver_res["verification"]["invalidated_proof_claims"],
        "invalidated_baseline_reviews": ver_res["verification"]["invalidated_baseline_reviews"],
    }
    (dest / "scientific_preservation_report.json").write_text(
        json.dumps(pres_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (dest / "scientific_preservation_report.md").write_text(
        "\n".join([
            f"# Scientific Preservation Report — {ep['id']}",
            "",
            f"- **Status:** `{pres_payload['scientific_equivalence_status']}`",
            f"- **Modified critical math environments:** {pres_payload['formal_environments']['modified_critical_math']}",
            f"- **Numeric changes:** removed={pres_payload['numeric_changes']['removed_or_decreased']}, added={pres_payload['numeric_changes']['added_or_increased']}",
            f"- **Dropped citations:** {pres_payload['citations']['dropped']}",
            f"- **Invalidated ResearchProof claims:** {pres_payload['invalidated_proof_claims']}",
            "",
        ]),
        encoding="utf-8",
    )

    # 8. Independent verification results
    (dest / "verification_results.json").write_text(
        json.dumps(ver_res["verification"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # 9. Outstanding author decisions
    decisions_payload = {
        "scientific_flags": ep.get("scientific_flags") or [],
        "author_decisions": ep.get("author_decisions") or [],
        "fresh_independent_review_required": ver_res["verification"]["fresh_independent_review_required"],
        "has_passing_independent_review": ver_res["verification"]["has_passing_independent_review"],
    }
    (dest / "author_decisions.json").write_text(
        json.dumps(decisions_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    ad_lines = [f"# Outstanding Author Decisions — {ep['id']}", ""]
    for flag in decisions_payload["scientific_flags"]:
        ad_lines.append(f"- [SCIENTIFIC FLAG -> {flag['scientific_task_id']}] {flag['title']}: {flag['objective']}")
    for dec in decisions_payload["author_decisions"]:
        ad_lines.append(f"- [{dec.get('status', 'open')}] {dec.get('summary')}")
    if not decisions_payload["scientific_flags"] and not decisions_payload["author_decisions"]:
        ad_lines.append("- Review diff, preservation report, and independent verification before accepting.")
    (dest / "author_decisions.md").write_text("\n".join(ad_lines) + "\n", encoding="utf-8")

    rel_dest = _relpath(store, dest) if dest.is_relative_to(store.root) else str(dest)
    with store.transaction() as db:
        ensure_editorial_schema(db)
        db.execute("UPDATE editorial_passes SET deliverables_dir=?, updated=? WHERE id=?", (rel_dest, now(), ep["id"]))

    return {
        "pass_id": ep["id"],
        "deliverables_dir": rel_dest,
        "deliverables": {
            "revised_manuscript": str((revised_dir / rev_ms_file.name)),
            "baseline_ref": str(dest / "baseline_ref.json"),
            "diff": str(dest / "manuscript.diff"),
            "changelog": str(dest / "editorial_changelog.md"),
            "notation_mapping": str(dest / "notation_mapping.json"),
            "readability_complexity": str(dest / "readability_complexity_report.json"),
            "scientific_preservation": str(dest / "scientific_preservation_report.json"),
            "verification_results": str(dest / "verification_results.json"),
            "author_decisions": str(dest / "author_decisions.json"),
        },
        "verification": ver_res["verification"],
    }


def flag_scientific_concern(
    store: Store,
    pass_id: str,
    *,
    title: str,
    objective: str,
    acceptance: str,
    actor: str = "editorial_agent",
    return_to_scientific: bool = False,
    researcher: str | None = None,
) -> dict[str, Any]:
    """Create a dedicated scientific task + human escalation when an editorial pass uncovers a scientific issue."""
    ep = get_editorial_pass(store, pass_id)
    sci_tid = f"SCI-{uuid.uuid4().hex[:6].upper()}"
    store.create(
        sci_tid,
        nonempty(title, "title"),
        ep["project"],
        nonempty(objective, "objective"),
        nonempty(acceptance, "acceptance"),
    )
    prompt_body = (
        f"SCIENTIFIC CONCERN FLAGGED DURING EDITORIAL PASS {ep['id']} ({ep['pass_type']})\n"
        f"Flagged by: {actor}\n"
        f"Objective:\n{objective}\n\n"
        f"Acceptance Criteria:\n{acceptance}\n"
    )
    store.prompt(sci_tid, prompt_body, actor)
    configure_task(
        store,
        sci_tid,
        priority=15,
        task_type="scientific_investigation",
        required_capabilities=[CAPABILITY_MATHEMATICAL_ANALYSIS],
        review_required_capabilities=[CAPABILITY_VERIFICATION, CAPABILITY_MATHEMATICAL_ANALYSIS],
        delegated_acceptance_mode="human_approved_only",
        autonomous_decision_policy="human_only",
    )

    edit_hist = store.history(ep["edit_task_id"])
    rev = max([p["revision"] for p in edit_hist["prompts"]] or [1])
    dec_actor = researcher.strip() if (researcher and researcher.strip()) else actor
    dec_kind = "human" if (researcher and researcher.strip()) else "supervisor_ai"
    decision = record_decision(
        store,
        tid=ep["edit_task_id"],
        prompt_revision=rev,
        decision_type="scientific_concern_flagged",
        actor=dec_actor,
        actor_kind=dec_kind,
        outcome=f"created_{sci_tid}",
        rationale=objective,
        evidence={"scientific_task_id": sci_tid, "pass_id": ep["id"]},
        escalated_to_human=True,
        resolved=False,
    )

    flag_entry = {
        "scientific_task_id": sci_tid,
        "title": title,
        "objective": objective,
        "actor": actor,
        "created": now(),
    }
    decision_entry = {
        "status": "open",
        "kind": "scientific_concern",
        "scientific_task_id": sci_tid,
        "summary": f"Resolve scientific task {sci_tid}: {title}",
    }
    with store.transaction() as db:
        ensure_editorial_schema(db)
        row = db.execute("SELECT scientific_flags_json, author_decisions_json FROM editorial_passes WHERE id=?", (ep["id"],)).fetchone()
        flags = json.loads(row["scientific_flags_json"])
        decs = json.loads(row["author_decisions_json"])
        flags.append(flag_entry)
        decs.append(decision_entry)
        db.execute(
            "UPDATE editorial_passes SET scientific_flags_json=?, author_decisions_json=?, status='scientific_concern_flagged', updated=? WHERE id=?",
            (json.dumps(flags, ensure_ascii=False), json.dumps(decs, ensure_ascii=False), now(), ep["id"]),
        )

    lifecycle_res = None
    if return_to_scientific:
        if researcher and researcher.strip():
            lifecycle_res = set_lifecycle_phase(
                store,
                "scientific_development",
                actor=researcher.strip(),
                actor_kind="human",
                reason=f"Returned to scientific development for {sci_tid}: {title}",
                project=ep["project"],
                evidence={"scientific_task_id": sci_tid, "pass_id": ep["id"]},
            )
        else:
            lifecycle_res = recommend_lifecycle_phase(
                store,
                "scientific_development",
                actor=actor,
                evidence={"scientific_task_id": sci_tid, "pass_id": ep["id"], "summary": objective},
                project=ep["project"],
                rationale=f"Scientific concern flagged in {ep['id']}: {title}",
            )

    return {
        "pass_id": ep["id"],
        "scientific_task_id": sci_tid,
        "decision": decision,
        "lifecycle": lifecycle_res,
    }


def accept_editorial_pass(
    store: Store,
    pass_id: str,
    *,
    researcher: str,
    note: str,
    handoff_id: int | None = None,
) -> dict[str, Any]:
    """Record explicit researcher acceptance after verification and independent review."""
    res_clean = nonempty(researcher, "researcher").strip()
    note_clean = nonempty(note, "note").strip()
    ep = get_editorial_pass(store, pass_id)
    ver = ep.get("verification") or {}
    if not ver:
        raise ResearchError("Run `research editorial verify` before accepting an editorial pass")
    if ep["status"] == "rework_requested":
        raise ResearchError("Editorial pass has pending rework; complete rework and re-verify before accepting")
    if ep["status"] == "verification_flagged" or ver.get("invalidated_proof_claims"):
        raise ResearchError(
            "Cannot accept editorial pass while verification flags or invalidated ResearchProof claims remain"
        )
    comp = ver.get("comparison") or {}
    if comp.get("unresolved_refs_main") or comp.get("unresolved_refs_companion"):
        raise ResearchError("Cannot accept editorial pass with unresolved cross-references")
    if ep.get("scientific_flags"):
        open_flags = [f["scientific_task_id"] for f in ep["scientific_flags"]]
        statuses = {t["id"]: t["status"] for t in store.status()}
        unapproved = [tid for tid in open_flags if statuses.get(tid) != "approved"]
        if unapproved:
            raise ResearchError(
                f"Cannot accept editorial pass while flagged scientific task(s) are unapproved: {', '.join(unapproved)}"
            )

    edit_hist = store.history(ep["edit_task_id"])
    edit_task = next(t for t in store.status() if t["id"] == ep["edit_task_id"])
    if edit_task["status"] == "review":
        target_hid = handoff_id or edit_task["handoff_id"]
        store.approve(ep["edit_task_id"], res_clean, note_clean, target_hid)
    elif edit_task["status"] == "approved":
        if not ver.get("has_passing_independent_review"):
            raise ResearchError(
                f"Editorial pass '{ep['id']}' lacks a current passing independent review."
            )
    else:
        raise ResearchError(
            f"Editorial edit task {ep['edit_task_id']} is in status '{edit_task['status']}' (expected 'review' or 'approved'); "
            "complete execution and independent verification before accepting."
        )

    rev = max([p["revision"] for p in edit_hist["prompts"]] or [1])
    record_decision(
        store,
        tid=ep["edit_task_id"],
        prompt_revision=rev,
        decision_type="editorial_acceptance",
        actor=res_clean,
        actor_kind="human",
        outcome="accepted",
        rationale=note_clean,
        evidence={"pass_id": ep["id"]},
        escalated_to_human=False,
        resolved=True,
    )
    with store.transaction() as db:
        ensure_editorial_schema(db)
        db.execute("UPDATE editorial_passes SET status='accepted', updated=? WHERE id=?", (now(), ep["id"]))
    cur_lc = get_lifecycle(store, project=ep["project"])
    if cur_lc["phase"] in ("editorial_refinement", "post_editorial_verification"):
        set_lifecycle_phase(
            store,
            "researcher_review",
            actor=res_clean,
            actor_kind="human",
            reason=f"Researcher accepted editorial pass {ep['id']}: {note_clean}",
            project=ep["project"],
            evidence={"pass_id": ep["id"]},
        )
    return get_editorial_pass(store, ep["id"])


def rework_editorial_pass(
    store: Store,
    pass_id: str,
    *,
    researcher: str,
    reason: str,
    sections: list[str] | None = None,
) -> dict[str, Any]:
    """Request rework on an editorial pass by saving a new prompt revision while preserving history."""
    res_clean = nonempty(researcher, "researcher").strip()
    reason_clean = nonempty(reason, "reason").strip()
    ep = get_editorial_pass(store, pass_id)
    edit_hist = store.history(ep["edit_task_id"])
    latest_prompt = edit_hist["prompts"][-1]["body"]
    scope_line = f"\nRework target sections: {', '.join(sections)}" if sections else ""
    new_prompt = f"{latest_prompt}\n\n[Researcher Rework Request by {res_clean}]: {reason_clean}{scope_line}"
    new_rev = store.prompt(ep["edit_task_id"], new_prompt, res_clean)

    # Also advance verify_task_id if idle so prior verification reviews cannot satisfy the reworked revision
    verify_task = next(t for t in store.status() if t["id"] == ep["verify_task_id"])
    if verify_task["status"] != "running":
        v_hist = store.history(ep["verify_task_id"])
        v_prompt = v_hist["prompts"][-1]["body"]
        store.prompt(
            ep["verify_task_id"],
            f"{v_prompt}\n\n[Re-verify after rework rev={new_rev} by {res_clean}]: {reason_clean}",
            res_clean,
        )

    record_decision(
        store,
        tid=ep["edit_task_id"],
        prompt_revision=new_rev,
        decision_type="editorial_rework",
        actor=res_clean,
        actor_kind="human",
        outcome="rework_requested",
        rationale=reason_clean,
        evidence={"pass_id": ep["id"], "sections": sections or []},
        escalated_to_human=False,
        resolved=True,
    )
    with store.transaction() as db:
        ensure_editorial_schema(db)
        db.execute(
            "UPDATE editorial_passes SET status='rework_requested', verification_json='{}', updated=? WHERE id=?",
            (now(), ep["id"]),
        )
    return {"pass": get_editorial_pass(store, ep["id"]), "new_prompt_revision": new_rev}


def editorial_status(
    store: Store,
    *,
    pass_id: str | None = None,
    project: str = "default",
) -> dict[str, Any]:
    """Summarize lifecycle state, standards configuration, and editorial passes."""
    if pass_id:
        ep = get_editorial_pass(store, pass_id)
        return {
            "pass": ep,
            "baseline": get_baseline(store, ep["baseline_id"]),
            "lifecycle": get_lifecycle(store, project=ep["project"]),
        }
    return {
        "lifecycle": get_lifecycle(store, project=project),
        "config": get_editorial_config(store, project=project),
        "passes": list_editorial_passes(store, project=project),
    }
