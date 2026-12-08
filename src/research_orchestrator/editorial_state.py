"""Additive SQLite state for research lifecycle phases and academic editorial workflows.

Keeps PRAGMA user_version = 1 and leaves v0.1/v0.2/v0.3 databases untouched
when editorial or lifecycle commands are not used.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from .policy import (
    CAPABILITY_ADVANCED_MATH,
    CAPABILITY_EDITORIAL_PROSE,
    CAPABILITY_MATHEMATICAL_ANALYSIS,
    CAPABILITY_MATHEMATICAL_EXPOSITION,
    CAPABILITY_VERIFICATION,
)
from .store import ResearchError, Store, nonempty, now


RESEARCH_PHASES: tuple[str, ...] = (
    "discovery",
    "scientific_development",
    "scientific_verification",
    "editorial_refinement",
    "post_editorial_verification",
    "researcher_review",
    "submission_preparation",
)

HUMAN_GATED_PHASES: frozenset[str] = frozenset({
    "editorial_refinement",
    "submission_preparation",
})

EDITORIAL_PASS_TYPES: dict[str, dict[str, Any]] = {
    "prose": {
        "title": "Natural academic prose and humanization",
        "description": "Eliminate generic/mechanical phrasing, improve sentence rhythm and disciplinary precision without altering scientific content.",
        "math_sensitive": False,
        "required_capabilities": (CAPABILITY_EDITORIAL_PROSE,),
        "review_required_capabilities": (CAPABILITY_VERIFICATION,),
    },
    "narrative": {
        "title": "Narrative and research storytelling",
        "description": "Strengthen central research question, logical arc, and cross-section narrative alignment.",
        "math_sensitive": False,
        "required_capabilities": (CAPABILITY_EDITORIAL_PROSE,),
        "review_required_capabilities": (CAPABILITY_VERIFICATION,),
    },
    "notation": {
        "title": "Notation simplification",
        "description": "Reduce unnecessary notation burden while preserving mathematical equivalence and maintaining a complete symbol mapping.",
        "math_sensitive": True,
        "required_capabilities": (
            CAPABILITY_MATHEMATICAL_EXPOSITION,
            CAPABILITY_MATHEMATICAL_ANALYSIS,
            CAPABILITY_ADVANCED_MATH,
        ),
        "review_required_capabilities": (
            CAPABILITY_VERIFICATION,
            CAPABILITY_MATHEMATICAL_ANALYSIS,
            CAPABILITY_ADVANCED_MATH,
        ),
    },
    "math_exposition": {
        "title": "Mathematical exposition",
        "description": "Motivate definitions, assumptions, and theorems, add intuition and operational interpretation while preserving proofs and rigor.",
        "math_sensitive": True,
        "required_capabilities": (
            CAPABILITY_MATHEMATICAL_EXPOSITION,
            CAPABILITY_MATHEMATICAL_ANALYSIS,
            CAPABILITY_ADVANCED_MATH,
        ),
        "review_required_capabilities": (
            CAPABILITY_VERIFICATION,
            CAPABILITY_MATHEMATICAL_ANALYSIS,
            CAPABILITY_ADVANCED_MATH,
        ),
    },
    "introduction": {
        "title": "Introduction and contribution statements",
        "description": "Sharpen motivation, operational trade-off, early literature gap, and 3-5 substantive numbered contributions.",
        "math_sensitive": False,
        "required_capabilities": (CAPABILITY_EDITORIAL_PROSE,),
        "review_required_capabilities": (CAPABILITY_VERIFICATION,),
    },
    "literature": {
        "title": "Literature positioning",
        "description": "Establish intellectual relationships with closest comparators and distinguish problem, method, and insight contributions.",
        "math_sensitive": False,
        "required_capabilities": (CAPABILITY_EDITORIAL_PROSE,),
        "review_required_capabilities": (CAPABILITY_VERIFICATION,),
    },
    "organization": {
        "title": "Section organization",
        "description": "Reduce unnecessary fragmentation, merge minor subsections/environments thoughtfully, and move lengthy derivations to appendix.",
        "math_sensitive": False,
        "required_capabilities": (CAPABILITY_EDITORIAL_PROSE,),
        "review_required_capabilities": (CAPABILITY_VERIFICATION,),
    },
    "numerical": {
        "title": "Numerical and empirical presentation",
        "description": "Organize computational studies around research questions, clarify benchmarks/denominators, and remove internal dev jargon.",
        "math_sensitive": False,
        "required_capabilities": (CAPABILITY_EDITORIAL_PROSE,),
        "review_required_capabilities": (CAPABILITY_VERIFICATION,),
    },
    "tables_figures": {
        "title": "Tables and figures",
        "description": "Ensure publication-grade restrained visual design, self-contained captions, and clear units/benchmarks.",
        "math_sensitive": False,
        "required_capabilities": (CAPABILITY_EDITORIAL_PROSE,),
        "review_required_capabilities": (CAPABILITY_VERIFICATION,),
    },
    "abstract_conclusion": {
        "title": "Abstract and conclusion",
        "description": "Align abstract with research positioning and synthesize implications, specific limitations, and grounded future directions.",
        "math_sensitive": False,
        "required_capabilities": (CAPABILITY_EDITORIAL_PROSE,),
        "review_required_capabilities": (CAPABILITY_VERIFICATION,),
    },
    "length_redundancy": {
        "title": "Redundancy and manuscript length",
        "description": "Remove cross-section repetition and tighten exposition without sacrificing rigor or required qualifications.",
        "math_sensitive": False,
        "required_capabilities": (CAPABILITY_EDITORIAL_PROSE,),
        "review_required_capabilities": (CAPABILITY_VERIFICATION,),
    },
    "journal_formatting": {
        "title": "Journal formatting",
        "description": "Apply target journal formatting conventions, LaTeX one-sentence-per-line style, and e-companion alignment.",
        "math_sensitive": False,
        "required_capabilities": (CAPABILITY_EDITORIAL_PROSE,),
        "review_required_capabilities": (CAPABILITY_VERIFICATION,),
    },
    "referee_assessment": {
        "title": "Final editorial referee assessment",
        "description": "Evaluate manuscript from the perspective of an experienced journal referee and flag remaining weaknesses explicitly.",
        "math_sensitive": True,
        "required_capabilities": (CAPABILITY_VERIFICATION, CAPABILITY_MATHEMATICAL_ANALYSIS),
        "review_required_capabilities": (CAPABILITY_VERIFICATION, CAPABILITY_MATHEMATICAL_ANALYSIS),
    },
    "comprehensive": {
        "title": "Comprehensive editorial refinement",
        "description": "Full multi-aspect scholarly refinement across narrative, exposition, math clarity, organization, and referee readiness.",
        "math_sensitive": True,
        "required_capabilities": (
            CAPABILITY_EDITORIAL_PROSE,
            CAPABILITY_MATHEMATICAL_EXPOSITION,
            CAPABILITY_MATHEMATICAL_ANALYSIS,
        ),
        "review_required_capabilities": (
            CAPABILITY_VERIFICATION,
            CAPABILITY_MATHEMATICAL_ANALYSIS,
        ),
    },
}


EDITORIAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS research_lifecycle(
    project TEXT PRIMARY KEY,
    phase TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_by_kind TEXT NOT NULL CHECK(updated_by_kind IN ('human', 'ai')),
    reason TEXT NOT NULL DEFAULT '',
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lifecycle_transitions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    from_phase TEXT,
    to_phase TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('applied', 'recommended')),
    actor TEXT NOT NULL,
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('human', 'ai')),
    rationale TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS editorial_configs(
    project TEXT PRIMARY KEY,
    manuscript_path TEXT,
    companion_path TEXT,
    proof_ledger_path TEXT,
    journal TEXT NOT NULL DEFAULT '',
    standards_layers_json TEXT NOT NULL DEFAULT '{}',
    overrides_json TEXT NOT NULL DEFAULT '{}',
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS editorial_baselines(
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    manuscript_path TEXT NOT NULL,
    companion_path TEXT,
    git_commit TEXT,
    git_branch TEXT,
    file_hashes_json TEXT NOT NULL,
    scientific_snapshot_json TEXT NOT NULL,
    proof_snapshot_json TEXT NOT NULL DEFAULT '{}',
    review_snapshot_json TEXT NOT NULL DEFAULT '[]',
    snapshot_dir TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS editorial_assessments(
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    manuscript_path TEXT NOT NULL,
    companion_path TEXT,
    sections_json TEXT NOT NULL DEFAULT '[]',
    scores_json TEXT NOT NULL,
    findings_json TEXT NOT NULL,
    revision_plan_json TEXT NOT NULL,
    report_path TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS editorial_passes(
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    pass_type TEXT NOT NULL,
    sections_json TEXT NOT NULL DEFAULT '[]',
    baseline_id TEXT NOT NULL REFERENCES editorial_baselines(id),
    edit_task_id TEXT NOT NULL REFERENCES tasks(id),
    verify_task_id TEXT NOT NULL REFERENCES tasks(id),
    standards_hash TEXT NOT NULL,
    branch TEXT,
    status TEXT NOT NULL,
    notation_map_path TEXT,
    changelog_json TEXT NOT NULL DEFAULT '[]',
    scientific_flags_json TEXT NOT NULL DEFAULT '[]',
    author_decisions_json TEXT NOT NULL DEFAULT '[]',
    verification_json TEXT NOT NULL DEFAULT '{}',
    deliverables_dir TEXT,
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
"""


