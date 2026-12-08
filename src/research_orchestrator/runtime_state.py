"""Additive SQLite state, leases, capacity cooldowns, and crash recovery.

Keeps PRAGMA user_version = 1 and leaves v0.1/v0.2 tables untouched when unused.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
import socket
import sqlite3
import stat
from typing import Any, Callable
import uuid

from .policy import (
    CAPABILITY_ADVANCED_MATH,
    DEFAULT_CAPABILITIES,
    DEFAULT_QUOTA_GROUPS,
    ExecutionPolicy,
    VALID_DECISION_POLICIES,
    VALID_DELEGATED_ACCEPTANCE_MODES,
    VALID_FALLBACK_POLICIES,
    redact_sensitive,
)
from .store import ResearchError, Store, identity, now, task_id, timestamp
from .usage_state import ensure_usage_schema, record_attempt_usage, record_quota_event


RUNTIME_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_configs(
    name TEXT PRIMARY KEY,
    adapter TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    quota_group TEXT NOT NULL,
    capabilities_json TEXT NOT NULL DEFAULT '[]',
    task_preferences_json TEXT NOT NULL DEFAULT '[]',
    billing_mode TEXT NOT NULL DEFAULT 'subscription_only',
    max_additional_spend REAL NOT NULL DEFAULT 0.0,
    model TEXT,
    config_json TEXT NOT NULL DEFAULT '{}',
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS provider_capacity(
    quota_group TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    unavailable_until TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_error_class TEXT NOT NULL DEFAULT '',
    last_checked TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_dependencies(
    task TEXT NOT NULL REFERENCES tasks(id),
    depends_on TEXT NOT NULL REFERENCES tasks(id),
    PRIMARY KEY(task, depends_on),
    CHECK(task != depends_on)
);
CREATE TABLE IF NOT EXISTS task_settings(
    task TEXT PRIMARY KEY REFERENCES tasks(id),
    priority INTEGER NOT NULL DEFAULT 50,
    task_type TEXT NOT NULL DEFAULT 'general',
    preferred_agents_json TEXT NOT NULL DEFAULT '[]',
    max_attempts INTEGER NOT NULL DEFAULT 3,
    review_required INTEGER NOT NULL DEFAULT 1,
    review_cycles INTEGER NOT NULL DEFAULT 0,
    max_review_cycles INTEGER NOT NULL DEFAULT 2,
    needs_human_decision INTEGER NOT NULL DEFAULT 0,
    human_decision_reason TEXT NOT NULL DEFAULT '',
    required_capabilities_json TEXT NOT NULL DEFAULT '[]',
    review_required_capabilities_json TEXT NOT NULL DEFAULT '[]',
    supervision_required_capabilities_json TEXT NOT NULL DEFAULT '[]',
    fallback_policy TEXT NOT NULL DEFAULT 'allow_any_capable',
    delegated_acceptance_mode TEXT NOT NULL DEFAULT 'ai_reviewed_delegated',
    delegated_accepted INTEGER NOT NULL DEFAULT 0,
    delegated_accepted_by TEXT NOT NULL DEFAULT '',
    delegated_accepted_at TEXT,
    delegated_accepted_handoff_id INTEGER,
    delegated_acceptance_note TEXT NOT NULL DEFAULT '',
    autonomous_decision_policy TEXT NOT NULL DEFAULT 'supervisor_routine',
    supervision_decisions_count INTEGER NOT NULL DEFAULT 0,
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions(
    id TEXT PRIMARY KEY,
    task TEXT NOT NULL REFERENCES tasks(id),
    run_id TEXT REFERENCES execution_runs(id),
    prompt_revision INTEGER NOT NULL,
    decision_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('supervisor_ai', 'scheduler_policy', 'human')),
    outcome TEXT NOT NULL,
    rationale TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    escalated_to_human INTEGER NOT NULL DEFAULT 0,
    resolved INTEGER NOT NULL DEFAULT 1,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS execution_runs(
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    deadline_at TEXT,
    policy_json TEXT NOT NULL,
    pid INTEGER,
    host TEXT,
    summary_json TEXT NOT NULL DEFAULT '{}',
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS execution_attempts(
    id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES execution_runs(id),
    task TEXT NOT NULL REFERENCES tasks(id),
    prompt_revision INTEGER NOT NULL,
    role TEXT NOT NULL,
    agent TEXT NOT NULL,
    quota_group TEXT NOT NULL,
    session_id TEXT,
    status TEXT NOT NULL,
    outcome TEXT,
    exit_code INTEGER,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    duration_seconds REAL DEFAULT 0.0,
    start_commit TEXT,
    end_commit TEXT,
    branch TEXT,
    worktree_path TEXT,
    billing_mode TEXT NOT NULL DEFAULT 'subscription',
    estimated_additional_spend REAL NOT NULL DEFAULT 0.0,
    error_summary TEXT NOT NULL DEFAULT '',
    log_path TEXT,
    review_handoff_id INTEGER
);
CREATE TABLE IF NOT EXISTS task_leases(
    task TEXT PRIMARY KEY REFERENCES tasks(id),
    run_id TEXT,
    attempt_id TEXT NOT NULL,
    worker_id TEXT NOT NULL,
    pid INTEGER,
    acquired_at TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    worktree_path TEXT,
    branch TEXT
);
CREATE TABLE IF NOT EXISTS checkpoints(
    id TEXT PRIMARY KEY,
    task TEXT NOT NULL REFERENCES tasks(id),
    attempt_id TEXT REFERENCES execution_attempts(id),
    prompt_revision INTEGER NOT NULL,
    agent TEXT NOT NULL,
    session_id TEXT,
    source TEXT NOT NULL,
    valid INTEGER NOT NULL DEFAULT 1,
    machine_evidence_json TEXT NOT NULL DEFAULT '{}',
    ai_report_json TEXT NOT NULL DEFAULT '{}',
    continuation_prompt TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_controls(
    id INTEGER PRIMARY KEY CHECK(id = 1),
    state TEXT NOT NULL CHECK(state IN ('running', 'paused', 'stop_requested')),
    requested_at TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS agent_reservations(
    id TEXT PRIMARY KEY,
    target_kind TEXT NOT NULL CHECK(target_kind IN ('agent', 'quota_group')),
    target_name TEXT NOT NULL,
    reserved_by TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    reserved_until TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created TEXT NOT NULL,
    released_at TEXT
);
"""


def utc_now_dt() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    ts = timestamp(value)
    return datetime.fromisoformat(ts) if ts else None


_TASK_SETTINGS_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("required_capabilities_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("review_required_capabilities_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("supervision_required_capabilities_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("fallback_policy", "TEXT NOT NULL DEFAULT 'allow_any_capable'"),
    ("delegated_acceptance_mode", "TEXT NOT NULL DEFAULT 'ai_reviewed_delegated'"),
    ("delegated_accepted", "INTEGER NOT NULL DEFAULT 0"),
    ("delegated_accepted_by", "TEXT NOT NULL DEFAULT ''"),
    ("delegated_accepted_at", "TEXT"),
    ("delegated_accepted_handoff_id", "INTEGER"),
    ("delegated_acceptance_note", "TEXT NOT NULL DEFAULT ''"),
    ("autonomous_decision_policy", "TEXT NOT NULL DEFAULT 'supervisor_routine'"),
    ("supervision_decisions_count", "INTEGER NOT NULL DEFAULT 0"),
)


_PROVIDER_CAPACITY_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("last_recovered_at", "TEXT"),
    ("recovery_count", "INTEGER NOT NULL DEFAULT 0"),
)

