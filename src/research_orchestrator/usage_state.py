"""Persistent usage ledger, quota event history, budgets, and import-source state.

Extends the local workspace SQLite database additively while keeping
PRAGMA user_version = 1 and preserving historical v0.1/v0.2/v0.3 records.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import sqlite3
from typing import Any, Mapping
import uuid

from .policy import redact_sensitive
from .store import ResearchError, Store, identity, now, timestamp


VALID_SOURCE_CATEGORIES = ("orchestrator", "external")
VALID_TOKEN_ACCURACY = (
    "provider_measured",
    "locally_estimated",
    "manual_reported",
    "unavailable",
)
VALID_SPEND_VERIFICATION = (
    "verified_zero_subscription",
    "verified_amount",
    "unknown",
)
VALID_WORK_CATEGORIES = (
    "mathematical_development",
    "computational_implementation",
    "independent_verification",
    "ai_supervision",
    "literature_review",
    "academic_editorial_refinement",
    "general",
)
VALID_BUDGET_SCOPES = ("global", "quota_group", "agent", "project", "task_type")
VALID_BUDGET_PERIODS = ("daily", "weekly", "monthly", "run")
VALID_BUDGET_ACTIONS = ("warn", "pause_non_critical", "block_low_priority")
VALID_QUOTA_EVENT_TYPES = (
    "exhausted",
    "recovered",
    "reset_observed",
    "auth_required",
    "reserved",
    "released",
)

PROVIDER_BY_ADAPTER: dict[str, str] = {
    "claude": "anthropic",
    "claude_code": "anthropic",
    "claude_web": "anthropic",
    "codex": "openai",
    "chatgpt_web": "openai",
    "openai": "openai",
    "gemini": "google",
    "gemini_cli": "google",
    "antigravity": "google",
    "simulated": "simulated",
}

USAGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_records(
    id TEXT PRIMARY KEY,
    dedupe_key TEXT NOT NULL UNIQUE,
    source_category TEXT NOT NULL CHECK(source_category IN ('orchestrator', 'external')),
    source_name TEXT NOT NULL,
    provider TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT 'cli',
    agent TEXT,
    model TEXT,
    reasoning_level TEXT,
    subscription TEXT,
    quota_group TEXT,
    project TEXT NOT NULL DEFAULT 'default',
    task TEXT,
    session_id TEXT,
    attempt_id TEXT,
    role TEXT NOT NULL DEFAULT 'general',
    work_category TEXT NOT NULL DEFAULT 'general',
    input_tokens INTEGER,
    output_tokens INTEGER,
    cached_input_tokens INTEGER,
    reasoning_tokens INTEGER,
    provider_total_tokens INTEGER,
    estimated_tokens INTEGER,
    token_accuracy TEXT NOT NULL CHECK(token_accuracy IN ('provider_measured', 'locally_estimated', 'manual_reported', 'unavailable')),
    estimation_method TEXT NOT NULL DEFAULT '',
    requests_count INTEGER NOT NULL DEFAULT 1,
    retries_count INTEGER NOT NULL DEFAULT 0,
    duration_seconds REAL,
    verified_additional_spend_usd REAL,
    spend_verification TEXT NOT NULL DEFAULT 'unknown' CHECK(spend_verification IN ('verified_zero_subscription', 'verified_amount', 'unknown')),
    prompt_chars INTEGER,
    output_chars INTEGER,
    session_reused INTEGER NOT NULL DEFAULT 0,
    context_compacted INTEGER NOT NULL DEFAULT 0,
    recorded_at TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_usage_records_recorded_at ON usage_records(recorded_at);
CREATE INDEX IF NOT EXISTS idx_usage_records_session_id ON usage_records(session_id);
CREATE INDEX IF NOT EXISTS idx_usage_records_provider ON usage_records(provider, platform);
CREATE INDEX IF NOT EXISTS idx_usage_records_project ON usage_records(project);
CREATE TABLE IF NOT EXISTS quota_events(
    id TEXT PRIMARY KEY,
    quota_group TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    agent TEXT,
    event_type TEXT NOT NULL CHECK(event_type IN ('exhausted', 'recovered', 'reset_observed', 'auth_required', 'reserved', 'released')),
    observed_reset_at TEXT,
    reason TEXT NOT NULL DEFAULT '',
    task TEXT,
    attempt_id TEXT,
    created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quota_events_created ON quota_events(created);
CREATE INDEX IF NOT EXISTS idx_quota_events_qg ON quota_events(quota_group, created);
CREATE TABLE IF NOT EXISTS usage_budgets(
    id TEXT PRIMARY KEY,
    scope_kind TEXT NOT NULL CHECK(scope_kind IN ('global', 'quota_group', 'agent', 'project', 'task_type')),
    scope_value TEXT NOT NULL,
    period TEXT NOT NULL CHECK(period IN ('daily', 'weekly', 'monthly', 'run')),
    max_tokens INTEGER,
    max_requests INTEGER,
    max_duration_seconds REAL,
    warn_threshold_ratio REAL NOT NULL DEFAULT 0.8,
    action_on_exceed TEXT NOT NULL DEFAULT 'warn' CHECK(action_on_exceed IN ('warn', 'pause_non_critical', 'block_low_priority')),
    enabled INTEGER NOT NULL DEFAULT 1,
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage_import_sources(
    source_name TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    source_path TEXT,
    default_project TEXT,
    last_imported_at TEXT,
    last_import_count INTEGER NOT NULL DEFAULT 0,
    updated TEXT NOT NULL
);
"""