def ensure_editorial_schema(db: sqlite3.Connection) -> None:
    """Create additive editorial and lifecycle tables inside an open transaction."""
    for stmt in EDITORIAL_SCHEMA.split(";"):
        if stmt.strip():
            db.execute(stmt)


def editorial_tables_present(db: sqlite3.Connection) -> bool:
    row = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='editorial_passes'"
    ).fetchone()
    return row is not None


def _validate_phase(phase: str) -> str:
    clean = str(phase or "").strip().casefold()
    if clean not in RESEARCH_PHASES:
        raise ResearchError(
            f"Unknown research lifecycle phase '{phase}'. Valid phases: {', '.join(RESEARCH_PHASES)}"
        )
    return clean


def _validate_project(project: str | None) -> str:
    return nonempty(project or "default", "project").strip()


def get_lifecycle(store: Store, project: str = "default") -> dict[str, Any]:
    """Return current lifecycle phase and pending AI recommendations for a project."""
    proj = _validate_project(project)
    with store.transaction() as db:
        ensure_editorial_schema(db)
        row = db.execute("SELECT * FROM research_lifecycle WHERE project=?", (proj,)).fetchone()
        recs = db.execute(
            "SELECT * FROM lifecycle_transitions WHERE project=? AND status='recommended' ORDER BY id DESC LIMIT 5",
            (proj,),
        ).fetchall()
    recommendations = []
    for r in recs:
        item = dict(r)
        item["evidence"] = json.loads(item.pop("evidence_json"))
        recommendations.append(item)
    if row is None:
        return {
            "project": proj,
            "phase": "scientific_development",
            "initialized": False,
            "updated_by": None,
            "updated_by_kind": None,
            "reason": "Default initial phase before explicit lifecycle record",
            "updated": None,
            "pending_recommendations": recommendations,
        }
    res = dict(row)
    res["initialized"] = True
    res["pending_recommendations"] = recommendations
    return res