_EXECUTION_ATTEMPTS_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("prompt_chars", "INTEGER NOT NULL DEFAULT 0"),
    ("output_chars", "INTEGER NOT NULL DEFAULT 0"),
    ("input_tokens", "INTEGER"),
    ("output_tokens", "INTEGER"),
    ("session_reused", "INTEGER NOT NULL DEFAULT 0"),
)


def _ensure_table_columns(db: sqlite3.Connection, table: str, migrations: tuple[tuple[str, str], ...]) -> None:
    existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    for col, col_def in migrations:
        if col not in existing:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")


def ensure_runtime_schema(db: sqlite3.Connection) -> None:
    """Create additive autonomous execution tables inside an open transaction."""
    for stmt in RUNTIME_SCHEMA.split(";"):
        if stmt.strip():
            db.execute(stmt)
    _ensure_table_columns(db, "task_settings", _TASK_SETTINGS_MIGRATIONS)
    _ensure_table_columns(db, "provider_capacity", _PROVIDER_CAPACITY_MIGRATIONS)
    _ensure_table_columns(db, "execution_attempts", _EXECUTION_ATTEMPTS_MIGRATIONS)
    ensure_usage_schema(db)
    if not db.execute("SELECT 1 FROM run_controls WHERE id=1").fetchone():
        db.execute(
            "INSERT INTO run_controls(id, state, requested_at, reason) VALUES(1, 'running', ?, '')",
            (now(),),
        )


def runtime_tables_present(db: sqlite3.Connection) -> bool:
    row = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='execution_runs'"
    ).fetchone()
    return row is not None


@contextmanager
def scheduler_lock(store: Store):
    """Exclusive OS lock preventing concurrent schedulers in the same workspace."""
    store._safe()
    if not store.path.is_file():
        raise ResearchError("Workspace not initialized; run research init")
    lock_path = store.directory / "scheduler.lock"
    if lock_path.is_symlink() or (lock_path.exists() and not lock_path.is_file()):
        raise ResearchError("Unsafe scheduler lock file")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ResearchError("Unsafe scheduler lock file")
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ResearchError("Another autonomous scheduler is already running in this workspace") from exc
        yield
    finally:
        os.close(fd)


def is_pid_alive(pid: int | None) -> bool:
    """Check whether a local OS process is currently alive."""
    if pid is None or pid <= 0:
        return False
    if os.name == "nt":
        # Conservative fallback on Windows using standard library OpenProcess if available.
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def seed_default_agents(store: Store) -> list[dict[str, Any]]:
    """Ensure default agent entries exist without overwriting user-configured rows."""
    ts = now()
    defaults = [
        ("claude", "claude", 1, DEFAULT_QUOTA_GROUPS["claude"], list(DEFAULT_CAPABILITIES["claude"]), ["literature_review", "mathematical_analysis", "verification", "software_implementation"]),
        ("codex", "codex", 1, DEFAULT_QUOTA_GROUPS["codex"], list(DEFAULT_CAPABILITIES["codex"]), ["software_implementation", "numerical_experiments", "verification"]),
        ("antigravity", "antigravity", 0, DEFAULT_QUOTA_GROUPS["antigravity"], list(DEFAULT_CAPABILITIES["antigravity"]), []),
        ("gemini", "gemini", 0, DEFAULT_QUOTA_GROUPS["gemini"], list(DEFAULT_CAPABILITIES["gemini"]), []),
    ]
    with store.transaction() as db:
        ensure_runtime_schema(db)
        for name, adapter, enabled, qg, caps, prefs in defaults:
            db.execute(
                """INSERT OR IGNORE INTO agent_configs(
                    name, adapter, enabled, quota_group, capabilities_json, task_preferences_json,
                    billing_mode, max_additional_spend, model, config_json, updated
                ) VALUES(?,?,?,?,?,?, 'subscription_only', 0.0, NULL, '{}', ?)""",
                (name, adapter, enabled, qg, json.dumps(caps), json.dumps(prefs), ts),
            )
            db.execute(
                """INSERT OR IGNORE INTO provider_capacity(
                    quota_group, status, reason, unavailable_until, consecutive_failures,
                    last_error_class, last_checked, updated
                ) VALUES(?, 'available', '', NULL, 0, '', ?, ?)""",
                (qg, ts, ts),
            )
    return list_agent_configs(store)


def list_agent_configs(store: Store) -> list[dict[str, Any]]:
    with store.transaction() as db:
        ensure_runtime_schema(db)
        rows = db.execute("SELECT * FROM agent_configs ORDER BY name").fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["enabled"] = bool(item["enabled"])
        item["capabilities"] = json.loads(item.pop("capabilities_json"))
        item["task_preferences"] = json.loads(item.pop("task_preferences_json"))
        item["config"] = json.loads(item.pop("config_json"))
        result.append(item)
    return result


def configure_agent(
    store: Store,
    name: str,
    *,
    adapter: str | None = None,
    enabled: bool | None = None,
    quota_group: str | None = None,
    capabilities: list[str] | None = None,
    task_preferences: list[str] | None = None,
    model: str | None = None,
    billing_mode: str | None = None,
    max_additional_spend: float | None = None,
) -> dict[str, Any]:
    seed_default_agents(store)
    key = identity(name)
    ts = now()
    with store.transaction() as db:
        row = db.execute("SELECT * FROM agent_configs WHERE name=?", (key,)).fetchone()
        if row is None:
            adp = adapter or key
            qg = quota_group or DEFAULT_QUOTA_GROUPS.get(adp, f"{adp}-custom")
            caps = capabilities if capabilities is not None else list(DEFAULT_CAPABILITIES.get(adp, ("software_implementation",)))
            prefs = task_preferences or []
            bm = billing_mode or "subscription_only"
            spend = float(max_additional_spend if max_additional_spend is not None else 0.0)
            if bm == "subscription_only" and spend != 0.0:
                raise ResearchError("subscription_only agent config requires max_additional_spend = 0.0")
            db.execute(
                """INSERT INTO agent_configs(
                    name, adapter, enabled, quota_group, capabilities_json, task_preferences_json,
                    billing_mode, max_additional_spend, model, config_json, updated
                ) VALUES(?,?,?,?,?,?,?,?,?, '{}', ?)""",
                (key, adp, 1 if (enabled is None or enabled) else 0, qg, json.dumps(caps), json.dumps(prefs), bm, spend, model, ts),
            )
            db.execute(
                """INSERT OR IGNORE INTO provider_capacity(
                    quota_group, status, reason, unavailable_until, consecutive_failures,
                    last_error_class, last_checked, updated
                ) VALUES(?, 'available', '', NULL, 0, '', ?, ?)""",
                (qg, ts, ts),
            )
        else:
            item = dict(row)
            new_adapter = adapter if adapter is not None else item["adapter"]
            new_enabled = item["enabled"] if enabled is None else (1 if enabled else 0)
            new_qg = quota_group if quota_group is not None else item["quota_group"]
            new_caps = json.dumps(capabilities) if capabilities is not None else item["capabilities_json"]
            new_prefs = json.dumps(task_preferences) if task_preferences is not None else item["task_preferences_json"]
            new_model = model if model is not None else item["model"]
            new_bm = billing_mode if billing_mode is not None else item["billing_mode"]
            new_spend = float(max_additional_spend if max_additional_spend is not None else item["max_additional_spend"])
            if new_bm == "subscription_only" and new_spend != 0.0:
                raise ResearchError("subscription_only agent config requires max_additional_spend = 0.0")
            db.execute(
                """UPDATE agent_configs SET adapter=?, enabled=?, quota_group=?, capabilities_json=?,
                    task_preferences_json=?, billing_mode=?, max_additional_spend=?, model=?, updated=? WHERE name=?""",
                (new_adapter, new_enabled, new_qg, new_caps, new_prefs, new_bm, new_spend, new_model, ts, key),
            )
            db.execute(
                """INSERT OR IGNORE INTO provider_capacity(
                    quota_group, status, reason, unavailable_until, consecutive_failures,
                    last_error_class, last_checked, updated
                ) VALUES(?, 'available', '', NULL, 0, '', ?, ?)""",
                (new_qg, ts, ts),
            )
    return next(a for a in list_agent_configs(store) if a["name"] == key)