_EXECUTION_ATTEMPTS_USAGE_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("cached_input_tokens", "INTEGER"),
    ("reasoning_tokens", "INTEGER"),
    ("provider_total_tokens", "INTEGER"),
    ("model", "TEXT"),
    ("reasoning_level", "TEXT"),
    ("platform", "TEXT"),
    ("token_accuracy", "TEXT"),
    ("estimation_method", "TEXT"),
    ("verified_additional_spend", "REAL"),
    ("context_compacted", "INTEGER NOT NULL DEFAULT 0"),
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def ensure_usage_schema(db: sqlite3.Connection) -> None:
    """Create additive usage analytics tables and attempt columns inside an open transaction."""
    for stmt in USAGE_SCHEMA.split(";"):
        if stmt.strip():
            db.execute(stmt)
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='execution_attempts'").fetchone():
        existing = {row[1] for row in db.execute("PRAGMA table_info(execution_attempts)").fetchall()}
        for col, col_def in _EXECUTION_ATTEMPTS_USAGE_MIGRATIONS:
            if col not in existing:
                db.execute(f"ALTER TABLE execution_attempts ADD COLUMN {col} {col_def}")


def infer_provider(agent_or_source: str | None) -> str:
    key = str(agent_or_source or "").strip().casefold()
    if key in PROVIDER_BY_ADAPTER:
        return PROVIDER_BY_ADAPTER[key]
    for prefix, prov in (
        ("claude", "anthropic"),
        ("anthropic", "anthropic"),
        ("codex", "openai"),
        ("openai", "openai"),
        ("chatgpt", "openai"),
        ("gpt", "openai"),
        ("gemini", "google"),
        ("antigravity", "google"),
        ("google", "google"),
    ):
        if prefix in key:
            return prov
    return key or "unknown"


def infer_work_category(role: str | None, task_type: str | None = None) -> str:
    """Map execution role and task_type to one of the standard research work categories."""
    r = str(role or "").strip().casefold()
    t = str(task_type or "").strip().casefold()
    if r == "review" or t == "verification":
        return "independent_verification"
    if r == "supervise" or t == "supervision":
        return "ai_supervision"
    if r == "editorial" or t in ("editorial", "editorial_prose", "mathematical_exposition", "academic_editorial_refinement"):
        return "academic_editorial_refinement"
    if t in ("mathematical_analysis", "advanced_mathematical_reasoning", "mathematical_development", "math", "proof"):
        return "mathematical_development"
    if t in ("software_implementation", "numerical_experiments", "computational_implementation", "code", "implementation"):
        return "computational_implementation"
    if t in ("literature_review", "literature", "survey"):
        return "literature_review"
    return "general"