def set_lifecycle_phase(
    store: Store,
    phase: str,
    *,
    actor: str,
    actor_kind: str = "human",
    reason: str,
    project: str = "default",
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Transition a project's persistent research lifecycle phase with human-gate enforcement."""
    proj = _validate_project(project)
    target = _validate_phase(phase)
    actor_clean = nonempty(actor, "actor").strip()
    reason_clean = nonempty(reason, "reason").strip()
    kind = str(actor_kind or "human").strip().casefold()
    if kind not in ("human", "ai"):
        raise ResearchError("actor_kind must be 'human' or 'ai'")
    if kind != "human" and target in HUMAN_GATED_PHASES:
        raise ResearchError(
            f"AI cannot autonomously transition to '{target}'. "
            "Record a recommendation via `research lifecycle recommend` so the researcher can decide."
        )
    ts = now()
    with store.transaction() as db:
        ensure_editorial_schema(db)
        existing = db.execute("SELECT phase FROM research_lifecycle WHERE project=?", (proj,)).fetchone()
        from_phase = existing["phase"] if existing else None
        db.execute(
            """INSERT INTO research_lifecycle(project, phase, updated_by, updated_by_kind, reason, updated)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(project) DO UPDATE SET
                   phase=excluded.phase,
                   updated_by=excluded.updated_by,
                   updated_by_kind=excluded.updated_by_kind,
                   reason=excluded.reason,
                   updated=excluded.updated""",
            (proj, target, actor_clean, kind, reason_clean, ts),
        )
        db.execute(
            """INSERT INTO lifecycle_transitions(
                project, from_phase, to_phase, status, actor, actor_kind, rationale, evidence_json, created
               ) VALUES(?, ?, ?, 'applied', ?, ?, ?, ?, ?)""",
            (proj, from_phase, target, actor_clean, kind, reason_clean, json.dumps(evidence or {}, ensure_ascii=False), ts),
        )
    return get_lifecycle(store, proj)


def recommend_lifecycle_phase(
    store: Store,
    phase: str,
    *,
    actor: str,
    evidence: dict[str, Any] | str,
    project: str = "default",
    rationale: str | None = None,
) -> dict[str, Any]:
    """Record an AI recommendation for a phase transition without changing active phase."""
    proj = _validate_project(project)
    target = _validate_phase(phase)
    actor_clean = nonempty(actor, "actor").strip()
    if isinstance(evidence, str):
        ev_text = nonempty(evidence, "evidence").strip()
        ev_dict: dict[str, Any] = {"summary": ev_text}
        rat = rationale or ev_text
    elif isinstance(evidence, dict):
        if not evidence:
            raise ResearchError("evidence must be non-empty")
        ev_dict = dict(evidence)
        rat = nonempty(rationale or str(ev_dict.get("summary") or "Supporting evidence provided"), "rationale").strip()
    else:
        raise ResearchError("evidence must be a non-empty string or dict")
    ts = now()
    with store.transaction() as db:
        ensure_editorial_schema(db)
        cur = db.execute("SELECT phase FROM research_lifecycle WHERE project=?", (proj,)).fetchone()
        from_phase = cur["phase"] if cur else "scientific_development"
        cur_ins = db.execute(
            """INSERT INTO lifecycle_transitions(
                project, from_phase, to_phase, status, actor, actor_kind, rationale, evidence_json, created
               ) VALUES(?, ?, ?, 'recommended', ?, 'ai', ?, ?, ?)""",
            (proj, from_phase, target, actor_clean, rat, json.dumps(ev_dict, ensure_ascii=False), ts),
        )
        rec_id = cur_ins.lastrowid
    return {
        "id": rec_id,
        "project": proj,
        "from_phase": from_phase,
        "recommended_phase": target,
        "status": "recommended",
        "actor": actor_clean,
        "actor_kind": "ai",
        "rationale": rat,
        "evidence": ev_dict,
        "applied": False,
        "created": ts,
    }


def list_lifecycle_history(store: Store, project: str = "default") -> list[dict[str, Any]]:
    """Return full chronological lifecycle transition and recommendation log."""
    proj = _validate_project(project)
    with store.transaction() as db:
        ensure_editorial_schema(db)
        rows = db.execute(
            "SELECT * FROM lifecycle_transitions WHERE project=? ORDER BY id ASC",
            (proj,),
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["evidence"] = json.loads(item.pop("evidence_json"))
        out.append(item)
    return out


def get_editorial_config(store: Store, project: str = "default") -> dict[str, Any]:
    proj = _validate_project(project)
    with store.transaction() as db:
        ensure_editorial_schema(db)
        row = db.execute("SELECT * FROM editorial_configs WHERE project=?", (proj,)).fetchone()
    if row is None:
        return {
            "project": proj,
            "manuscript_path": None,
            "companion_path": None,
            "proof_ledger_path": None,
            "journal": "",
            "standards_layers": {},
            "overrides": {},
            "updated": None,
        }
    item = dict(row)
    item["standards_layers"] = json.loads(item.pop("standards_layers_json"))
    item["overrides"] = json.loads(item.pop("overrides_json"))
    return item


def upsert_editorial_config(
    store: Store,
    *,
    project: str = "default",
    manuscript_path: str | None = None,
    companion_path: str | None = None,
    proof_ledger_path: str | None = None,
    journal: str | None = None,
    standards_layers: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _validate_project(project)
    ts = now()
    with store.transaction() as db:
        ensure_editorial_schema(db)
        existing = db.execute("SELECT * FROM editorial_configs WHERE project=?", (proj,)).fetchone()
        if existing is None:
            db.execute(
                """INSERT INTO editorial_configs(
                    project, manuscript_path, companion_path, proof_ledger_path,
                    journal, standards_layers_json, overrides_json, updated
                   ) VALUES(?,?,?,?,?,?,?,?)""",
                (
                    proj,
                    manuscript_path,
                    companion_path,
                    proof_ledger_path,
                    journal or "",
                    json.dumps(standards_layers or {}, ensure_ascii=False),
                    json.dumps(overrides or {}, ensure_ascii=False),
                    ts,
                ),
            )
        else:
            cur = dict(existing)
            db.execute(
                """UPDATE editorial_configs SET
                    manuscript_path=?, companion_path=?, proof_ledger_path=?,
                    journal=?, standards_layers_json=?, overrides_json=?, updated=?
                   WHERE project=?""",
                (
                    manuscript_path if manuscript_path is not None else cur["manuscript_path"],
                    companion_path if companion_path is not None else cur["companion_path"],
                    proof_ledger_path if proof_ledger_path is not None else cur["proof_ledger_path"],
                    journal if journal is not None else cur["journal"],
                    json.dumps(standards_layers, ensure_ascii=False)
                    if standards_layers is not None
                    else cur["standards_layers_json"],
                    json.dumps(overrides, ensure_ascii=False)
                    if overrides is not None
                    else cur["overrides_json"],
                    ts,
                    proj,
                ),
            )
    return get_editorial_config(store, proj)


def _decode_pass_row(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["sections"] = json.loads(item.pop("sections_json"))
    item["changelog"] = json.loads(item.pop("changelog_json"))
    item["scientific_flags"] = json.loads(item.pop("scientific_flags_json"))
    item["author_decisions"] = json.loads(item.pop("author_decisions_json"))
    item["verification"] = json.loads(item.pop("verification_json"))
    return item


def get_editorial_pass(store: Store, pass_id: str) -> dict[str, Any]:
    pid = nonempty(pass_id, "pass_id").strip()
    with store.transaction() as db:
        ensure_editorial_schema(db)
        row = db.execute("SELECT * FROM editorial_passes WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise ResearchError(f"Unknown editorial pass: {pid}")
    return _decode_pass_row(row)


def list_editorial_passes(store: Store, project: str | None = None) -> list[dict[str, Any]]:
    with store.transaction() as db:
        ensure_editorial_schema(db)
        if project:
            proj = _validate_project(project)
            rows = db.execute(
                "SELECT * FROM editorial_passes WHERE project=? ORDER BY created DESC, rowid DESC",
                (proj,),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM editorial_passes ORDER BY created DESC, rowid DESC"
            ).fetchall()
    return [_decode_pass_row(r) for r in rows]


def get_baseline(store: Store, baseline_id: str) -> dict[str, Any]:
    bid = nonempty(baseline_id, "baseline_id").strip()
    with store.transaction() as db:
        ensure_editorial_schema(db)
        row = db.execute("SELECT * FROM editorial_baselines WHERE id=?", (bid,)).fetchone()
    if row is None:
        raise ResearchError(f"Unknown baseline: {bid}")
    item = dict(row)
    item["file_hashes"] = json.loads(item.pop("file_hashes_json"))
    item["scientific_snapshot"] = json.loads(item.pop("scientific_snapshot_json"))
    item["proof_snapshot"] = json.loads(item.pop("proof_snapshot_json"))
    item["review_snapshot"] = json.loads(item.pop("review_snapshot_json"))
    return item