def add_dependency(store: Store, tid: str, depends_on: str) -> None:
    tid, depends_on = task_id(tid), task_id(depends_on)
    if tid == depends_on:
        raise ResearchError("A task cannot depend on itself")
    with store.transaction() as db:
        ensure_runtime_schema(db)
        Store.get(db, tid)
        Store.get(db, depends_on)
        # Check for cycles: ensure `tid` is not reachable backwards from `depends_on`.
        visited = set()
        stack = [depends_on]
        while stack:
            cur = stack.pop()
            if cur == tid:
                raise ResearchError(f"Dependency cycle detected: {tid} -> ... -> {depends_on}")
            if cur in visited:
                continue
            visited.add(cur)
            rows = db.execute("SELECT depends_on FROM task_dependencies WHERE task=?", (cur,)).fetchall()
            stack.extend(r[0] for r in rows)
        db.execute("INSERT OR IGNORE INTO task_dependencies(task, depends_on) VALUES(?,?)", (tid, depends_on))


def remove_dependency(store: Store, tid: str, depends_on: str) -> None:
    tid, depends_on = task_id(tid), task_id(depends_on)
    with store.transaction() as db:
        ensure_runtime_schema(db)
        db.execute("DELETE FROM task_dependencies WHERE task=? AND depends_on=?", (tid, depends_on))


def _normalize_task_settings(row_dict: dict[str, Any]) -> dict[str, Any]:
    item = dict(row_dict)
    item["preferred_agents"] = json.loads(item.pop("preferred_agents_json", "[]") or "[]")
    item["required_capabilities"] = json.loads(item.pop("required_capabilities_json", "[]") or "[]")
    item["review_required_capabilities"] = json.loads(item.pop("review_required_capabilities_json", "[]") or "[]")
    item["supervision_required_capabilities"] = json.loads(item.pop("supervision_required_capabilities_json", "[]") or "[]")
    item["review_required"] = bool(item.get("review_required", 1))
    item["needs_human_decision"] = bool(item.get("needs_human_decision", 0))
    item["delegated_accepted"] = bool(item.get("delegated_accepted", 0))
    return item


def _clean_cap_list(values: list[str] | None) -> list[str]:
    if not values:
        return []
    seen: list[str] = []
    for raw in values:
        val = str(raw).strip().casefold()
        if val and val not in seen:
            seen.append(val)
    return seen


def configure_task(
    store: Store,
    tid: str,
    *,
    priority: int | None = None,
    task_type: str | None = None,
    preferred_agents: list[str] | None = None,
    required_capabilities: list[str] | None = None,
    review_required_capabilities: list[str] | None = None,
    supervision_required_capabilities: list[str] | None = None,
    fallback_policy: str | None = None,
    delegated_acceptance_mode: str | None = None,
    autonomous_decision_policy: str | None = None,
    max_attempts: int | None = None,
    review_required: bool | None = None,
    max_review_cycles: int | None = None,
    needs_human_decision: bool | None = None,
    human_decision_reason: str | None = None,
) -> dict[str, Any]:
    tid = task_id(tid)
    ts = now()
    with store.transaction() as db:
        ensure_runtime_schema(db)
        Store.get(db, tid)
        row = db.execute("SELECT * FROM task_settings WHERE task=?", (tid,)).fetchone()
        cur = dict(row) if row else {
            "priority": 50,
            "task_type": "general",
            "preferred_agents_json": "[]",
            "required_capabilities_json": "[]",
            "review_required_capabilities_json": "[]",
            "supervision_required_capabilities_json": "[]",
            "fallback_policy": "allow_any_capable",
            "delegated_acceptance_mode": "ai_reviewed_delegated",
            "delegated_accepted": 0,
            "delegated_accepted_by": "",
            "delegated_accepted_at": None,
            "delegated_accepted_handoff_id": None,
            "delegated_acceptance_note": "",
            "autonomous_decision_policy": "supervisor_routine",
            "supervision_decisions_count": 0,
            "max_attempts": 3,
            "review_required": 1,
            "review_cycles": 0,
            "max_review_cycles": 2,
            "needs_human_decision": 0,
            "human_decision_reason": "",
        }
        p = int(cur["priority"] if priority is None else priority)
        tt = str(cur["task_type"] if task_type is None else task_type).strip() or "general"
        pa = json.dumps([identity(a) for a in preferred_agents]) if preferred_agents is not None else cur["preferred_agents_json"]
        req_caps = _clean_cap_list(required_capabilities) if required_capabilities is not None else json.loads(cur["required_capabilities_json"])
        if tt.casefold() == CAPABILITY_ADVANCED_MATH and CAPABILITY_ADVANCED_MATH not in req_caps:
            req_caps.append(CAPABILITY_ADVANCED_MATH)
        rev_caps = _clean_cap_list(review_required_capabilities) if review_required_capabilities is not None else json.loads(cur["review_required_capabilities_json"])
        sup_caps = _clean_cap_list(supervision_required_capabilities) if supervision_required_capabilities is not None else json.loads(cur["supervision_required_capabilities_json"])

        if fallback_policy is not None:
            fp = fallback_policy.strip()
        elif row is None and (tt.casefold() == CAPABILITY_ADVANCED_MATH or CAPABILITY_ADVANCED_MATH in req_caps):
            fp = "wait_for_capable"
        else:
            fp = cur["fallback_policy"]
        if fp not in VALID_FALLBACK_POLICIES:
            raise ResearchError(f"Unsupported fallback_policy: {fp}")

        dam = cur["delegated_acceptance_mode"] if delegated_acceptance_mode is None else delegated_acceptance_mode.strip()
        if dam not in VALID_DELEGATED_ACCEPTANCE_MODES:
            raise ResearchError(f"Unsupported delegated_acceptance_mode: {dam}")

        adp = cur["autonomous_decision_policy"] if autonomous_decision_policy is None else autonomous_decision_policy.strip()
        if adp not in VALID_DECISION_POLICIES:
            raise ResearchError(f"Unsupported autonomous_decision_policy: {adp}")

        ma = int(cur["max_attempts"] if max_attempts is None else max_attempts)
        if ma < 1:
            raise ResearchError("max_attempts must be at least 1")
        rr = cur["review_required"] if review_required is None else (1 if review_required else 0)
        mrc = int(cur["max_review_cycles"] if max_review_cycles is None else max_review_cycles)
        if mrc < 0:
            raise ResearchError("max_review_cycles must be non-negative")
        nhd = cur["needs_human_decision"] if needs_human_decision is None else (1 if needs_human_decision else 0)
        hdr = str(cur["human_decision_reason"] if human_decision_reason is None else redact_sensitive(human_decision_reason))
        db.execute(
            """INSERT INTO task_settings(
                task, priority, task_type, preferred_agents_json, max_attempts, review_required,
                review_cycles, max_review_cycles, needs_human_decision, human_decision_reason,
                required_capabilities_json, review_required_capabilities_json, supervision_required_capabilities_json,
                fallback_policy, delegated_acceptance_mode, delegated_accepted, delegated_accepted_by,
                delegated_accepted_at, delegated_accepted_handoff_id, delegated_acceptance_note,
                autonomous_decision_policy, supervision_decisions_count, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(task) DO UPDATE SET
                priority=excluded.priority, task_type=excluded.task_type,
                preferred_agents_json=excluded.preferred_agents_json, max_attempts=excluded.max_attempts,
                review_required=excluded.review_required, max_review_cycles=excluded.max_review_cycles,
                needs_human_decision=excluded.needs_human_decision,
                human_decision_reason=excluded.human_decision_reason,
                required_capabilities_json=excluded.required_capabilities_json,
                review_required_capabilities_json=excluded.review_required_capabilities_json,
                supervision_required_capabilities_json=excluded.supervision_required_capabilities_json,
                fallback_policy=excluded.fallback_policy,
                delegated_acceptance_mode=excluded.delegated_acceptance_mode,
                autonomous_decision_policy=excluded.autonomous_decision_policy,
                updated=excluded.updated""",
            (
                tid, p, tt, pa, ma, rr, cur["review_cycles"], mrc, nhd, hdr,
                json.dumps(req_caps), json.dumps(rev_caps), json.dumps(sup_caps),
                fp, dam, cur["delegated_accepted"], cur["delegated_accepted_by"],
                cur["delegated_accepted_at"], cur["delegated_accepted_handoff_id"],
                cur["delegated_acceptance_note"], adp, cur["supervision_decisions_count"], ts,
            ),
        )
        saved = dict(db.execute("SELECT * FROM task_settings WHERE task=?", (tid,)).fetchone())
    return _normalize_task_settings(saved)


