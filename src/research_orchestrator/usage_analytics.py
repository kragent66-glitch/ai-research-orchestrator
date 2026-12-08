"""Usage analytics reports, optimization insights, JSON/CSV exports, and local dashboard.

Strictly local-first with zero external dependencies. Never fabricates missing
telemetry as zero and never infers remaining provider subscription quota from
token counts.
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone, tzinfo
import html
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .policy import CAPABILITY_ADVANCED_MATH, redact_sensitive
from .runtime_state import (
    ensure_runtime_schema,
    get_provider_capacity,
    get_task_settings_map,
    list_active_reservations,
    list_agent_configs,
)
from .store import ResearchError, Store, identity, timestamp
from .usage_state import (
    VALID_WORK_CATEGORIES,
    backfill_attempts_to_usage_ledger,
    ensure_usage_schema,
    evaluate_budgets,
    list_quota_events,
)


QUOTA_CAPACITY_DISCLAIMER = (
    "Token counts and provider subscription quota consumption are distinct quantities. "
    "Remaining subscription capacity is not inferred from token counts."
)
DIFFICULTY_CAVEAT = (
    "Tokens per task vary substantially with scientific difficulty (e.g., open mathematical proofs, "
    "complex simulations, independent verification, and editorial passes) and should not be compared "
    "without task-difficulty context."
)


def _resolve_tz(tz_name: str | None) -> tuple[str, tzinfo]:
    name = str(tz_name or "UTC").strip() or "UTC"
    if name.upper() in ("UTC", "Z", "ETC/UTC"):
        return "UTC", timezone.utc
    try:
        return name, ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise ResearchError(f"Unknown IANA timezone: {name}") from exc


def _resolve_period_bounds(
    period: str,
    *,
    since: str | None = None,
    until: str | None = None,
    now_dt: datetime | None = None,
    tz: str = "UTC",
) -> tuple[str | None, str | None]:
    _tz_label, tz_obj = _resolve_tz(tz)
    ref_local = (now_dt or datetime.now(timezone.utc)).astimezone(tz_obj)
    p = str(period or "historical").strip().casefold()
    if p == "historical" or p == "all":
        return (timestamp(since) if since else None, timestamp(until) if until else None)
    if p == "daily":
        start = ref_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        return start.isoformat(timespec="seconds"), ref_local.astimezone(timezone.utc).isoformat(timespec="seconds")
    if p == "weekly":
        start = (ref_local - timedelta(days=ref_local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        return start.isoformat(timespec="seconds"), ref_local.astimezone(timezone.utc).isoformat(timespec="seconds")
    if p == "monthly":
        start = ref_local.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        return start.isoformat(timespec="seconds"), ref_local.astimezone(timezone.utc).isoformat(timespec="seconds")
    if p == "custom":
        if not since and not until:
            raise ResearchError("Custom period requires --since and/or --until")
        return (timestamp(since) if since else None, timestamp(until) if until else None)
    raise ResearchError(f"Unsupported report period: {period}")


def _new_bucket() -> dict[str, Any]:
    return {
        "records_count": 0,
        "requests_count": 0,
        "retries_count": 0,
        "provider_measured_records": 0,
        "locally_estimated_records": 0,
        "manual_reported_records": 0,
        "unavailable_token_records": 0,
        "_in": 0,
        "_has_in": False,
        "_uncached_in": 0,
        "_has_uncached_in": False,
        "_out": 0,
        "_has_out": False,
        "_cached": 0,
        "_has_cached": False,
        "_reas": 0,
        "_has_reas": False,
        "_prov_tot": 0,
        "_has_prov_tot": False,
        "_eff_measured_tot": 0,
        "_has_eff_measured_tot": False,
        "_est": 0,
        "_has_est": False,
        "_dur": 0.0,
        "_has_dur": False,
        "_ver_spend": 0.0,
        "_has_ver_spend": False,
        "_unverified_spend_records": 0,
        "_estimation_methods": set(),
    }


def _accumulate_bucket(bucket: dict[str, Any], row: Mapping[str, Any]) -> None:
    bucket["records_count"] += 1
    bucket["requests_count"] += int(row.get("requests_count") or 0)
    bucket["retries_count"] += int(row.get("retries_count") or 0)

    acc = str(row.get("token_accuracy") or "unavailable")
    if acc == "provider_measured":
        bucket["provider_measured_records"] += 1
    elif acc == "locally_estimated":
        bucket["locally_estimated_records"] += 1
        if row.get("estimation_method"):
            bucket["_estimation_methods"].add(str(row["estimation_method"]))
    elif acc == "manual_reported":
        bucket["manual_reported_records"] += 1
    else:
        bucket["unavailable_token_records"] += 1

    if row.get("input_tokens") is not None:
        in_val = int(row["input_tokens"])
        bucket["_in"] += in_val
        bucket["_has_in"] = True
        c_val = int(row["cached_input_tokens"]) if row.get("cached_input_tokens") is not None else 0
        bucket["_uncached_in"] += max(0, in_val - c_val)
        bucket["_has_uncached_in"] = True
    if row.get("output_tokens") is not None:
        bucket["_out"] += int(row["output_tokens"])
        bucket["_has_out"] = True
    if row.get("cached_input_tokens") is not None:
        bucket["_cached"] += int(row["cached_input_tokens"])
        bucket["_has_cached"] = True
    if row.get("reasoning_tokens") is not None:
        bucket["_reas"] += int(row["reasoning_tokens"])
        bucket["_has_reas"] = True
    if row.get("provider_total_tokens") is not None:
        bucket["_prov_tot"] += int(row["provider_total_tokens"])
        bucket["_has_prov_tot"] = True
        bucket["_eff_measured_tot"] += int(row["provider_total_tokens"])
        bucket["_has_eff_measured_tot"] = True
    elif row.get("input_tokens") is not None or row.get("output_tokens") is not None:
        bucket["_eff_measured_tot"] += int(row.get("input_tokens") or 0) + int(row.get("output_tokens") or 0)
        bucket["_has_eff_measured_tot"] = True
    if row.get("estimated_tokens") is not None:
        bucket["_est"] += int(row["estimated_tokens"])
        bucket["_has_est"] = True
    if row.get("duration_seconds") is not None:
        bucket["_dur"] += float(row["duration_seconds"])
        bucket["_has_dur"] = True

    sver = str(row.get("spend_verification") or "unknown")
    if sver in ("verified_zero_subscription", "verified_amount") and row.get("verified_additional_spend_usd") is not None:
        bucket["_ver_spend"] += float(row["verified_additional_spend_usd"])
        bucket["_has_ver_spend"] = True
    else:
        bucket["_unverified_spend_records"] += 1


def _finalize_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
    in_tok = bucket["_in"] if bucket["_has_in"] else None
    out_tok = bucket["_out"] if bucket["_has_out"] else None
    measured_total: int | None = bucket["_eff_measured_tot"] if bucket["_has_eff_measured_tot"] else None

    if bucket["_unverified_spend_records"] > 0:
        spend_status = "unknown"
        ver_spend = None
    elif bucket["_has_ver_spend"]:
        spend_status = "verified_zero_subscription" if bucket["_ver_spend"] == 0.0 else "verified"
        ver_spend = round(bucket["_ver_spend"], 6)
    else:
        spend_status = "unknown"
        ver_spend = None

    return {
        "records_count": bucket["records_count"],
        "requests_count": bucket["requests_count"],
        "retries_count": bucket["retries_count"],
        "input_tokens": in_tok,
        "uncached_input_tokens": bucket["_uncached_in"] if bucket["_has_uncached_in"] else None,
        "output_tokens": out_tok,
        "cached_input_tokens": bucket["_cached"] if bucket["_has_cached"] else None,
        "reasoning_tokens": bucket["_reas"] if bucket["_has_reas"] else None,
        "provider_total_tokens": bucket["_prov_tot"] if bucket["_has_prov_tot"] else None,
        "measured_or_reported_total_tokens": measured_total,
        "locally_estimated_tokens": bucket["_est"] if bucket["_has_est"] else None,
        "duration_seconds": round(bucket["_dur"], 3) if bucket["_has_dur"] else None,
        "verified_additional_spend_usd": ver_spend,
        "spend_status": spend_status,
        "unverified_spend_records": bucket["_unverified_spend_records"],
        "accuracy_breakdown": {
            "provider_measured": bucket["provider_measured_records"],
            "locally_estimated": bucket["locally_estimated_records"],
            "manual_reported": bucket["manual_reported_records"],
            "unavailable": bucket["unavailable_token_records"],
            "estimation_methods": sorted(bucket["_estimation_methods"]),
        },
    }


def _fetch_usage_rows(
    store: Store,
    *,
    since_iso: str | None = None,
    until_iso: str | None = None,
    project: str | None = None,
) -> list[dict[str, Any]]:
    backfill_attempts_to_usage_ledger(store)
    with store.transaction() as db:
        ensure_runtime_schema(db)
        ensure_usage_schema(db)
        clauses: list[str] = []
        params: list[Any] = []
        if since_iso:
            clauses.append("recorded_at >= ?")
            params.append(since_iso)
        if until_iso:
            clauses.append("recorded_at <= ?")
            params.append(until_iso)
        if project:
            clauses.append("project = ?")
            params.append(project)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = db.execute(
            f"SELECT * FROM usage_records {where} ORDER BY recorded_at ASC, rowid ASC",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def usage_summary_report(
    store: Store,
    *,
    period: str = "historical",
    since: str | None = None,
    until: str | None = None,
    project: str | None = None,
    now_dt: datetime | None = None,
    tz: str = "UTC",
) -> dict[str, Any]:
    """Build a comprehensive, accuracy-transparent usage analytics report."""
    tz_label, tz_obj = _resolve_tz(tz)
    since_iso, until_iso = _resolve_period_bounds(period, since=since, until=until, now_dt=now_dt, tz=tz_label)
    rows = _fetch_usage_rows(store, since_iso=since_iso, until_iso=until_iso, project=project)

    overall = _new_bucket()
    by_source_cat: dict[str, dict[str, Any]] = {}
    by_provider_platform: dict[str, dict[str, Any]] = {}
    by_model_reasoning: dict[str, dict[str, Any]] = {}
    by_project: dict[str, dict[str, Any]] = {}
    by_task_role: dict[str, dict[str, Any]] = {}
    by_work_category: dict[str, dict[str, Any]] = {cat: _new_bucket() for cat in VALID_WORK_CATEGORIES}
    daily_trend: dict[str, dict[str, Any]] = {}

    for r in rows:
        _accumulate_bucket(overall, r)

        sc = str(r.get("source_category") or "orchestrator")
        by_source_cat.setdefault(sc, _new_bucket())
        _accumulate_bucket(by_source_cat[sc], r)

        pp = f"{r.get('provider') or 'unknown'}:{r.get('platform') or 'unknown'}"
        by_provider_platform.setdefault(pp, _new_bucket())
        _accumulate_bucket(by_provider_platform[pp], r)

        mod = str(r.get("model") or "unspecified")
        reas = str(r.get("reasoning_level") or "unspecified")
        mr = f"{mod} (reasoning={reas})"
        by_model_reasoning.setdefault(mr, _new_bucket())
        _accumulate_bucket(by_model_reasoning[mr], r)

        proj = str(r.get("project") or "default")
        by_project.setdefault(proj, _new_bucket())
        _accumulate_bucket(by_project[proj], r)

        tk = str(r.get("task") or "unassigned")
        rl = str(r.get("role") or "general")
        tr = f"{tk}:{rl}"
        by_task_role.setdefault(tr, _new_bucket())
        _accumulate_bucket(by_task_role[tr], r)

        wc = str(r.get("work_category") or "general")
        if wc not in by_work_category:
            by_work_category[wc] = _new_bucket()
        _accumulate_bucket(by_work_category[wc], r)

        raw_rec = str(r.get("recorded_at") or "")
        try:
            day_key = datetime.fromisoformat(raw_rec.replace("Z", "+00:00")).astimezone(tz_obj).strftime("%Y-%m-%d") if raw_rec else "unknown"
        except ValueError:
            day_key = raw_rec[:10] or "unknown"
        daily_trend.setdefault(day_key, _new_bucket())
        _accumulate_bucket(daily_trend[day_key], r)

    # Productivity metrics from workspace tasks (distinguishing completed vs independently verified).
    tasks = store.status()
    completed_tasks = sorted(t["id"] for t in tasks if t["status"] in ("review", "approved"))
    verified_tasks = sorted(
        t["id"]
        for t in tasks
        if t["status"] == "approved"
        or (t.get("review_decisions") and all(d == "pass" for d in t["review_decisions"]))
    )
    overall_final = _finalize_bucket(overall)
    measured_tot = overall_final["measured_or_reported_total_tokens"]
    tokens_per_completed = (
        round(measured_tot / len(completed_tasks), 2)
        if (measured_tot is not None and len(completed_tasks) > 0)
        else None
    )
    tokens_per_verified = (
        round(measured_tot / len(verified_tasks), 2)
        if (measured_tot is not None and len(verified_tasks) > 0)
        else None
    )

    capacity = get_provider_capacity(store, now_dt=now_dt)
    reservations = list_active_reservations(store, now_dt=now_dt)
    q_events = list_quota_events(store, since=since_iso, until=until_iso, limit=200)
    exhausted_count = sum(1 for e in q_events if e["event_type"] == "exhausted")
    recovered_count = sum(1 for e in q_events if e["event_type"] == "recovered")
    observed_resets = [
        {"quota_group": e["quota_group"], "observed_reset_at": e["observed_reset_at"], "recorded_at": e["created"]}
        for e in q_events
        if e.get("observed_reset_at")
    ][:25]

    return {
        "period": period,
        "timezone": tz_label,
        "since": since_iso,
        "until": until_iso,
        "project_filter": project,
        "totals": overall_final,
        "by_source_category": {k: _finalize_bucket(v) for k, v in sorted(by_source_cat.items())},
        "by_provider_platform": {k: _finalize_bucket(v) for k, v in sorted(by_provider_platform.items())},
        "by_model_reasoning": {k: _finalize_bucket(v) for k, v in sorted(by_model_reasoning.items())},
        "by_project": {k: _finalize_bucket(v) for k, v in sorted(by_project.items())},
        "by_task_role": {k: _finalize_bucket(v) for k, v in sorted(by_task_role.items())},
        "by_work_category": {k: _finalize_bucket(v) for k, v in sorted(by_work_category.items())},
        "daily_trend": {k: _finalize_bucket(v) for k, v in sorted(daily_trend.items())},
        "productivity": {
            "completed_tasks_count": len(completed_tasks),
            "independently_verified_tasks_count": len(verified_tasks),
            "tokens_per_completed_task": tokens_per_completed,
            "tokens_per_verified_task": tokens_per_verified,
            "difficulty_caveat": DIFFICULTY_CAVEAT,
        },
        "provider_availability": capacity,
        "active_reservations": reservations,
        "quota_events_summary": {
            "total_events": len(q_events),
            "exhaustion_events": exhausted_count,
            "recovery_events": recovered_count,
            "observed_resets": observed_resets,
        },
        "quota_capacity_disclaimer": QUOTA_CAPACITY_DISCLAIMER,
    }


def usage_optimization_report(
    store: Store,
    *,
    period: str = "historical",
    since: str | None = None,
    until: str | None = None,
    now_dt: datetime | None = None,
    tz: str = "UTC",
) -> dict[str, Any]:
    """Analyze budgets, redundant reviews, compaction efficiency, math preservation, and utilization."""
    tz_label, _tz_obj = _resolve_tz(tz)
    since_iso, until_iso = _resolve_period_bounds(period, since=since, until=until, now_dt=now_dt, tz=tz_label)
    rows = _fetch_usage_rows(store, since_iso=since_iso, until_iso=until_iso)
    budget_eval = evaluate_budgets(store, now_dt=now_dt)
    settings_map = get_task_settings_map(store)
    agents = list_agent_configs(store)

    # 1. Redundant review cycles
    redundant_reviews: list[dict[str, Any]] = []
    review_rows_by_task: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if r.get("role") == "review" and r.get("task"):
            review_rows_by_task.setdefault(str(r["task"]), []).append(r)

    for tid, cfg in sorted(settings_map.items()):
        cycles = int(cfg.get("review_cycles") or 0)
        rev_rows = review_rows_by_task.get(tid, [])
        if cycles > 1 or len(rev_rows) > 1:
            b = _new_bucket()
            for rr in rev_rows:
                _accumulate_bucket(b, rr)
            fin = _finalize_bucket(b)
            redundant_reviews.append(
                {
                    "task": tid,
                    "review_cycles": max(cycles, len(rev_rows)),
                    "review_attempts_recorded": len(rev_rows),
                    "measured_tokens": fin["measured_or_reported_total_tokens"],
                    "duration_seconds": fin["duration_seconds"],
                }
            )

    # 2. Context compaction & session reuse efficiency
    compacted_chars: list[int] = []
    uncompacted_chars: list[int] = []
    reused_tokens: list[int] = []
    fresh_tokens: list[int] = []
    for r in rows:
        if r.get("source_category") != "orchestrator":
            continue
        p_chars = r.get("prompt_chars")
        if p_chars is not None and p_chars > 0:
            if r.get("context_compacted"):
                compacted_chars.append(int(p_chars))
            else:
                uncompacted_chars.append(int(p_chars))
        tok = r.get("provider_total_tokens")
        if tok is None and (r.get("input_tokens") is not None or r.get("output_tokens") is not None):
            tok = int(r.get("input_tokens") or 0) + int(r.get("output_tokens") or 0)
        if tok is not None:
            if r.get("session_reused"):
                reused_tokens.append(int(tok))
            else:
                fresh_tokens.append(int(tok))

    compaction_eff = {
        "compacted_attempts": len(compacted_chars),
        "uncompacted_attempts": len(uncompacted_chars),
        "avg_prompt_chars_compacted": round(sum(compacted_chars) / len(compacted_chars), 1) if compacted_chars else None,
        "avg_prompt_chars_uncompacted": round(sum(uncompacted_chars) / len(uncompacted_chars), 1) if uncompacted_chars else None,
        "session_reused_attempts": len(reused_tokens),
        "fresh_session_attempts": len(fresh_tokens),
        "avg_tokens_session_reused": round(sum(reused_tokens) / len(reused_tokens), 1) if reused_tokens else None,
        "avg_tokens_fresh_session": round(sum(fresh_tokens) / len(fresh_tokens), 1) if fresh_tokens else None,
    }

    # 3. Preservation of advanced mathematical reasoning capacity
    scarce_agents = {
        identity(a["name"])
        for a in agents
        if CAPABILITY_ADVANCED_MATH in [c.casefold() for c in a.get("capabilities", [])]
    }
    scarce_math_reqs = 0
    scarce_routine_reqs = 0
    for r in rows:
        ag_raw = r.get("agent")
        if not ag_raw:
            continue
        ag = identity(str(ag_raw))
        if ag not in scarce_agents:
            continue
        reqs = int(r.get("requests_count") or 0)
        if r.get("work_category") == "mathematical_development":
            scarce_math_reqs += reqs
        else:
            scarce_routine_reqs += reqs
    scarce_total = scarce_math_reqs + scarce_routine_reqs
    math_preservation = {
        "scarce_math_agents": sorted(scarce_agents),
        "math_requests": scarce_math_reqs,
        "non_math_requests": scarce_routine_reqs,
        "non_math_share": round(scarce_routine_reqs / scarce_total, 4) if scarce_total > 0 else None,
    }

    # 4. Historical utilization analysis (by UTC hour and day)
    by_hour: dict[str, int] = {}
    by_day: dict[str, int] = {}
    for r in rows:
        ts = str(r.get("recorded_at") or "")
        if len(ts) >= 13:
            hr = ts[11:13]
            by_hour[hr] = by_hour.get(hr, 0) + int(r.get("requests_count") or 0)
        if len(ts) >= 10:
            dy = ts[:10]
            by_day[dy] = by_day.get(dy, 0) + int(r.get("requests_count") or 0)

    q_events = list_quota_events(store, since=since_iso, until=until_iso, limit=500)
    exhaustions_by_qg: dict[str, int] = {}
    for ev in q_events:
        if ev["event_type"] == "exhausted":
            qg = str(ev["quota_group"])
            exhaustions_by_qg[qg] = exhaustions_by_qg.get(qg, 0) + 1

    recommendations: list[str] = []
    if budget_eval["exceeded"]:
        recommendations.append(
            f"{len(budget_eval['exceeded'])} usage budget(s) exceeded; review conservation policies or schedule non-critical tasks after reset."
        )
    if budget_eval["warnings"]:
        recommendations.append(
            f"{len(budget_eval['warnings'])} usage budget(s) crossed warning threshold."
        )
    if redundant_reviews:
        recommendations.append(
            f"{len(redundant_reviews)} task(s) incurred multiple review cycles; tighten acceptance criteria or deterministic prechecks before re-running review."
        )
    if math_preservation["non_math_share"] is not None and math_preservation["non_math_share"] > 0.5 and scarce_routine_reqs >= 3:
        recommendations.append(
            "Over 50% of requests on advanced-math-capable agents went to non-math work; consider enabling --conserve-scarce-capabilities."
        )
    if not recommendations:
        recommendations.append("Usage patterns look balanced; no immediate conservation changes recommended.")

    return {
        "period": period,
        "timezone": tz_label,
        "since": since_iso,
        "until": until_iso,
        "budgets": budget_eval,
        "redundant_review_cycles": redundant_reviews,
        "context_compaction_efficiency": compaction_eff,
        "advanced_math_capacity_preservation": math_preservation,
        "historical_utilization": {
            "requests_by_utc_hour": dict(sorted(by_hour.items())),
            "requests_by_day": dict(sorted(by_day.items())),
            "quota_exhaustions_by_group": dict(sorted(exhaustions_by_qg.items())),
        },
        "recommendations": recommendations,
        "capability_safety_note": "Budgets and conservation policies never silently substitute insufficiently capable agents for complex scientific tasks.",
    }


def export_usage_json(report: Mapping[str, Any], output_path: Path | str) -> Path:
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return dest


CSV_COLUMNS: tuple[str, ...] = (
    "id",
    "recorded_at",
    "source_category",
    "source_name",
    "provider",
    "platform",
    "agent",
    "model",
    "reasoning_level",
    "subscription",
    "quota_group",
    "project",
    "task",
    "role",
    "work_category",
    "input_tokens",
    "output_tokens",
    "cached_input_tokens",
    "reasoning_tokens",
    "provider_total_tokens",
    "estimated_tokens",
    "token_accuracy",
    "estimation_method",
    "requests_count",
    "retries_count",
    "duration_seconds",
    "verified_additional_spend_usd",
    "spend_verification",
    "session_reused",
    "context_compacted",
)


def export_usage_csv(
    store: Store,
    output_path: Path | str,
    *,
    period: str = "historical",
    since: str | None = None,
    until: str | None = None,
    project: str | None = None,
    now_dt: datetime | None = None,
) -> tuple[Path, int]:
    since_iso, until_iso = _resolve_period_bounds(period, since=since, until=until, now_dt=now_dt)
    rows = _fetch_usage_rows(store, since_iso=since_iso, until_iso=until_iso, project=project)
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(CSV_COLUMNS))
        writer.writeheader()
        for r in rows:
            # Missing values remain empty strings in CSV (never fabricated as 0).
            out_row = {col: ("" if r.get(col) is None else r.get(col)) for col in CSV_COLUMNS}
            writer.writerow(out_row)
    return dest, len(rows)


def format_usage_summary(report: Mapping[str, Any]) -> str:
    tot = report["totals"]
    acc = tot["accuracy_breakdown"]
    tok_str = (
        f"in={tot['input_tokens']} out={tot['output_tokens']} cached={tot['cached_input_tokens']} "
        f"reasoning={tot['reasoning_tokens']} total={tot['measured_or_reported_total_tokens']}"
    )
    est_str = f"estimated={tot['locally_estimated_tokens']}" if tot.get("locally_estimated_tokens") is not None else "estimated=none"
    spend_str = (
        f"${tot['verified_additional_spend_usd']:.4f} ({tot['spend_status']})"
        if tot.get("verified_additional_spend_usd") is not None
        else f"unknown ({tot['unverified_spend_records']} unverified record(s))"
    )
    prod = report["productivity"]
    lines = [
        f"Usage Summary (period={report['period']}, since={report.get('since') or '-'}, until={report.get('until') or '-'})",
        f"- Records: {tot['records_count']} | Requests: {tot['requests_count']} | Retries: {tot['retries_count']}",
        f"- Tokens (measured/reported): {tok_str} | {est_str}",
        f"- Accuracy: measured={acc['provider_measured']}, estimated={acc['locally_estimated']}, manual={acc['manual_reported']}, unavailable={acc['unavailable']}",
        f"- Duration (s): {tot['duration_seconds'] if tot['duration_seconds'] is not None else 'unavailable'}",
        f"- Verified additional spend: {spend_str}",
        f"- Productivity: completed={prod['completed_tasks_count']} (tok/task={prod['tokens_per_completed_task']}), verified={prod['independently_verified_tasks_count']} (tok/verified={prod['tokens_per_verified_task']})",
        f"- Quota events: exhausted={report['quota_events_summary']['exhaustion_events']}, recovered={report['quota_events_summary']['recovery_events']}",
        f"- Note: {report['quota_capacity_disclaimer']}",
    ]
    if report.get("by_provider_platform"):
        lines.append("\nBy Provider & Platform:")
        for key, b in report["by_provider_platform"].items():
            lines.append(
                f"  - {key}: reqs={b['requests_count']}, tokens={b['measured_or_reported_total_tokens']}, est={b['locally_estimated_tokens']}, unavail={b['accuracy_breakdown']['unavailable']}"
            )
    if report.get("by_work_category"):
        non_empty = {k: v for k, v in report["by_work_category"].items() if v["records_count"] > 0}
        if non_empty:
            lines.append("\nBy Work Category:")
            for key, b in non_empty.items():
                lines.append(
                    f"  - {key}: reqs={b['requests_count']}, tokens={b['measured_or_reported_total_tokens']}, dur_s={b['duration_seconds']}"
                )
    return "\n".join(lines)


def _fmt_num(val: Any) -> str:
    if val is None:
        return "unavailable"
    if isinstance(val, float):
        return f"{val:,.2f}"
    if isinstance(val, int):
        return f"{val:,}"
    return html.escape(str(val))


def render_usage_dashboard_html(
    summary: Mapping[str, Any],
    optimization: Mapping[str, Any],
) -> str:
    """Render a self-contained, zero-dependency local HTML dashboard."""
    tot = summary["totals"]
    acc = tot["accuracy_breakdown"]
    prod = summary["productivity"]

    # Build inline SVG bar chart for daily trend.
    trend = summary.get("daily_trend", {})
    bars_svg = ""
    if trend:
        days = list(trend.items())[-14:]
        vals = [
            int(b.get("measured_or_reported_total_tokens") or b.get("locally_estimated_tokens") or b.get("requests_count") or 0)
            for _, b in days
        ]
        max_v = max(vals) if any(vals) else 1
        w = max(360, len(days) * 44 + 40)
        parts = [f'<svg viewBox="0 0 {w} 150" width="100%" height="150" role="img" aria-label="Daily usage trend">']
        for i, ((day, _b), val) in enumerate(zip(days, vals)):
            bh = int((val / max_v) * 100) if max_v > 0 else 0
            x = 20 + i * 44
            y = 120 - bh
            parts.append(
                f'<rect x="{x}" y="{y}" width="28" height="{max(2, bh)}" fill="#2563eb" rx="3">'
                f'<title>{html.escape(day)}: {val:,}</title></rect>'
                f'<text x="{x + 14}" y="138" font-size="9" text-anchor="middle" fill="#475569">{html.escape(day[5:])}</text>'
            )
        parts.append("</svg>")
        bars_svg = "".join(parts)
    else:
        bars_svg = "<p class='muted'>No usage records in selected period.</p>"

    def _rows_html(mapping: Mapping[str, Mapping[str, Any]]) -> str:
        out = []
        for k, b in mapping.items():
            if b.get("records_count", 0) == 0:
                continue
            out.append(
                "<tr>"
                f"<td>{html.escape(str(k))}</td>"
                f"<td>{_fmt_num(b.get('requests_count'))}</td>"
                f"<td>{_fmt_num(b.get('uncached_input_tokens'))}</td>"
                f"<td>{_fmt_num(b.get('cached_input_tokens'))}</td>"
                f"<td>{_fmt_num(b.get('output_tokens'))}</td>"
                f"<td>{_fmt_num(b.get('measured_or_reported_total_tokens'))}</td>"
                f"<td>{b['accuracy_breakdown']['provider_measured']}/{b['accuracy_breakdown']['locally_estimated']}/{b['accuracy_breakdown']['unavailable']}</td>"
                "</tr>"
            )
        return "".join(out) or "<tr><td colspan='7' class='muted'>No records</td></tr>"

    cap_rows = []
    for qg, info in sorted(summary.get("provider_availability", {}).items()):
        cap_rows.append(
            "<tr>"
            f"<td>{html.escape(str(qg))}</td>"
            f"<td>{html.escape(str(info.get('status', 'unknown')))}</td>"
            f"<td>{html.escape(str(info.get('unavailable_until') or '-'))}</td>"
            f"<td>{_fmt_num(info.get('recovery_count', 0))}</td>"
            "</tr>"
        )
    cap_html = "".join(cap_rows) or "<tr><td colspan='4' class='muted'>No quota groups tracked</td></tr>"

    recs_html = "".join(
        f"<li>{html.escape(str(rec))}</li>" for rec in optimization.get("recommendations", [])
    )

    spend_display = (
        f"${tot['verified_additional_spend_usd']:.4f} ({html.escape(tot['spend_status'])})"
        if tot.get("verified_additional_spend_usd") is not None
        else "unknown"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI Research Orchestrator — Local Usage Dashboard</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 24px; color: #0f172a; background: #f8fafc; }}
  h1, h2 {{ margin: 0 0 12px 0; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 14px; margin-bottom: 20px; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 14px; box-shadow: 0 1px 2px rgba(0,0,0,0.03); }}
  .kpi {{ font-size: 1.4rem; font-weight: 700; color: #1e293b; }}
  .label {{ font-size: 0.8rem; color: #64748b; text-transform: uppercase; letter-spacing: 0.03em; }}
  .muted {{ color: #64748b; font-size: 0.88rem; }}
  .notice {{ background: #eff6ff; border-left: 4px solid #2563eb; padding: 10px 14px; margin-bottom: 18px; border-radius: 4px; font-size: 0.9rem; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 0.9rem; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #e2e8f0; }}
  th {{ background: #f1f5f9; font-weight: 600; }}
  section {{ margin-bottom: 22px; }}
</style>
</head>
<body>
  <h1>AI Research Orchestrator — Local Usage Analytics</h1>
  <p class="muted">Period: {html.escape(str(summary.get('period')))} | Timezone: {html.escape(str(summary.get('timezone', 'UTC')))} | Local-first report (no external network requests)</p>
  <div class="notice">{html.escape(str(summary.get('quota_capacity_disclaimer', QUOTA_CAPACITY_DISCLAIMER)))}</div>

  <div class="grid">
    <div class="card"><div class="label">Requests</div><div class="kpi">{_fmt_num(tot.get('requests_count'))}</div></div>
    <div class="card"><div class="label">Uncached Input Tokens</div><div class="kpi">{_fmt_num(tot.get('uncached_input_tokens'))}</div></div>
    <div class="card"><div class="label">Cached Input Tokens</div><div class="kpi">{_fmt_num(tot.get('cached_input_tokens'))}</div></div>
    <div class="card"><div class="label">Output Tokens</div><div class="kpi">{_fmt_num(tot.get('output_tokens'))}</div></div>
    <div class="card"><div class="label">Total Measured Tokens</div><div class="kpi">{_fmt_num(tot.get('measured_or_reported_total_tokens'))}</div></div>
    <div class="card"><div class="label">Verified Extra Spend</div><div class="kpi">{spend_display}</div></div>
    <div class="card"><div class="label">Accuracy (M/E/U)</div><div class="kpi">{acc['provider_measured']}/{acc['locally_estimated']}/{acc['unavailable']}</div></div>
  </div>

  <section class="card">
    <h2>Daily Consumption Trend ({html.escape(str(summary.get('timezone', 'UTC')))})</h2>
    {bars_svg}
  </section>

  <section class="card">
    <h2>Provider &amp; Platform Breakdown</h2>
    <table><thead><tr><th>Provider:Platform</th><th>Requests</th><th>Uncached In</th><th>Cached In</th><th>Output</th><th>Total Measured</th><th>Acc (M/E/U)</th></tr></thead>
    <tbody>{_rows_html(summary.get('by_provider_platform', {}))}</tbody></table>
  </section>

  <section class="card">
    <h2>Model &amp; Reasoning Breakdown</h2>
    <table><thead><tr><th>Model (Reasoning)</th><th>Requests</th><th>Uncached In</th><th>Cached In</th><th>Output</th><th>Total Measured</th><th>Acc (M/E/U)</th></tr></thead>
    <tbody>{_rows_html(summary.get('by_model_reasoning', {}))}</tbody></table>
  </section>

  <section class="card">
    <h2>Work Category Breakdown</h2>
    <table><thead><tr><th>Category</th><th>Requests</th><th>Uncached In</th><th>Cached In</th><th>Output</th><th>Total Measured</th><th>Acc (M/E/U)</th></tr></thead>
    <tbody>{_rows_html(summary.get('by_work_category', {}))}</tbody></table>
  </section>

  <section class="card">
    <h2>Project Breakdown</h2>
    <table><thead><tr><th>Project</th><th>Requests</th><th>Uncached In</th><th>Cached In</th><th>Output</th><th>Total Measured</th><th>Acc (M/E/U)</th></tr></thead>
    <tbody>{_rows_html(summary.get('by_project', {}))}</tbody></table>
  </section>

  <section class="card">
    <h2>Provider Availability &amp; Quota Recovery</h2>
    <table><thead><tr><th>Quota Group</th><th>Status</th><th>Unavailable Until</th><th>Recoveries</th></tr></thead>
    <tbody>{cap_html}</tbody></table>
  </section>

  <section class="card">
    <h2>Optimization &amp; Conservation Insights</h2>
    <ul>{recs_html}</ul>
    <p class="muted">{html.escape(str(optimization.get('capability_safety_note', '')))}</p>
    <p class="muted">{html.escape(str(prod.get('difficulty_caveat', DIFFICULTY_CAVEAT)))}</p>
  </section>
</body>
</html>
"""


def write_usage_dashboard(
    store: Store,
    output_path: Path | str,
    *,
    period: str = "historical",
    since: str | None = None,
    until: str | None = None,
    project: str | None = None,
    tz: str = "UTC",
) -> Path:
    summary = usage_summary_report(store, period=period, since=since, until=until, project=project, tz=tz)
    opt = usage_optimization_report(store, period=period, since=since, until=until)
    html_doc = render_usage_dashboard_html(summary, opt)
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(html_doc, encoding="utf-8")
    return dest


def serve_usage_dashboard(
    store: Store,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    period: str = "historical",
    tz: str = "UTC",
) -> None:
    """Serve the local usage dashboard strictly on loopback."""
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ResearchError("Local usage dashboard may only bind to loopback (127.0.0.1 / localhost)")
    tz_label, _ = _resolve_tz(tz)

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            summary = usage_summary_report(store, period=period, tz=tz_label)
            opt = usage_optimization_report(store, period=period)
            if self.path == "/api/summary.json":
                payload = json.dumps({"summary": summary, "optimization": opt}, indent=2).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            body = render_usage_dashboard_html(summary, opt).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = HTTPServer((host, int(port)), _Handler)
    try:
        server.serve_forever()
    finally:
        server.server_close()