def sanitize_project_label(raw_project: str | None, *, fallback: str = "default") -> str:
    """Return a privacy-safe project label without exposing raw local filesystem paths."""
    if not raw_project:
        return fallback
    cleaned = str(raw_project).strip()
    if not cleaned:
        return fallback
    # If it looks like a filesystem path, use a redacted basename + short hash so no home path leaks.
    if "/" in cleaned or "\\" in cleaned:
        parts = [p for p in cleaned.replace("\\", "/").split("/") if p]
        base = parts[-1] if parts else fallback
        # Avoid leaking username if path ends at home directory.
        if len(parts) >= 2 and parts[-2].casefold() in ("users", "home"):
            digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:8]
            return f"workspace-{digest}"
        return redact_sensitive(base)[:80] or fallback
    return redact_sensitive(cleaned)[:80] or fallback


def _sanitize_metadata(metadata: Mapping[str, Any] | None) -> dict[str, Any]:
    if not metadata:
        return {}
    forbidden_keys = {"prompt", "prompts", "content", "messages", "manuscript", "diff", "token", "secret", "api_key", "password", "cookie", "authorization"}
    out: dict[str, Any] = {}
    for k, v in metadata.items():
        ks = str(k).strip()
        if ks.casefold() in forbidden_keys:
            continue
        if isinstance(v, (int, float, bool)) or v is None:
            out[ks] = v
        elif isinstance(v, str):
            out[ks] = redact_sensitive(v)[:300]
        elif isinstance(v, (list, tuple)):
            out[ks] = [redact_sensitive(str(x))[:120] for x in v[:20]]
    return out


def _opt_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    val = int(value)
    if val < 0:
        raise ResearchError("Token/count metrics must be non-negative")
    return val


def _opt_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    val = float(value)
    if val < 0:
        raise ResearchError("Duration/spend metrics must be non-negative")
    return val


