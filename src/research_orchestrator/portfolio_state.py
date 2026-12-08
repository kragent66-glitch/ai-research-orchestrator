"""Central academic portfolio registry, milestones, and GitHub dashboard sync state.

Additive SQLite schema keeping PRAGMA user_version = 1. Each registered research
workspace retains its own authoritative scientific records and independent
verification history.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Mapping
import uuid

from .policy import redact_sensitive
from .store import ResearchError, Store, now, timestamp


VALID_SUBMISSION_STATUSES = (
    "not_submitted",
    "preparing",
    "submitted",
    "under_review",
    "revise_and_resubmit",
    "accepted",
    "published",
)
VALID_EXPORT_LEVELS = (
    "opaque_aliases",
    "aggregate_metrics",
    "project_metadata",
    "authorized_deliverables",
)
VALID_SYNC_MODES = ("manual", "auto_safe")
VALID_MILESTONE_STATUSES = ("planned", "in_progress", "achieved", "deferred")

_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}$")

PORTFOLIO_SCHEMA = """
CREATE TABLE IF NOT EXISTS portfolio_projects(
    project_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    workspace_path TEXT NOT NULL,
    repository TEXT,
    target_journal TEXT NOT NULL DEFAULT '',
    submission_status TEXT NOT NULL DEFAULT 'not_submitted'
        CHECK(submission_status IN ('not_submitted', 'preparing', 'submitted', 'under_review', 'revise_and_resubmit', 'accepted', 'published')),
    priority INTEGER NOT NULL DEFAULT 50,
    due TEXT,
    last_sync_at TEXT,
    last_sync_status TEXT NOT NULL DEFAULT 'never',
    last_sync_digest TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    registered_at TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS portfolio_milestones(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES portfolio_projects(project_id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    due TEXT,
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK(status IN ('planned', 'in_progress', 'achieved', 'deferred')),
    linked_task TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_portfolio_milestones_project ON portfolio_milestones(project_id);
CREATE TABLE IF NOT EXISTS dashboard_configs(
    name TEXT PRIMARY KEY,
    config_json TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dashboard_item_links(
    id TEXT PRIMARY KEY,
    repository TEXT NOT NULL,
    project_id TEXT NOT NULL,
    local_task_id TEXT NOT NULL,
    alias TEXT NOT NULL,
    issue_number INTEGER,
    issue_node_id TEXT,
    project_item_id TEXT,
    origin TEXT NOT NULL DEFAULT 'local' CHECK(origin IN ('local', 'github_imported')),
    last_synced_hash TEXT NOT NULL DEFAULT '',
    remote_updated_at TEXT,
    local_updated_at TEXT,
    updated TEXT NOT NULL,
    UNIQUE(repository, project_id, local_task_id),
    UNIQUE(repository, issue_number),
    UNIQUE(repository, issue_node_id)
);
CREATE TABLE IF NOT EXISTS dashboard_sync_log(
    id TEXT PRIMARY KEY,
    config_name TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('plan', 'sync', 'conflict', 'error')),
    digest TEXT,
    summary_json TEXT NOT NULL DEFAULT '{}',
    created TEXT NOT NULL
);
"""


def ensure_portfolio_schema(db: sqlite3.Connection) -> None:
    """Create additive portfolio & dashboard sync tables inside an open transaction."""
    for stmt in PORTFOLIO_SCHEMA.split(";"):
        if stmt.strip():
            db.execute(stmt)


def validate_project_id(project_id: str) -> str:
    pid = str(project_id or "").strip()
    if not _PROJECT_ID_RE.fullmatch(pid):
        raise ResearchError("project_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    return pid


def validate_repo_slug(repo: str | None) -> str | None:
    if repo is None or not str(repo).strip():
        return None
    slug = str(repo).strip()
    if not _REPO_SLUG_RE.fullmatch(slug) or slug.split("/")[1] in (".", ".."):
        raise ResearchError(f"Invalid GitHub repository slug: {slug}")
    return slug


def register_portfolio_project(
    store: Store,
    project_id: str,
    workspace_path: Path | str,
    *,
    display_name: str | None = None,
    repository: str | None = None,
    target_journal: str = "",
    submission_status: str = "not_submitted",
    priority: int = 50,
    due: str | None = None,
    require_initialized: bool = True,
) -> dict[str, Any]:
    """Register or update an independent research workspace in the central portfolio registry."""
    pid = validate_project_id(project_id)
    if submission_status not in VALID_SUBMISSION_STATUSES:
        raise ResearchError(f"Unsupported submission_status: {submission_status}")
    repo = validate_repo_slug(repository)
    raw_ws = Path(workspace_path).expanduser()
    if raw_ws.is_symlink():
        raise ResearchError(f"Authorized workspace path must not be a symlink: {redact_sensitive(str(raw_ws))}")
    ws = raw_ws.resolve()
    if ws.is_symlink() or not ws.is_dir():
        raise ResearchError(f"Authorized workspace path must be a real directory: {redact_sensitive(str(ws))}")
    if require_initialized and not (ws / ".research" / "state.sqlite3").is_file():
        raise ResearchError(
            f"Workspace is not initialized (.research/state.sqlite3 missing): {redact_sensitive(str(ws))}"
        )
    due_iso = timestamp(due) if due else None
    prio = int(priority)
    if prio < 0 or prio > 100:
        raise ResearchError("priority must be between 0 and 100")
    ts = now()
    name = str(display_name or pid).strip()[:120]
    journal = str(target_journal or "").strip()[:160]

    with store.transaction() as db:
        ensure_portfolio_schema(db)
        db.execute(
            """INSERT INTO portfolio_projects(
                project_id, display_name, workspace_path, repository,
                target_journal, submission_status, priority, due,
                last_sync_at, last_sync_status, last_sync_digest,
                metadata_json, registered_at, updated
            ) VALUES(?,?,?,?,?,?,?,?,NULL,'never',NULL,'{}',?,?)
            ON CONFLICT(project_id) DO UPDATE SET
                display_name=excluded.display_name,
                workspace_path=excluded.workspace_path,
                repository=COALESCE(excluded.repository, portfolio_projects.repository),
                target_journal=CASE WHEN excluded.target_journal != '' THEN excluded.target_journal ELSE portfolio_projects.target_journal END,
                submission_status=excluded.submission_status,
                priority=excluded.priority,
                due=COALESCE(excluded.due, portfolio_projects.due),
                updated=excluded.updated""",
            (pid, name, str(ws), repo, journal, submission_status, prio, due_iso, ts, ts),
        )
        row = dict(db.execute("SELECT * FROM portfolio_projects WHERE project_id=?", (pid,)).fetchone())
    row["metadata"] = json.loads(row.pop("metadata_json"))
    return row


def unregister_portfolio_project(store: Store, project_id: str) -> int:
    pid = validate_project_id(project_id)
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        cur = db.execute("DELETE FROM portfolio_projects WHERE project_id=?", (pid,))
        return cur.rowcount


def list_portfolio_projects(store: Store) -> list[dict[str, Any]]:
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        rows = db.execute("SELECT * FROM portfolio_projects ORDER BY priority DESC, project_id ASC").fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["metadata"] = json.loads(item.pop("metadata_json"))
        out.append(item)
    return out


def get_portfolio_project(store: Store, project_id: str) -> dict[str, Any]:
    pid = validate_project_id(project_id)
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        row = db.execute("SELECT * FROM portfolio_projects WHERE project_id=?", (pid,)).fetchone()
    if row is None:
        raise ResearchError(f"Unknown portfolio project: {pid}")
    item = dict(row)
    item["metadata"] = json.loads(item.pop("metadata_json"))
    return item


def update_project_sync_status(
    store: Store,
    project_id: str,
    *,
    status: str,
    digest: str | None = None,
) -> None:
    pid = validate_project_id(project_id)
    ts = now()
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        db.execute(
            "UPDATE portfolio_projects SET last_sync_at=?, last_sync_status=?, last_sync_digest=?, updated=? WHERE project_id=?",
            (ts, str(status)[:60], digest, ts, pid),
        )


def add_portfolio_milestone(
    store: Store,
    project_id: str,
    title: str,
    *,
    due: str | None = None,
    status: str = "planned",
    linked_task: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    pid = validate_project_id(project_id)
    if status not in VALID_MILESTONE_STATUSES:
        raise ResearchError(f"Unsupported milestone status: {status}")
    clean_title = str(title or "").strip()
    if not clean_title:
        raise ResearchError("Milestone title must be nonempty")
    due_iso = timestamp(due) if due else None
    mid = f"MS-{uuid.uuid4().hex[:8].upper()}"
    ts = now()
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        if not db.execute("SELECT 1 FROM portfolio_projects WHERE project_id=?", (pid,)).fetchone():
            raise ResearchError(f"Unknown portfolio project: {pid}")
        db.execute(
            """INSERT INTO portfolio_milestones(
                id, project_id, title, due, status, linked_task, notes, created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?)""",
            (mid, pid, clean_title[:200], due_iso, status, linked_task, redact_sensitive(notes)[:500], ts, ts),
        )
        row = dict(db.execute("SELECT * FROM portfolio_milestones WHERE id=?", (mid,)).fetchone())
    return row


def update_portfolio_milestone(store: Store, milestone_id: str, *, status: str, notes: str | None = None) -> dict[str, Any]:
    if status not in VALID_MILESTONE_STATUSES:
        raise ResearchError(f"Unsupported milestone status: {status}")
    ts = now()
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        row = db.execute("SELECT * FROM portfolio_milestones WHERE id=?", (milestone_id,)).fetchone()
        if row is None:
            raise ResearchError(f"Unknown milestone: {milestone_id}")
        new_notes = redact_sensitive(notes)[:500] if notes is not None else row["notes"]
        db.execute(
            "UPDATE portfolio_milestones SET status=?, notes=?, updated=? WHERE id=?",
            (status, new_notes, ts, milestone_id),
        )
        updated = dict(db.execute("SELECT * FROM portfolio_milestones WHERE id=?", (milestone_id,)).fetchone())
    return updated


def list_portfolio_milestones(store: Store, *, project_id: str | None = None) -> list[dict[str, Any]]:
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        if project_id:
            rows = db.execute(
                "SELECT * FROM portfolio_milestones WHERE project_id=? ORDER BY COALESCE(due, '9999'), id",
                (validate_project_id(project_id),),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM portfolio_milestones ORDER BY COALESCE(due, '9999'), project_id, id"
            ).fetchall()
    return [dict(r) for r in rows]


def save_dashboard_config(store: Store, config_data: Mapping[str, Any], *, name: str = "default") -> dict[str, Any]:
    ts = now()
    clean_name = str(name or "default").strip()[:64] or "default"
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        db.execute(
            """INSERT INTO dashboard_configs(name, config_json, updated) VALUES(?,?,?)
               ON CONFLICT(name) DO UPDATE SET config_json=excluded.config_json, updated=excluded.updated""",
            (clean_name, json.dumps(dict(config_data), sort_keys=True), ts),
        )
    return {"name": clean_name, "config": dict(config_data), "updated": ts}


def load_dashboard_config(store: Store, *, name: str = "default") -> dict[str, Any] | None:
    clean_name = str(name or "default").strip()[:64] or "default"
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        row = db.execute("SELECT config_json FROM dashboard_configs WHERE name=?", (clean_name,)).fetchone()
    if row is None:
        return None
    return json.loads(row["config_json"])


def list_dashboard_item_links(store: Store, repository: str) -> list[dict[str, Any]]:
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        rows = db.execute(
            "SELECT * FROM dashboard_item_links WHERE repository=? ORDER BY project_id, local_task_id",
            (repository,),
        ).fetchall()
    return [dict(r) for r in rows]


def upsert_dashboard_item_link(
    store: Store,
    *,
    repository: str,
    project_id: str,
    local_task_id: str,
    alias: str,
    issue_number: int | None,
    issue_node_id: str | None,
    project_item_id: str | None = None,
    origin: str = "local",
    last_synced_hash: str = "",
    remote_updated_at: str | None = None,
    local_updated_at: str | None = None,
) -> dict[str, Any]:
    lid = uuid.uuid4().hex[:14]
    ts = now()
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        existing = db.execute(
            "SELECT * FROM dashboard_item_links WHERE repository=? AND project_id=? AND local_task_id=?",
            (repository, project_id, local_task_id),
        ).fetchone()
        if existing is not None:
            # Preserve existing issue identity once bound; reject silent identity replacement.
            if existing["issue_number"] is not None and issue_number is not None and existing["issue_number"] != issue_number:
                raise ResearchError(
                    f"Issue identity mismatch for {project_id}/{local_task_id}: bound to #{existing['issue_number']}, got #{issue_number}"
                )
            if existing["issue_node_id"] is not None and issue_node_id is not None and existing["issue_node_id"] != issue_node_id:
                raise ResearchError(
                    f"Issue node_id mismatch for {project_id}/{local_task_id}: existing association cannot be overwritten"
                )
            db.execute(
                """UPDATE dashboard_item_links SET
                    issue_number=COALESCE(?, issue_number),
                    issue_node_id=COALESCE(?, issue_node_id),
                    project_item_id=COALESCE(?, project_item_id),
                    last_synced_hash=COALESCE(NULLIF(?, ''), last_synced_hash),
                    remote_updated_at=COALESCE(?, remote_updated_at),
                    local_updated_at=COALESCE(?, local_updated_at),
                    updated=?
                   WHERE id=?""",
                (issue_number, issue_node_id, project_item_id, last_synced_hash, remote_updated_at, local_updated_at, ts, existing["id"]),
            )
            row = dict(db.execute("SELECT * FROM dashboard_item_links WHERE id=?", (existing["id"],)).fetchone())
        else:
            try:
                db.execute(
                    """INSERT INTO dashboard_item_links(
                        id, repository, project_id, local_task_id, alias,
                        issue_number, issue_node_id, project_item_id, origin,
                        last_synced_hash, remote_updated_at, local_updated_at, updated
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        lid, repository, project_id, local_task_id, alias,
                        issue_number, issue_node_id, project_item_id, origin,
                        last_synced_hash, remote_updated_at, local_updated_at, ts,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ResearchError(
                    f"Conflicting dashboard issue association for {project_id}/{local_task_id} (#{issue_number})"
                ) from exc
            row = dict(db.execute("SELECT * FROM dashboard_item_links WHERE id=?", (lid,)).fetchone())
    return row


def record_dashboard_sync_log(
    store: Store,
    *,
    config_name: str,
    action: str,
    digest: str | None = None,
    summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    sid = uuid.uuid4().hex[:14]
    ts = now()
    with store.transaction() as db:
        ensure_portfolio_schema(db)
        db.execute(
            "INSERT INTO dashboard_sync_log(id, config_name, action, digest, summary_json, created) VALUES(?,?,?,?,?,?)",
            (sid, config_name, action, digest, json.dumps(dict(summary or {}), sort_keys=True), ts),
        )
    return {"id": sid, "config_name": config_name, "action": action, "digest": digest, "created": ts}