def record_delegated_acceptance(
    store: Store,
    tid: str,
    *,
    actor: str,
    handoff_id: int,
    note: str,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """Record autonomous delegated acceptance without marking the task human-approved."""
    tid = task_id(tid)
    ts = iso_utc(now_dt or utc_now_dt())
    with store.transaction() as db:
        ensure_runtime_schema(db)
        t = Store.get(db, tid)
        if t["status"] != "review" or t["handoff_id"] != handoff_id:
            raise ResearchError("Delegated acceptance must target the active review handoff")
        db.execute(
            """INSERT INTO task_settings(
                task, delegated_accepted, delegated_accepted_by, delegated_accepted_at,
                delegated_accepted_handoff_id, delegated_acceptance_note, updated
            ) VALUES(?, 1, ?, ?, ?, ?, ?)
            ON CONFLICT(task) DO UPDATE SET
                delegated_accepted=1,
                delegated_accepted_by=excluded.delegated_accepted_by,
                delegated_accepted_at=excluded.delegated_accepted_at,
                delegated_accepted_handoff_id=excluded.delegated_accepted_handoff_id,
                delegated_acceptance_note=excluded.delegated_acceptance_note,
                updated=excluded.updated""",
            (tid, actor, ts, handoff_id, redact_sensitive(note)[:500], ts),
        )
        Store.event(db, tid, "delegated_accepted", {"actor": actor, "handoff_id": handoff_id})
        row = dict(db.execute("SELECT * FROM task_settings WHERE task=?", (tid,)).fetchone())
    return _normalize_task_settings(row)


def clear_delegated_acceptance(store: Store, tid: str) -> None:
    tid = task_id(tid)
    ts = now()
    with store.transaction() as db:
        ensure_runtime_schema(db)
        db.execute(
            """UPDATE task_settings SET
                delegated_accepted=0, delegated_accepted_by='', delegated_accepted_at=NULL,
                delegated_accepted_handoff_id=NULL, delegated_acceptance_note='', updated=?
               WHERE task=?""",
            (ts, tid),
        )


def increment_supervision_count(store: Store, tid: str) -> int:
    tid = task_id(tid)
    ts = now()
    with store.transaction() as db:
        ensure_runtime_schema(db)
        row = db.execute("SELECT supervision_decisions_count FROM task_settings WHERE task=?", (tid,)).fetchone()
        new_val = (int(row["supervision_decisions_count"]) if row else 0) + 1
        db.execute(
            """INSERT INTO task_settings(task, supervision_decisions_count, updated) VALUES(?,?,?)
               ON CONFLICT(task) DO UPDATE SET supervision_decisions_count=?, updated=?""",
            (tid, new_val, ts, new_val, ts),
        )
    return new_val


def record_decision(
    store: Store,
    *,
    tid: str,
    run_id: str | None = None,
    prompt_revision: int,
    decision_type: str,
    actor: str,
    actor_kind: str,
    outcome: str,
    rationale: str,
    evidence: dict[str, Any] | None = None,
    escalated_to_human: bool = False,
    resolved: bool = True,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    tid = task_id(tid)
    if actor_kind not in ("supervisor_ai", "scheduler_policy", "human"):
        raise ResearchError(f"Invalid actor_kind: {actor_kind}")
    did = uuid.uuid4().hex[:12]
    ts = iso_utc(now_dt or utc_now_dt())
    with store.transaction() as db:
        ensure_runtime_schema(db)
        Store.get(db, tid)
        db.execute(
            """INSERT INTO decisions(
                id, task, run_id, prompt_revision, decision_type, actor, actor_kind,
                outcome, rationale, evidence_json, escalated_to_human, resolved, created
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                did, tid, run_id, int(prompt_revision), decision_type, actor, actor_kind,
                outcome, redact_sensitive(rationale)[:500],
                json.dumps(evidence or {}, ensure_ascii=False),
                1 if escalated_to_human else 0, 1 if resolved else 0, ts,
            ),
        )
        Store.event(db, tid, "decision_recorded", {"id": did, "decision_type": decision_type, "outcome": outcome, "actor": actor})
        row = dict(db.execute("SELECT * FROM decisions WHERE id=?", (did,)).fetchone())
    row["evidence"] = json.loads(row.pop("evidence_json"))
    row["escalated_to_human"] = bool(row["escalated_to_human"])
    row["resolved"] = bool(row["resolved"])
    return row


def list_decisions(store: Store, *, tid: str | None = None) -> list[dict[str, Any]]:
    with store.transaction() as db:
        ensure_runtime_schema(db)
        if tid is not None:
            rows = db.execute("SELECT * FROM decisions WHERE task=? ORDER BY rowid", (task_id(tid),)).fetchall()
        else:
            rows = db.execute("SELECT * FROM decisions ORDER BY rowid").fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["evidence"] = json.loads(item.pop("evidence_json"))
        item["escalated_to_human"] = bool(item["escalated_to_human"])
        item["resolved"] = bool(item["resolved"])
        out.append(item)
    return out


def increment_review_cycle(store: Store, tid: str) -> int:
    tid = task_id(tid)
    ts = now()
    with store.transaction() as db:
        ensure_runtime_schema(db)
        row = db.execute("SELECT review_cycles FROM task_settings WHERE task=?", (tid,)).fetchone()
        new_val = (int(row["review_cycles"]) if row else 0) + 1
        db.execute(
            """INSERT INTO task_settings(task, review_cycles, updated) VALUES(?,?,?)
               ON CONFLICT(task) DO UPDATE SET review_cycles=?, updated=?""",
            (tid, new_val, ts, new_val, ts),
        )
    return new_val


def get_task_dependencies(store: Store) -> dict[str, list[str]]:
    with store.transaction() as db:
        ensure_runtime_schema(db)
        rows = db.execute("SELECT task, depends_on FROM task_dependencies ORDER BY task, depends_on").fetchall()
    deps: dict[str, list[str]] = {}
    for r in rows:
        deps.setdefault(r["task"], []).append(r["depends_on"])
    return deps


def get_task_settings_map(store: Store) -> dict[str, dict[str, Any]]:
    with store.transaction() as db:
        ensure_runtime_schema(db)
        rows = db.execute("SELECT * FROM task_settings").fetchall()
    return {r["task"]: _normalize_task_settings(dict(r)) for r in rows}


def mark_quota_unavailable(
    store: Store,
    quota_group: str,
    reason: str,
    *,
    unavailable_until: str | None,
    error_class: str,
    backoff_base: int = 300,
    backoff_max: int = 3600,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    ref = now_dt or utc_now_dt()
    ts = iso_utc(ref)
    with store.transaction() as db:
        ensure_runtime_schema(db)
        row = db.execute("SELECT consecutive_failures FROM provider_capacity WHERE quota_group=?", (quota_group,)).fetchone()
        failures = (int(row["consecutive_failures"]) if row else 0) + 1
        if unavailable_until:
            until_iso = timestamp(unavailable_until)
        else:
            delay = min(backoff_max, backoff_base * (2 ** min(failures - 1, 6)))
            until_iso = iso_utc(ref + timedelta(seconds=delay))
        status = "auth_required" if error_class == "auth_required" else "cooldown"
        if error_class == "auth_required":
            until_iso = None
        db.execute(
            """INSERT INTO provider_capacity(
                quota_group, status, reason, unavailable_until, consecutive_failures,
                last_error_class, last_checked, updated
            ) VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(quota_group) DO UPDATE SET
                status=excluded.status, reason=excluded.reason,
                unavailable_until=excluded.unavailable_until,
                consecutive_failures=excluded.consecutive_failures,
                last_error_class=excluded.last_error_class,
                last_checked=excluded.last_checked, updated=excluded.updated""",
            (quota_group, status, redact_sensitive(reason)[:500], until_iso, failures, error_class, ts, ts),
        )
        saved = dict(db.execute("SELECT * FROM provider_capacity WHERE quota_group=?", (quota_group,)).fetchone())
    ev_type = "auth_required" if error_class == "auth_required" else "exhausted"
    record_quota_event(
        store,
        quota_group,
        ev_type,
        observed_reset_at=saved.get("unavailable_until"),
        reason=reason,
        created=ts,
    )
    return saved


def mark_quota_available(
    store: Store,
    quota_group: str,
    *,
    now_dt: datetime | None = None,
    not_updated_after: str | None = None,
) -> None:
    ts = iso_utc(now_dt or utc_now_dt())
    with store.transaction() as db:
        ensure_runtime_schema(db)
        existing = db.execute(
            "SELECT updated, status, COALESCE(recovery_count, 0) AS recovery_count FROM provider_capacity WHERE quota_group=?",
            (quota_group,),
        ).fetchone()
        if not_updated_after is not None:
            if existing is not None and existing["status"] != "available" and existing["updated"] > timestamp(not_updated_after):
                # Do not erase a newer cooldown recorded after this attempt began.
                return
        recovered = existing is not None and existing["status"] != "available"
        new_recovery_count = (int(existing["recovery_count"]) + 1) if recovered else (int(existing["recovery_count"]) if existing else 0)
        db.execute(
            """INSERT INTO provider_capacity(
                quota_group, status, reason, unavailable_until, consecutive_failures,
                last_error_class, last_checked, updated, last_recovered_at, recovery_count
            ) VALUES(?, 'available', '', NULL, 0, '', ?, ?, ?, ?)
            ON CONFLICT(quota_group) DO UPDATE SET
                status='available', reason='', unavailable_until=NULL,
                consecutive_failures=0, last_error_class='',
                last_checked=excluded.last_checked, updated=excluded.updated,
                last_recovered_at=COALESCE(excluded.last_recovered_at, provider_capacity.last_recovered_at),
                recovery_count=excluded.recovery_count""",
            (quota_group, ts, ts, ts if recovered else None, new_recovery_count),
        )
    if recovered:
        record_quota_event(store, quota_group, "recovered", reason="Quota group marked available", created=ts)


def get_provider_capacity(store: Store, *, now_dt: datetime | None = None) -> dict[str, dict[str, Any]]:
    ref = now_dt or utc_now_dt()
    with store.transaction() as db:
        ensure_runtime_schema(db)
        rows = db.execute("SELECT * FROM provider_capacity ORDER BY quota_group").fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            item = dict(r)
            item["recovery_count"] = int(item.get("recovery_count") or 0)
            item["recovered_just_now"] = False
            until = parse_iso(item["unavailable_until"])
            if item["status"] == "cooldown" and until is not None and until <= ref:
                # Reset expired cooldowns lazily on read and record recovery telemetry.
                ts = iso_utc(ref)
                new_count = item["recovery_count"] + 1
                db.execute(
                    "UPDATE provider_capacity SET status='available', reason='', unavailable_until=NULL, consecutive_failures=0, last_error_class='', last_recovered_at=?, recovery_count=?, last_checked=?, updated=? WHERE quota_group=?",
                    (ts, new_count, ts, ts, item["quota_group"]),
                )
                item["status"] = "available"
                item["reason"] = ""
                item["unavailable_until"] = None
                item["consecutive_failures"] = 0
                item["last_error_class"] = ""
                item["last_recovered_at"] = ts
                item["recovery_count"] = new_count
                item["last_checked"] = ts
                item["updated"] = ts
                item["recovered_just_now"] = True
            out[item["quota_group"]] = item
    for qg, info in out.items():
        if info.get("recovered_just_now"):
            record_quota_event(store, qg, "recovered", reason="Cooldown expired", created=info["last_recovered_at"])
    return out


def reserve_agent(
    store: Store,
    target_name: str,
    *,
    target_kind: str = "agent",
    reserved_by: str = "researcher",
    reason: str = "",
    reserved_until: str | None = None,
    duration_minutes: float | None = None,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """Reserve an agent or quota group manually so unattended runs leave capacity for human work."""
    if target_kind not in ("agent", "quota_group"):
        raise ResearchError("target_kind must be 'agent' or 'quota_group'")
    clean_target = identity(target_name) if target_kind == "agent" else str(target_name).strip()
    if not clean_target:
        raise ResearchError("Reservation target name must be nonempty")
    clean_by = str(reserved_by).strip()
    if not clean_by:
        raise ResearchError("reserved_by must be nonempty")
    if reserved_until is not None and duration_minutes is not None:
        raise ResearchError("Specify either reserved_until or duration_minutes, not both")
    ref = now_dt or utc_now_dt()
    until_iso: str | None = None
    if duration_minutes is not None:
        if float(duration_minutes) <= 0:
            raise ResearchError("duration_minutes must be > 0")
        until_iso = iso_utc(ref + timedelta(minutes=float(duration_minutes)))
    elif reserved_until is not None:
        until_iso = timestamp(reserved_until)
        if until_iso is None:
            raise ResearchError("reserved_until must be a valid timezone-aware ISO timestamp")
    rid = uuid.uuid4().hex[:12]
    created_ts = iso_utc(ref)
    clean_reason = redact_sensitive(str(reason).strip())[:500]
    with store.transaction() as db:
        ensure_runtime_schema(db)
        db.execute(
            """INSERT INTO agent_reservations(
                id, target_kind, target_name, reserved_by, reason, reserved_until, active, created, released_at
            ) VALUES(?,?,?,?,?,?,1,?,NULL)""",
            (rid, target_kind, clean_target, clean_by, clean_reason, until_iso, created_ts),
        )
        row = dict(db.execute("SELECT * FROM agent_reservations WHERE id=?", (rid,)).fetchone())
    row["active"] = bool(row["active"])
    record_quota_event(
        store,
        clean_target,
        "reserved",
        agent=clean_target if target_kind == "agent" else None,
        observed_reset_at=until_iso,
        reason=clean_reason,
        created=created_ts,
    )
    return row


def release_reservation(
    store: Store,
    *,
    reservation_id: str | None = None,
    target_name: str | None = None,
    target_kind: str | None = None,
    now_dt: datetime | None = None,
) -> int:
    """Release active reservation(s) by ID or target name/kind."""
    if not reservation_id and not target_name:
        raise ResearchError("Specify reservation_id or target_name to release")
    ts = iso_utc(now_dt or utc_now_dt())
    with store.transaction() as db:
        ensure_runtime_schema(db)
        if reservation_id:
            cur = db.execute(
                "UPDATE agent_reservations SET active=0, released_at=? WHERE id=? AND active=1",
                (ts, str(reservation_id).strip()),
            )
            return cur.rowcount
        assert target_name is not None
        if target_kind == "agent":
            names = [identity(target_name)]
            cur = db.execute(
                "UPDATE agent_reservations SET active=0, released_at=? WHERE target_kind='agent' AND target_name=? AND active=1",
                (ts, names[0]),
            )
        elif target_kind == "quota_group":
            cur = db.execute(
                "UPDATE agent_reservations SET active=0, released_at=? WHERE target_kind='quota_group' AND target_name=? AND active=1",
                (ts, str(target_name).strip()),
            )
        else:
            raw_t = str(target_name).strip()
            cur = db.execute(
                "UPDATE agent_reservations SET active=0, released_at=? WHERE active=1 AND (target_name=? OR target_name=?)",
                (ts, identity(raw_t), raw_t),
            )
        return cur.rowcount


def list_active_reservations(store: Store, *, now_dt: datetime | None = None) -> list[dict[str, Any]]:
    """Return active manual reservations after expiring any past their reserved_until timestamp."""
    ref = now_dt or utc_now_dt()
    ts = iso_utc(ref)
    with store.transaction() as db:
        ensure_runtime_schema(db)
        rows = [dict(r) for r in db.execute("SELECT * FROM agent_reservations WHERE active=1 ORDER BY created, id").fetchall()]
        active: list[dict[str, Any]] = []
        for row in rows:
            until = parse_iso(row.get("reserved_until"))
            if until is not None and until <= ref:
                db.execute(
                    "UPDATE agent_reservations SET active=0, released_at=? WHERE id=?",
                    (ts, row["id"]),
                )
                continue
            row["active"] = True
            active.append(row)
        return active


def set_run_control(store: Store, state: str, reason: str = "") -> dict[str, Any]:
    if state not in ("running", "paused", "stop_requested"):
        raise ResearchError(f"Invalid control state: {state}")
    ts = now()
    with store.transaction() as db:
        ensure_runtime_schema(db)
        db.execute(
            "INSERT INTO run_controls(id, state, requested_at, reason) VALUES(1,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET state=excluded.state, requested_at=excluded.requested_at, reason=excluded.reason",
            (state, ts, redact_sensitive(reason)),
        )
        row = dict(db.execute("SELECT * FROM run_controls WHERE id=1").fetchone())
    return row


def get_run_control(store: Store) -> dict[str, Any]:
    with store.transaction() as db:
        ensure_runtime_schema(db)
        return dict(db.execute("SELECT * FROM run_controls WHERE id=1").fetchone())


def create_execution_run(store: Store, policy: ExecutionPolicy, deadline_at: str | None) -> str:
    run_id = uuid.uuid4().hex[:12]
    ts = now()
    with store.transaction() as db:
        ensure_runtime_schema(db)
        db.execute(
            """INSERT INTO execution_runs(
                id, status, started_at, ended_at, deadline_at, policy_json, pid, host, summary_json, updated
            ) VALUES(?, 'running', ?, NULL, ?, ?, ?, ?, '{}', ?)""",
            (run_id, ts, deadline_at, json.dumps(policy.to_dict()), os.getpid(), socket.gethostname(), ts),
        )
    return run_id


def finish_execution_run(store: Store, run_id: str, status: str, summary: dict[str, Any]) -> None:
    ts = now()
    with store.transaction() as db:
        ensure_runtime_schema(db)
        db.execute(
            "UPDATE execution_runs SET status=?, ended_at=?, summary_json=?, updated=? WHERE id=?",
            (status, ts, json.dumps(summary, ensure_ascii=False), ts, run_id),
        )


def acquire_lease(
    store: Store,
    tid: str,
    run_id: str,
    attempt_id: str,
    worker_id: str,
    *,
    ttl_seconds: int,
    worktree_path: str | None,
    branch: str | None,
    now_dt: datetime | None = None,
) -> bool:
    ref = now_dt or utc_now_dt()
    ts = iso_utc(ref)
    exp = iso_utc(ref + timedelta(seconds=ttl_seconds))
    tid = task_id(tid)
    with store.transaction() as db:
        ensure_runtime_schema(db)
        existing = db.execute("SELECT * FROM task_leases WHERE task=?", (tid,)).fetchone()
        if existing is not None:
            existing_exp = parse_iso(existing["expires_at"])
            if existing_exp is not None and existing_exp > ref and is_pid_alive(existing["pid"]):
                return False
            db.execute("DELETE FROM task_leases WHERE task=?", (tid,))
        db.execute(
            """INSERT INTO task_leases(
                task, run_id, attempt_id, worker_id, pid, acquired_at, heartbeat_at,
                expires_at, worktree_path, branch
            ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (tid, run_id, attempt_id, worker_id, os.getpid(), ts, ts, exp, worktree_path, branch),
        )
        return True


def renew_lease(store: Store, tid: str, attempt_id: str, *, ttl_seconds: int, now_dt: datetime | None = None) -> bool:
    ref = now_dt or utc_now_dt()
    ts = iso_utc(ref)
    exp = iso_utc(ref + timedelta(seconds=ttl_seconds))
    with store.transaction() as db:
        ensure_runtime_schema(db)
        cur = db.execute(
            "UPDATE task_leases SET heartbeat_at=?, expires_at=? WHERE task=? AND attempt_id=?",
            (ts, exp, tid, attempt_id),
        )
        return cur.rowcount == 1


def release_lease(store: Store, tid: str, attempt_id: str | None = None) -> None:
    with store.transaction() as db:
        ensure_runtime_schema(db)
        if attempt_id is None:
            db.execute("DELETE FROM task_leases WHERE task=?", (tid,))
        else:
            db.execute("DELETE FROM task_leases WHERE task=? AND attempt_id=?", (tid, attempt_id))


def record_attempt_start(
    store: Store,
    *,
    attempt_id: str,
    run_id: str | None,
    tid: str,
    prompt_revision: int,
    role: str,
    agent: str,
    quota_group: str,
    start_commit: str | None,
    branch: str | None,
    worktree_path: str | None,
    billing_mode: str,
    log_path: str | None,
    prompt_chars: int = 0,
    session_reused: bool = False,
) -> None:
    with store.transaction() as db:
        ensure_runtime_schema(db)
        db.execute(
            """INSERT INTO execution_attempts(
                id, run_id, task, prompt_revision, role, agent, quota_group, session_id,
                status, outcome, exit_code, started_at, ended_at, duration_seconds,
                start_commit, end_commit, branch, worktree_path, billing_mode,
                estimated_additional_spend, error_summary, log_path, review_handoff_id,
                prompt_chars, output_chars, input_tokens, output_tokens, session_reused
            ) VALUES(?,?,?,?,?,?,?,NULL,'running',NULL,NULL,?,NULL,0.0,?,NULL,?,?,?,0.0,'',?,NULL,?,0,NULL,NULL,?)""",
            (
                attempt_id, run_id, tid, prompt_revision, role, agent, quota_group, now(),
                start_commit, branch, worktree_path, billing_mode, log_path,
                int(prompt_chars), 1 if session_reused else 0,
            ),
        )


def record_attempt_finish(
    store: Store,
    *,
    attempt_id: str,
    status: str,
    outcome: str,
    exit_code: int | None,
    duration_seconds: float,
    session_id: str | None = None,
    end_commit: str | None = None,
    estimated_additional_spend: float = 0.0,
    error_summary: str = "",
    review_handoff_id: int | None = None,
    output_chars: int = 0,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cached_input_tokens: int | None = None,
    reasoning_tokens: int | None = None,
    provider_total_tokens: int | None = None,
    model: str | None = None,
    reasoning_level: str | None = None,
    platform: str = "orchestrator_cli",
    context_compacted: bool = False,
) -> None:
    ended_ts = now()
    attempt_row: dict[str, Any] | None = None
    task_type: str | None = None
    with store.transaction() as db:
        ensure_runtime_schema(db)
        has_tokens = any(
            v is not None
            for v in (input_tokens, output_tokens, cached_input_tokens, reasoning_tokens, provider_total_tokens)
        )
        db.execute(
            """UPDATE execution_attempts SET
                status=?, outcome=?, exit_code=?, ended_at=?, duration_seconds=?,
                session_id=COALESCE(?, session_id), end_commit=?, estimated_additional_spend=?,
                error_summary=?, review_handoff_id=?, output_chars=?, input_tokens=?, output_tokens=?,
                cached_input_tokens=?, reasoning_tokens=?, provider_total_tokens=?,
                model=?, reasoning_level=?, platform=?, token_accuracy=?, context_compacted=?
               WHERE id=?""",
            (
                status,
                outcome,
                exit_code,
                ended_ts,
                round(float(duration_seconds), 3),
                session_id,
                end_commit,
                float(estimated_additional_spend),
                redact_sensitive(error_summary)[:500],
                review_handoff_id,
                int(output_chars),
                int(input_tokens) if input_tokens is not None else None,
                int(output_tokens) if output_tokens is not None else None,
                int(cached_input_tokens) if cached_input_tokens is not None else None,
                int(reasoning_tokens) if reasoning_tokens is not None else None,
                int(provider_total_tokens) if provider_total_tokens is not None else None,
                model,
                reasoning_level,
                platform,
                "provider_measured" if has_tokens else "unavailable",
                1 if context_compacted else 0,
                attempt_id,
            ),
        )
        row = db.execute("SELECT * FROM execution_attempts WHERE id=?", (attempt_id,)).fetchone()
        if row is not None:
            attempt_row = dict(row)
            ts_row = db.execute("SELECT task_type FROM task_settings WHERE task=?", (attempt_row["task"],)).fetchone()
            task_type = ts_row["task_type"] if ts_row else None
    if attempt_row is not None:
        record_attempt_usage(
            store,
            attempt_id=attempt_id,
            task=attempt_row["task"],
            role=attempt_row["role"],
            agent=attempt_row["agent"],
            quota_group=attempt_row["quota_group"],
            session_id=attempt_row.get("session_id"),
            model=model,
            reasoning_level=reasoning_level,
            platform=platform,
            task_type=task_type,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_input_tokens,
            reasoning_tokens=reasoning_tokens,
            provider_total_tokens=provider_total_tokens,
            duration_seconds=duration_seconds,
            prompt_chars=attempt_row.get("prompt_chars"),
            output_chars=output_chars,
            session_reused=bool(attempt_row.get("session_reused")),
            context_compacted=context_compacted,
            billing_mode=attempt_row.get("billing_mode") or "subscription",
            estimated_additional_spend=estimated_additional_spend,
            recorded_at=ended_ts,
            outcome=outcome,
        )


def save_checkpoint(
    store: Store,
    *,
    tid: str,
    attempt_id: str | None,
    prompt_revision: int,
    agent: str,
    session_id: str | None,
    source: str,
    valid: bool,
    machine_evidence: dict[str, Any],
    ai_report: dict[str, Any],
    continuation_prompt: str,
) -> str:
    cid = uuid.uuid4().hex[:12]
    with store.transaction() as db:
        ensure_runtime_schema(db)
        db.execute(
            """INSERT INTO checkpoints(
                id, task, attempt_id, prompt_revision, agent, session_id, source, valid,
                machine_evidence_json, ai_report_json, continuation_prompt, created
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                cid,
                tid,
                attempt_id,
                prompt_revision,
                agent,
                session_id,
                source,
                1 if valid else 0,
                json.dumps(machine_evidence, ensure_ascii=False),
                json.dumps(ai_report, ensure_ascii=False),
                continuation_prompt,
                now(),
            ),
        )
    return cid


def latest_checkpoint(store: Store, tid: str, *, valid_only: bool = True) -> dict[str, Any] | None:
    with store.transaction() as db:
        ensure_runtime_schema(db)
        sql = "SELECT * FROM checkpoints WHERE task=?"
        if valid_only:
            sql += " AND valid=1"
        sql += " ORDER BY rowid DESC LIMIT 1"
        row = db.execute(sql, (task_id(tid),)).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["valid"] = bool(item["valid"])
    item["machine_evidence"] = json.loads(item.pop("machine_evidence_json"))
    item["ai_report"] = json.loads(item.pop("ai_report_json"))
    return item


def count_task_attempts(store: Store, tid: str, prompt_revision: int, *, role: str = "implement") -> int:
    with store.transaction() as db:
        ensure_runtime_schema(db)
        row = db.execute(
            "SELECT COUNT(*) FROM execution_attempts WHERE task=? AND prompt_revision=? AND role=?",
            (task_id(tid), prompt_revision, role),
        ).fetchone()
        return int(row[0])


def recover_stale_state(
    store: Store,
    *,
    now_dt: datetime | None = None,
    workspace_inspector: Callable[[str | None, str | None], dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Reconcile expired leases, dead scheduler runs, and stuck running tasks conservatively."""
    ref = now_dt or utc_now_dt()
    ts = iso_utc(ref)
    actions: list[dict[str, Any]] = []

    with store.transaction() as db:
        ensure_runtime_schema(db)
        # 1. Reconcile orphaned execution_runs whose OS process died.
        for run in db.execute("SELECT * FROM execution_runs WHERE status='running'").fetchall():
            if run["pid"] != os.getpid() and not is_pid_alive(run["pid"]):
                db.execute(
                    "UPDATE execution_runs SET status='interrupted', ended_at=?, updated=? WHERE id=?",
                    (ts, ts, run["id"]),
                )
                actions.append({"type": "interrupted_run", "run_id": run["id"]})

        # 2. Identify stale task leases (expired OR dead owning PID).
        leases = [dict(r) for r in db.execute("SELECT * FROM task_leases").fetchall()]
        for lease in leases:
            exp = parse_iso(lease["expires_at"])
            pid_alive = is_pid_alive(lease["pid"])
            same_proc = lease["pid"] == os.getpid()
            is_expired = exp is None or exp <= ref
            if not is_expired and (pid_alive or same_proc):
                continue

            tid = lease["task"]
            attempt_id = lease["attempt_id"]
            attempt = db.execute("SELECT * FROM execution_attempts WHERE id=?", (attempt_id,)).fetchone()
            task = Store.get(db, tid)

            evidence = workspace_inspector(lease["worktree_path"], tid) if workspace_inspector else {
                "worktree_path": lease["worktree_path"],
                "branch": lease["branch"],
                "recovered_by_scheduler": True,
                "reason": "stale_lease_expired_or_dead_process",
            }
            if attempt is not None and attempt["status"] == "running":
                db.execute(
                    """UPDATE execution_attempts SET status='failed', outcome='interrupted_crash',
                        ended_at=?, error_summary=? WHERE id=?""",
                    (ts, "Recovered stale/abandoned worker lease after abrupt termination", attempt_id),
                )

            # Save a conservative crash-recovery checkpoint from machine evidence only.
            cid = uuid.uuid4().hex[:12]
            prompt_row = db.execute(
                "SELECT body FROM prompts WHERE task=? AND revision=?", (tid, task["revision"])
            ).fetchone()
            prompt_body = prompt_row["body"] if prompt_row else task["objective"]
            cont_prompt = (
                f"Previous execution attempt ({attempt_id}) terminated unexpectedly without a final handoff.\n"
                f"Inspect current workspace/branch artifacts and remaining requirements before continuing.\n"
                f"Task objective:\n{prompt_body}"
            )
            agent_name = (attempt["agent"] if attempt is not None else task["owner"]) or "unknown"
            db.execute(
                """INSERT INTO checkpoints(
                    id, task, attempt_id, prompt_revision, agent, session_id, source, valid,
                    machine_evidence_json, ai_report_json, continuation_prompt, created
                ) VALUES(?,?,?,?,?,?, 'crash_recovery', 1, ?, '{}', ?, ?)""",
                (
                    cid,
                    tid,
                    attempt_id,
                    task["revision"],
                    agent_name,
                    attempt["session_id"] if attempt is not None else None,
                    json.dumps(evidence, ensure_ascii=False),
                    cont_prompt,
                    ts,
                ),
            )

            # If task row itself is still marked 'running', return it cleanly to 'waiting' via validated handoff.
            if task["status"] == "running" and task["revision"] >= 1:
                owner = task["owner"] or agent_name
                handoff_body = {
                    "agent": owner,
                    "status": "waiting",
                    "prompt_revision": task["revision"],
                    "last_action": f"Scheduler recovered stale lease {lease['attempt_id']} (process no longer active).",
                    "remaining_work": "Inspect machine-observed workspace changes and complete task requirements.",
                    "continuation_prompt": cont_prompt,
                    "expected_deliverables": task["acceptance"],
                    "next_action": "Resume implementation from crash-recovery checkpoint",
                    "blocker": "Previous worker terminated or lease expired before recording a handoff",
                }
                if lease["branch"]:
                    handoff_body["branch"] = lease["branch"]
                if lease["worktree_path"]:
                    handoff_body["working_directory"] = lease["worktree_path"]
                cur = db.execute(
                    "INSERT INTO handoffs(task,revision,agent,body,created) VALUES(?,?,?,?,?)",
                    (tid, task["revision"], owner, json.dumps(handoff_body, ensure_ascii=False), ts),
                )
                db.execute(
                    "UPDATE tasks SET handoff_id=?, status='waiting', updated=? WHERE id=?",
                    (cur.lastrowid, ts, tid),
                )
                Store.event(db, tid, "crash_recovered", {"attempt_id": attempt_id, "checkpoint_id": cid})

            db.execute("DELETE FROM task_leases WHERE task=?", (tid,))
            actions.append({"type": "recovered_stale_lease", "task": tid, "attempt_id": attempt_id, "checkpoint_id": cid})

        # 3. Also recover orphaned 'running' tasks with unfinished autonomous attempts after scheduler crash.
        running_tasks = [dict(r) for r in db.execute("SELECT * FROM tasks WHERE status='running'").fetchall()]
        for task in running_tasks:
            has_lease = db.execute("SELECT 1 FROM task_leases WHERE task=?", (task["id"],)).fetchone()
            if has_lease or task["revision"] < 1:
                continue
            running_attempts = db.execute(
                "SELECT id, branch, worktree_path FROM execution_attempts WHERE task=? AND status='running'",
                (task["id"],),
            ).fetchall()
            if not running_attempts:
                continue
            for ra in running_attempts:
                db.execute(
                    "UPDATE execution_attempts SET status='failed', outcome='interrupted_crash', ended_at=?, error_summary=? WHERE id=?",
                    (ts, "Scheduler recovered orphaned running attempt after restart", ra["id"]),
                )
            owner = task["owner"] or "scheduler-recovery"
            handoff_body = {
                "agent": owner,
                "status": "waiting",
                "prompt_revision": task["revision"],
                "last_action": "Scheduler startup reconciled orphaned running task without an active worker lease.",
                "remaining_work": "Verify workspace artifacts and continue pending work.",
                "continuation_prompt": f"Orphaned running state reconciled on scheduler startup.\nObjective: {task['objective']}",
                "expected_deliverables": task["acceptance"],
                "next_action": "Resume execution after crash reconciliation",
                "blocker": "Scheduler or worker exited while task was running",
            }
            cur = db.execute(
                "INSERT INTO handoffs(task,revision,agent,body,created) VALUES(?,?,?,?,?)",
                (task["id"], task["revision"], owner, json.dumps(handoff_body, ensure_ascii=False), ts),
            )
            db.execute(
                "UPDATE tasks SET handoff_id=?, status='waiting', updated=? WHERE id=?",
                (cur.lastrowid, ts, task["id"]),
            )
            Store.event(db, task["id"], "orphaned_task_recovered", {})
            actions.append({"type": "recovered_orphaned_task", "task": task["id"]})

    return actions