def record_usage_event(
    store: Store,
    *,
    dedupe_key: str,
    source_category: str,
    source_name: str,
    provider: str,
    platform: str = "cli",
    agent: str | None = None,
    model: str | None = None,
    reasoning_level: str | None = None,
    subscription: str | None = None,
    quota_group: str | None = None,
    project: str | None = None,
    task: str | None = None,
    session_id: str | None = None,
    attempt_id: str | None = None,
    role: str = "general",
    work_category: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cached_input_tokens: int | None = None,
    reasoning_tokens: int | None = None,
    provider_total_tokens: int | None = None,
    estimated_tokens: int | None = None,
    token_accuracy: str = "unavailable",
    estimation_method: str = "",
    requests_count: int = 1,
    retries_count: int = 0,
    duration_seconds: float | None = None,
    verified_additional_spend_usd: float | None = None,
    spend_verification: str = "unknown",
    prompt_chars: int | None = None,
    output_chars: int | None = None,
    session_reused: bool = False,
    context_compacted: bool = False,
    recorded_at: str | None = None,
    metadata: Mapping[str, Any] | None = None,
    skip_if_orchestrator_session: bool = True,
) -> dict[str, Any]:
    """Insert a usage ledger record idempotently. Never fabricates missing telemetry as 0."""
    if source_category not in VALID_SOURCE_CATEGORIES:
        raise ResearchError(f"Unsupported source_category: {source_category}")
    if token_accuracy not in VALID_TOKEN_ACCURACY:
        raise ResearchError(f"Unsupported token_accuracy: {token_accuracy}")
    if spend_verification not in VALID_SPEND_VERIFICATION:
        raise ResearchError(f"Unsupported spend_verification: {spend_verification}")
    if token_accuracy == "locally_estimated" and not str(estimation_method).strip():
        raise ResearchError("locally_estimated records must specify estimation_method")
    if spend_verification == "unknown" and verified_additional_spend_usd is not None:
        raise ResearchError("Cannot attach verified_additional_spend_usd when spend_verification='unknown'")

    clean_dedupe = str(dedupe_key).strip()
    if not clean_dedupe:
        raise ResearchError("dedupe_key is required")

    in_tok = _opt_int(input_tokens)
    out_tok = _opt_int(output_tokens)
    cache_tok = _opt_int(cached_input_tokens)
    reas_tok = _opt_int(reasoning_tokens)
    prov_tot = _opt_int(provider_total_tokens)
    est_tok = _opt_int(estimated_tokens)
    p_chars = _opt_int(prompt_chars)
    o_chars = _opt_int(output_chars)
    dur = _opt_float(duration_seconds)
    spend = _opt_float(verified_additional_spend_usd)
    reqs = max(0, int(requests_count))
    retries = max(0, int(retries_count))

    # If no token counts at all are provided, accuracy cannot claim provider_measured.
    has_measured = any(v is not None for v in (in_tok, out_tok, cache_tok, reas_tok, prov_tot))
    if token_accuracy == "provider_measured" and not has_measured:
        token_accuracy = "unavailable"
    if token_accuracy == "locally_estimated" and est_tok is None and not has_measured:
        token_accuracy = "unavailable"

    rec_ts = timestamp(recorded_at) if recorded_at else now()
    if rec_ts is None:
        rec_ts = now()
    imp_ts = now()
    proj = sanitize_project_label(project, fallback=sanitize_project_label(store.root.name))
    wcat = work_category if work_category in VALID_WORK_CATEGORIES else infer_work_category(role)
    clean_meta = _sanitize_metadata(metadata)
    rid = uuid.uuid4().hex[:16]

    with store.transaction() as db:
        ensure_usage_schema(db)
        # Prevent double-counting external sessions already tracked by Orchestrator
        # (checking both usage_records and pre-backfill execution_attempts).
        if source_category == "external" and skip_if_orchestrator_session and session_id:
            sid_clean = str(session_id).strip()
            in_usage = db.execute(
                "SELECT 1 FROM usage_records WHERE source_category='orchestrator' AND session_id=? LIMIT 1",
                (sid_clean,),
            ).fetchone()
            in_attempts = (
                db.execute(
                    "SELECT 1 FROM execution_attempts WHERE session_id=? LIMIT 1",
                    (sid_clean,),
                ).fetchone()
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='execution_attempts'").fetchone()
                else None
            )
            if in_usage is not None or in_attempts is not None:
                return {"inserted": False, "skipped_reason": "already_tracked_by_orchestrator", "dedupe_key": clean_dedupe}

        existing = db.execute("SELECT id FROM usage_records WHERE dedupe_key=?", (clean_dedupe,)).fetchone()
        if existing is not None:
            return {"inserted": False, "skipped_reason": "duplicate_dedupe_key", "id": existing["id"], "dedupe_key": clean_dedupe}

        db.execute(
            """INSERT INTO usage_records(
                id, dedupe_key, source_category, source_name, provider, platform,
                agent, model, reasoning_level, subscription, quota_group,
                project, task, session_id, attempt_id, role, work_category,
                input_tokens, output_tokens, cached_input_tokens, reasoning_tokens,
                provider_total_tokens, estimated_tokens, token_accuracy, estimation_method,
                requests_count, retries_count, duration_seconds,
                verified_additional_spend_usd, spend_verification,
                prompt_chars, output_chars, session_reused, context_compacted,
                recorded_at, imported_at, metadata_json
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                rid,
                clean_dedupe,
                source_category,
                str(source_name).strip()[:80],
                str(provider).strip().casefold()[:80],
                str(platform).strip().casefold()[:40],
                redact_sensitive(agent)[:80] if agent else None,
                redact_sensitive(model)[:120] if model else None,
                redact_sensitive(reasoning_level)[:40] if reasoning_level else None,
                redact_sensitive(subscription)[:120] if subscription else None,
                redact_sensitive(quota_group)[:120] if quota_group else None,
                proj,
                str(task).strip()[:80] if task else None,
                str(session_id).strip()[:160] if session_id else None,
                str(attempt_id).strip()[:80] if attempt_id else None,
                str(role).strip().casefold()[:40] or "general",
                wcat,
                in_tok,
                out_tok,
                cache_tok,
                reas_tok,
                prov_tot,
                est_tok,
                token_accuracy,
                str(estimation_method).strip()[:80],
                reqs,
                retries,
                round(dur, 3) if dur is not None else None,
                round(spend, 6) if spend is not None else None,
                spend_verification,
                p_chars,
                o_chars,
                1 if session_reused else 0,
                1 if context_compacted else 0,
                rec_ts,
                imp_ts,
                json.dumps(clean_meta, sort_keys=True),
            ),
        )
    return {"inserted": True, "id": rid, "dedupe_key": clean_dedupe}


def record_attempt_usage(
    store: Store,
    *,
    attempt_id: str,
    task: str,
    role: str,
    agent: str,
    quota_group: str,
    session_id: str | None = None,
    model: str | None = None,
    reasoning_level: str | None = None,
    platform: str = "orchestrator_cli",
    task_type: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cached_input_tokens: int | None = None,
    reasoning_tokens: int | None = None,
    provider_total_tokens: int | None = None,
    duration_seconds: float | None = None,
    prompt_chars: int | None = None,
    output_chars: int | None = None,
    session_reused: bool = False,
    context_compacted: bool = False,
    retries_count: int = 0,
    billing_mode: str = "subscription",
    estimated_additional_spend: float | None = None,
    recorded_at: str | None = None,
    outcome: str | None = None,
) -> dict[str, Any]:
    """Record an Orchestrator-managed execution attempt in the unified usage ledger."""
    has_tokens = any(
        v is not None
        for v in (input_tokens, output_tokens, cached_input_tokens, reasoning_tokens, provider_total_tokens)
    )
    accuracy = "provider_measured" if has_tokens else "unavailable"
    prov = infer_provider(agent)
    # Subscription-only runs cannot verify server-side extra-usage credits for claude/codex locally.
    if billing_mode == "subscription" and prov == "simulated":
        spend_ver = "verified_zero_subscription"
        ver_spend = 0.0
    elif billing_mode == "paid_authorized" and estimated_additional_spend is not None:
        spend_ver = "unknown"
        ver_spend = None
    else:
        spend_ver = "unknown"
        ver_spend = None

    return record_usage_event(
        store,
        dedupe_key=f"orch:attempt:{attempt_id}",
        source_category="orchestrator",
        source_name="orchestrator",
        provider=prov,
        platform=platform,
        agent=agent,
        model=model,
        reasoning_level=reasoning_level,
        subscription=quota_group,
        quota_group=quota_group,
        project=sanitize_project_label(store.root.name),
        task=task,
        session_id=session_id,
        attempt_id=attempt_id,
        role=role,
        work_category=infer_work_category(role, task_type),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached_input_tokens,
        reasoning_tokens=reasoning_tokens,
        provider_total_tokens=provider_total_tokens,
        token_accuracy=accuracy,
        requests_count=1,
        retries_count=retries_count,
        duration_seconds=duration_seconds,
        verified_additional_spend_usd=ver_spend,
        spend_verification=spend_ver,
        prompt_chars=prompt_chars,
        output_chars=output_chars,
        session_reused=session_reused,
        context_compacted=context_compacted,
        recorded_at=recorded_at,
        metadata={"outcome": outcome or "", "billing_mode": billing_mode},
        skip_if_orchestrator_session=False,
    )


def backfill_attempts_to_usage_ledger(store: Store) -> int:
    """Idempotently backfill historical execution_attempts into usage_records."""
    with store.transaction() as db:
        ensure_usage_schema(db)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='execution_attempts'").fetchone():
            return 0
        rows = db.execute(
            """SELECT a.*, ts.task_type
               FROM execution_attempts a
               LEFT JOIN task_settings ts ON ts.task = a.task
               WHERE a.status != 'running'
                 AND NOT EXISTS (
                     SELECT 1 FROM usage_records u WHERE u.dedupe_key = 'orch:attempt:' || a.id
                 )
               ORDER BY a.rowid"""
        ).fetchall()
    inserted = 0
    for r in rows:
        item = dict(r)
        res = record_attempt_usage(
            store,
            attempt_id=item["id"],
            task=item["task"],
            role=item["role"],
            agent=item["agent"],
            quota_group=item["quota_group"],
            session_id=item.get("session_id"),
            model=item.get("model"),
            reasoning_level=item.get("reasoning_level"),
            platform=item.get("platform") or "orchestrator_cli",
            task_type=item.get("task_type"),
            input_tokens=item.get("input_tokens"),
            output_tokens=item.get("output_tokens"),
            cached_input_tokens=item.get("cached_input_tokens"),
            reasoning_tokens=item.get("reasoning_tokens"),
            provider_total_tokens=item.get("provider_total_tokens"),
            duration_seconds=item.get("duration_seconds"),
            prompt_chars=item.get("prompt_chars"),
            output_chars=item.get("output_chars"),
            session_reused=bool(item.get("session_reused")),
            context_compacted=bool(item.get("context_compacted")),
            billing_mode=item.get("billing_mode") or "subscription",
            estimated_additional_spend=item.get("estimated_additional_spend"),
            recorded_at=item.get("ended_at") or item.get("started_at"),
            outcome=item.get("outcome") or item.get("status"),
        )
        if res.get("inserted"):
            inserted += 1
    return inserted


def record_quota_event(
    store: Store,
    quota_group: str,
    event_type: str,
    *,
    provider: str | None = None,
    agent: str | None = None,
    observed_reset_at: str | None = None,
    reason: str = "",
    task: str | None = None,
    attempt_id: str | None = None,
    created: str | None = None,
) -> dict[str, Any]:
    """Record a quota exhaustion, recovery, reset observation, or reservation event."""
    if event_type not in VALID_QUOTA_EVENT_TYPES:
        raise ResearchError(f"Unsupported quota event_type: {event_type}")
    eid = uuid.uuid4().hex[:14]
    ts = timestamp(created) if created else now()
    if ts is None:
        ts = now()
    reset_ts = timestamp(observed_reset_at) if observed_reset_at else None
    prov = provider or infer_provider(agent or quota_group)
    with store.transaction() as db:
        ensure_usage_schema(db)
        db.execute(
            """INSERT INTO quota_events(
                id, quota_group, provider, agent, event_type,
                observed_reset_at, reason, task, attempt_id, created
            ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                eid,
                str(quota_group).strip()[:120],
                prov[:80],
                redact_sensitive(agent)[:80] if agent else None,
                event_type,
                reset_ts,
                redact_sensitive(reason)[:400],
                str(task).strip()[:80] if task else None,
                str(attempt_id).strip()[:80] if attempt_id else None,
                ts,
            ),
        )
    return {
        "id": eid,
        "quota_group": quota_group,
        "provider": prov,
        "agent": agent,
        "event_type": event_type,
        "observed_reset_at": reset_ts,
        "created": ts,
    }


def list_quota_events(
    store: Store,
    *,
    since: str | None = None,
    until: str | None = None,
    quota_group: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    with store.transaction() as db:
        ensure_usage_schema(db)
        clauses: list[str] = []
        params: list[Any] = []
        if since:
            clauses.append("created >= ?")
            params.append(timestamp(since))
        if until:
            clauses.append("created <= ?")
            params.append(timestamp(until))
        if quota_group:
            clauses.append("quota_group = ?")
            params.append(quota_group)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        rows = db.execute(
            f"SELECT * FROM quota_events {where} ORDER BY created DESC, rowid DESC LIMIT ?",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def configure_import_source(
    store: Store,
    source_name: str,
    *,
    enabled: bool,
    source_path: str | None = None,
    default_project: str | None = None,
) -> dict[str, Any]:
    """Explicitly enable or disable an external usage import source."""
    key = str(source_name).strip().casefold()
    if not key:
        raise ResearchError("source_name is required")
    ts = now()
    proj = sanitize_project_label(default_project) if default_project else None
    with store.transaction() as db:
        ensure_usage_schema(db)
        db.execute(
            """INSERT INTO usage_import_sources(
                source_name, enabled, source_path, default_project, last_imported_at, last_import_count, updated
            ) VALUES(?,?,?,?,NULL,0,?)
            ON CONFLICT(source_name) DO UPDATE SET
                enabled=excluded.enabled,
                source_path=COALESCE(excluded.source_path, usage_import_sources.source_path),
                default_project=COALESCE(excluded.default_project, usage_import_sources.default_project),
                updated=excluded.updated""",
            (key, 1 if enabled else 0, source_path, proj, ts),
        )
        row = dict(db.execute("SELECT * FROM usage_import_sources WHERE source_name=?", (key,)).fetchone())
    row["enabled"] = bool(row["enabled"])
    if row.get("source_path"):
        row["source_path"] = redact_sensitive(row["source_path"])
    return row


def get_import_source(store: Store, source_name: str) -> dict[str, Any] | None:
    key = str(source_name).strip().casefold()
    with store.transaction() as db:
        ensure_usage_schema(db)
        row = db.execute("SELECT * FROM usage_import_sources WHERE source_name=?", (key,)).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["enabled"] = bool(item["enabled"])
    return item


def update_import_source_watermark(store: Store, source_name: str, imported_count: int) -> None:
    key = str(source_name).strip().casefold()
    ts = now()
    with store.transaction() as db:
        ensure_usage_schema(db)
        db.execute(
            """INSERT INTO usage_import_sources(
                source_name, enabled, source_path, default_project, last_imported_at, last_import_count, updated
            ) VALUES(?, 0, NULL, NULL, ?, ?, ?)
            ON CONFLICT(source_name) DO UPDATE SET
                last_imported_at=excluded.last_imported_at,
                last_import_count=excluded.last_import_count,
                updated=excluded.updated""",
            (key, ts, int(imported_count), ts),
        )


def list_import_sources(store: Store) -> list[dict[str, Any]]:
    with store.transaction() as db:
        ensure_usage_schema(db)
        rows = db.execute("SELECT * FROM usage_import_sources ORDER BY source_name").fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["enabled"] = bool(item["enabled"])
        if item.get("source_path"):
            item["source_path"] = redact_sensitive(item["source_path"])
        out.append(item)
    return out


def set_usage_budget(
    store: Store,
    *,
    scope_kind: str,
    scope_value: str = "*",
    period: str = "daily",
    max_tokens: int | None = None,
    max_requests: int | None = None,
    max_duration_seconds: float | None = None,
    warn_threshold_ratio: float = 0.8,
    action_on_exceed: str = "warn",
    enabled: bool = True,
    budget_id: str | None = None,
) -> dict[str, Any]:
    """Create or update a token, request, or execution-time budget."""
    if scope_kind not in VALID_BUDGET_SCOPES:
        raise ResearchError(f"Unsupported budget scope_kind: {scope_kind}")
    if period not in VALID_BUDGET_PERIODS:
        raise ResearchError(f"Unsupported budget period: {period}")
    if action_on_exceed not in VALID_BUDGET_ACTIONS:
        raise ResearchError(f"Unsupported budget action_on_exceed: {action_on_exceed}")
    if max_tokens is None and max_requests is None and max_duration_seconds is None:
        raise ResearchError("Specify at least one of max_tokens, max_requests, or max_duration_seconds")
    if not (0.0 < float(warn_threshold_ratio) <= 1.0):
        raise ResearchError("warn_threshold_ratio must be in (0, 1]")
    mt = _opt_int(max_tokens)
    mr = _opt_int(max_requests)
    md = _opt_float(max_duration_seconds)
    val = "*" if scope_kind == "global" else (identity(scope_value) if scope_kind == "agent" else str(scope_value).strip())
    if not val:
        raise ResearchError("scope_value must be nonempty")
    bid = budget_id or f"{scope_kind}:{val}:{period}"
    ts = now()
    with store.transaction() as db:
        ensure_usage_schema(db)
        db.execute(
            """INSERT INTO usage_budgets(
                id, scope_kind, scope_value, period,
                max_tokens, max_requests, max_duration_seconds,
                warn_threshold_ratio, action_on_exceed, enabled, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                max_tokens=excluded.max_tokens,
                max_requests=excluded.max_requests,
                max_duration_seconds=excluded.max_duration_seconds,
                warn_threshold_ratio=excluded.warn_threshold_ratio,
                action_on_exceed=excluded.action_on_exceed,
                enabled=excluded.enabled,
                updated=excluded.updated""",
            (bid, scope_kind, val, period, mt, mr, md, float(warn_threshold_ratio), action_on_exceed, 1 if enabled else 0, ts),
        )
        row = dict(db.execute("SELECT * FROM usage_budgets WHERE id=?", (bid,)).fetchone())
    row["enabled"] = bool(row["enabled"])
    return row


def list_usage_budgets(store: Store, *, enabled_only: bool = False) -> list[dict[str, Any]]:
    with store.transaction() as db:
        ensure_usage_schema(db)
        sql = "SELECT * FROM usage_budgets WHERE enabled=1 ORDER BY id" if enabled_only else "SELECT * FROM usage_budgets ORDER BY id"
        rows = db.execute(sql).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["enabled"] = bool(item["enabled"])
        out.append(item)
    return out


def remove_usage_budget(store: Store, budget_id: str) -> int:
    with store.transaction() as db:
        ensure_usage_schema(db)
        cur = db.execute("DELETE FROM usage_budgets WHERE id=?", (str(budget_id).strip(),))
        return cur.rowcount


def _period_window_start(period: str, ref: datetime) -> datetime | None:
    if period == "daily":
        return ref.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "weekly":
        start_day = ref - timedelta(days=ref.weekday())
        return start_day.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "monthly":
        return ref.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return None


def _record_effective_tokens(row: Mapping[str, Any]) -> int | None:
    """Return total tokens for a record if measured/reported, else None (never 0 for missing)."""
    if row.get("provider_total_tokens") is not None:
        return int(row["provider_total_tokens"])
    in_t = row.get("input_tokens")
    out_t = row.get("output_tokens")
    if in_t is not None or out_t is not None:
        return int(in_t or 0) + int(out_t or 0)
    if row.get("token_accuracy") == "locally_estimated" and row.get("estimated_tokens") is not None:
        return int(row["estimated_tokens"])
    return None


def evaluate_budgets(
    store: Store,
    *,
    now_dt: datetime | None = None,
    run_started_at: str | None = None,
) -> dict[str, Any]:
    """Evaluate all enabled budgets against current ledger consumption.

    Returns structured status, warnings, exceeded list, and per-scope conservation flags.
    """
    ref = (now_dt or _utc_now()).astimezone(timezone.utc)
    budgets = list_usage_budgets(store, enabled_only=True)
    if not budgets:
        return {"budgets": [], "warnings": [], "exceeded": []}

    backfill_attempts_to_usage_ledger(store)
    with store.transaction() as db:
        ensure_usage_schema(db)
        all_rows = [dict(r) for r in db.execute("SELECT * FROM usage_records").fetchall()]

    evaluated: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    exceeded: list[dict[str, Any]] = []

    for b in budgets:
        if b["period"] == "run":
            start_iso = timestamp(run_started_at) if run_started_at else None
        else:
            start_dt = _period_window_start(b["period"], ref)
            start_iso = _iso_utc(start_dt) if start_dt else None

        tok_sum = 0
        saw_tok = False
        req_sum = 0
        dur_sum = 0.0
        saw_dur = False

        for r in all_rows:
            if start_iso and r["recorded_at"] < start_iso:
                continue
            sk = b["scope_kind"]
            sv = b["scope_value"]
            if sk == "quota_group" and (r.get("quota_group") or "") != sv:
                continue
            if sk == "agent":
                ag_raw = r.get("agent")
                if not ag_raw or identity(str(ag_raw)) != identity(sv):
                    continue
            if sk == "project" and (r.get("project") or "") != sv:
                continue
            if sk == "task_type" and (r.get("work_category") or "") != sv:
                continue

            t_val = _record_effective_tokens(r)
            if t_val is not None:
                tok_sum += t_val
                saw_tok = True
            req_sum += int(r.get("requests_count") or 0)
            if r.get("duration_seconds") is not None:
                dur_sum += float(r["duration_seconds"])
                saw_dur = True

        ratios: dict[str, float] = {}
        if b["max_tokens"] is not None and b["max_tokens"] > 0 and saw_tok:
            ratios["tokens"] = round(tok_sum / b["max_tokens"], 4)
        if b["max_requests"] is not None and b["max_requests"] > 0:
            ratios["requests"] = round(req_sum / b["max_requests"], 4)
        if b["max_duration_seconds"] is not None and b["max_duration_seconds"] > 0 and saw_dur:
            ratios["duration_seconds"] = round(dur_sum / b["max_duration_seconds"], 4)

        max_ratio = max(ratios.values()) if ratios else 0.0
        status = "ok"
        if max_ratio >= 1.0:
            status = "exceeded"
        elif max_ratio >= float(b["warn_threshold_ratio"]):
            status = "warning"

        entry = {
            "id": b["id"],
            "scope_kind": b["scope_kind"],
            "scope_value": b["scope_value"],
            "period": b["period"],
            "action_on_exceed": b["action_on_exceed"],
            "warn_threshold_ratio": float(b["warn_threshold_ratio"]),
            "limits": {
                "max_tokens": b["max_tokens"],
                "max_requests": b["max_requests"],
                "max_duration_seconds": b["max_duration_seconds"],
            },
            "observed": {
                "tokens": tok_sum if saw_tok else None,
                "requests": req_sum,
                "duration_seconds": round(dur_sum, 3) if saw_dur else None,
            },
            "utilization_ratios": ratios,
            "max_utilization_ratio": max_ratio,
            "status": status,
        }
        evaluated.append(entry)
        if status == "warning":
            warnings.append(entry)
        elif status == "exceeded":
            exceeded.append(entry)

    return {"budgets": evaluated, "warnings": warnings, "exceeded": exceeded}
