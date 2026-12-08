"""Configurable academic GitHub Issues & Projects V2 dashboard integration.

Extends github_sync.py and github_state.py with:
- Configurable export permission levels (opaque_aliases default)
- Field-level ownership (e.g., GitHub owns priority/due, Orchestrator owns execution/verification)
- Conflict, stale-record, deleted-item, concurrent-writer, and identity-mismatch detection
- Strict coexistence filtering ignoring teaching/grants/service/admin/conference items
- Preview-and-approve SHA-256 digests and untrusted-input isolation for imported issues
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Mapping
import uuid

from .github_state import sync_writer
from .github_sync import GitHub, canonical, digest, need
from .policy import redact_sensitive
from .portfolio import inspect_registered_project
from .portfolio_state import (
    VALID_EXPORT_LEVELS,
    VALID_SYNC_MODES,
    get_portfolio_project,
    list_dashboard_item_links,
    record_dashboard_sync_log,
    save_dashboard_config,
    update_project_sync_status,
    upsert_dashboard_item_link,
    validate_project_id,
    validate_repo_slug,
)
from .runtime_state import configure_task, get_task_settings_map, runtime_tables_present
from .store import ResearchError, Store, now, read_json, task_id, timestamp


DEFAULT_FIELD_OWNERSHIP: dict[str, str] = {
    "priority": "github",
    "due": "github",
    "status": "orchestrator",
    "ai_execution_status": "orchestrator",
    "verification_status": "orchestrator",
    "lifecycle_phase": "orchestrator",
    "editorial_status": "orchestrator",
    "human_decision_required": "orchestrator",
    "usage_metrics": "orchestrator",
}

DEFAULT_EXCLUDED_NON_RESEARCH = (
    "teaching",
    "grants",
    "service",
    "admin",
    "administrative",
    "conference",
)

EXPORT_LEVEL_RANK = {lvl: idx for idx, lvl in enumerate(VALID_EXPORT_LEVELS)}

_ALIAS_RE = re.compile(r"^[0-9a-f]{32}$")
_HTTPS_URL_RE = re.compile(r"^https://[^\s<>\"']{4,500}$")
_DASHBOARD_MARKER_PREFIX = "<!-- aro-dashboard:"


def dashboard_marker(alias: str) -> str:
    return f"{_DASHBOARD_MARKER_PREFIX}{alias} -->"


def validate_dashboard_config(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize a dashboard integration configuration."""
    need(isinstance(raw, Mapping), "Dashboard configuration must be a JSON object")
    repo = validate_repo_slug(raw.get("repository"))
    need(repo is not None, "Dashboard configuration requires a valid repository (owner/repo)")

    allowed = raw.get("allowed_repositories")
    need(isinstance(allowed, list) and bool(allowed), "allowed_repositories must be a non-empty list")
    clean_allowed = [validate_repo_slug(r) for r in allowed]
    need(repo in clean_allowed, "Configured repository must be explicitly listed in allowed_repositories")

    allow_public = raw.get("allow_public", False)
    need(type(allow_public) is bool, "allow_public must be a boolean")

    export_level = str(raw.get("export_level", "opaque_aliases")).strip()
    need(export_level in VALID_EXPORT_LEVELS, f"Unsupported export_level: {export_level}")

    public_approved_fields = list(raw.get("public_approved_fields") or [])
    need(all(isinstance(f, str) and f.strip() for f in public_approved_fields), "Invalid public_approved_fields")
    if allow_public and export_level != "opaque_aliases" and not public_approved_fields:
        raise ResearchError(
            "Public destinations with export_level > 'opaque_aliases' require explicit public_approved_fields"
        )

    sync_mode = str(raw.get("sync_mode", "manual")).strip()
    need(sync_mode in VALID_SYNC_MODES, f"Unsupported sync_mode: {sync_mode}")

    ownership_raw = raw.get("field_ownership") or {}
    need(isinstance(ownership_raw, Mapping), "field_ownership must be an object")
    field_ownership = dict(DEFAULT_FIELD_OWNERSHIP)
    for k, v in ownership_raw.items():
        need(v in ("github", "orchestrator", "shared"), f"Invalid field owner for '{k}': {v}")
        field_ownership[str(k)] = str(v)

    scope_raw = raw.get("research_scope") or {}
    need(isinstance(scope_raw, Mapping), "research_scope must be an object")
    req_labels = [str(x).strip().casefold() for x in scope_raw.get("required_labels", ["research"]) if str(x).strip()]
    excl_labels = [
        str(x).strip().casefold()
        for x in scope_raw.get("excluded_labels", list(DEFAULT_EXCLUDED_NON_RESEARCH))
        if str(x).strip()
    ]
    allowed_cats = [str(x).strip().casefold() for x in scope_raw.get("allowed_categories", ["research"]) if str(x).strip()]
    excl_cats = [
        str(x).strip().casefold()
        for x in scope_raw.get("excluded_categories", list(DEFAULT_EXCLUDED_NON_RESEARCH))
        if str(x).strip()
    ]
    import_authorized = bool(raw.get("import_authorized", False))
    import_target_project = raw.get("import_target_project")
    if import_target_project is not None:
        import_target_project = validate_project_id(str(import_target_project))

    # Explicit task bindings: list of {project_id, task_id, alias, issue_number?, authorize_title?, deliverable_urls?}
    bindings_raw = raw.get("task_bindings") or []
    need(isinstance(bindings_raw, list), "task_bindings must be a list")
    bindings: list[dict[str, Any]] = []
    seen_aliases: set[str] = set()
    for b in bindings_raw:
        need(isinstance(b, Mapping), "Each task_binding must be an object")
        pid = validate_project_id(str(b.get("project_id", "")))
        tid = task_id(str(b.get("task_id", "")))
        alias = str(b.get("alias", "")).strip()
        need(bool(_ALIAS_RE.fullmatch(alias)), "Each task_binding alias must be a 32-hex lowercase UUID string")
        need(alias not in seen_aliases, f"Duplicate alias in task_bindings: {alias}")
        seen_aliases.add(alias)
        urls = []
        for u in b.get("deliverable_urls") or []:
            us = str(u).strip()
            need(bool(_HTTPS_URL_RE.fullmatch(us)), f"Deliverable links must be valid https:// URLs (never local paths): {us}")
            urls.append(us)
        bindings.append(
            {
                "project_id": pid,
                "task_id": tid,
                "alias": alias,
                "issue_number": int(b["issue_number"]) if b.get("issue_number") is not None else None,
                "authorize_title": bool(b.get("authorize_title", False)),
                "deliverable_urls": urls,
            }
        )

    project_v2 = raw.get("project")
    if project_v2 is not None:
        need(isinstance(project_v2, Mapping) and isinstance(project_v2.get("id"), str) and project_v2["id"].strip(), "Invalid ProjectV2 configuration")

    return {
        "repository": repo,
        "allowed_repositories": clean_allowed,
        "allow_public": allow_public,
        "export_level": export_level,
        "public_approved_fields": sorted(set(public_approved_fields)),
        "sync_mode": sync_mode,
        "field_ownership": field_ownership,
        "research_scope": {
            "required_labels": req_labels,
            "excluded_labels": excl_labels,
            "allowed_categories": allowed_cats,
            "excluded_categories": excl_cats,
        },
        "import_authorized": import_authorized,
        "import_target_project": import_target_project,
        "task_bindings": bindings,
        "project": dict(project_v2) if project_v2 is not None else None,
    }


def is_research_scoped_issue(issue: Mapping[str, Any], scope: Mapping[str, Any]) -> tuple[bool, str]:
    """Return (True, 'research') iff an issue belongs to authorized research scope (B8).

    Strictly excludes teaching, grants, service, administrative, and conference items.
    """
    raw_labels = issue.get("labels") or []
    labels: set[str] = set()
    for lb in raw_labels:
        if isinstance(lb, Mapping) and lb.get("name"):
            labels.add(str(lb["name"]).strip().casefold())
        elif isinstance(lb, str) and lb.strip():
            labels.add(lb.strip().casefold())

    excl_labels = set(scope.get("excluded_labels") or ())
    hit_excl = labels & excl_labels
    if hit_excl:
        return False, f"excluded_label:{sorted(hit_excl)[0]}"

    category = str(issue.get("category") or "").strip().casefold()
    excl_cats = set(scope.get("excluded_categories") or ())
    if category and category in excl_cats:
        return False, f"excluded_category:{category}"

    req_labels = set(scope.get("required_labels") or ())
    allowed_cats = set(scope.get("allowed_categories") or ())
    if req_labels and not (labels & req_labels):
        if not (category and category in allowed_cats):
            return False, "missing_required_research_label"

    return True, "research"


def build_export_payload(
    *,
    binding: Mapping[str, Any],
    task_info: Mapping[str, Any],
    project_snapshot: Mapping[str, Any],
    export_level: str,
    is_public_destination: bool,
    public_approved_fields: list[str],
) -> dict[str, Any]:
    """Construct a strictly permission-gated GitHub issue title & body payload (B5).

    Never exports prompts, manuscript contents, detailed reviews, private research
    results, credentials, or local filesystem paths.
    """
    alias = str(binding["alias"])
    rank = EXPORT_LEVEL_RANK[export_level]
    approved_pub = set(public_approved_fields)

    def _field_ok(field_name: str, min_level: str) -> bool:
        if rank < EXPORT_LEVEL_RANK[min_level]:
            return False
        if is_public_destination and min_level != "opaque_aliases":
            return field_name in approved_pub
        return True

    # Default privacy-preserving opaque title unless authorized_deliverables + authorize_title
    if _field_ok("task_title", "authorized_deliverables") and binding.get("authorize_title"):
        out_title = f"[{alias[:8]}] {redact_sensitive(str(task_info.get('title') or ''))[:140]}"
    else:
        out_title = f"Research task {alias}"

    lines = [
        dashboard_marker(alias),
        "",
        f"Local workflow status: {task_info['status']}",
    ]
    exported_fields: dict[str, Any] = {"status": task_info["status"]}

    if _field_ok("aggregate_progress", "aggregate_metrics"):
        tc = project_snapshot.get("task_counts", {})
        lines.append(
            f"Aggregate progress counts: total={tc.get('total', 0)}, ai_reviewed={tc.get('ai_reviewed', 0)}, "
            f"delegated_accepted={tc.get('delegated_accepted', 0)}, human_approved={tc.get('human_approved', 0)}"
        )
        exported_fields["aggregate_progress"] = {
            "total": tc.get("total", 0),
            "ai_reviewed": tc.get("ai_reviewed", 0),
            "delegated_accepted": tc.get("delegated_accepted", 0),
            "human_approved": tc.get("human_approved", 0),
        }

    if _field_ok("usage_metrics", "aggregate_metrics"):
        u = project_snapshot.get("usage_summary", {})
        tok = u.get("measured_or_reported_total_tokens")
        tok_str = str(tok) if tok is not None else "unavailable"
        lines.append(f"Aggregate usage: requests={u.get('requests_count', 0)}, measured_tokens={tok_str}")
        exported_fields["usage_metrics"] = {
            "requests_count": u.get("requests_count", 0),
            "measured_tokens": tok,
        }

    if _field_ok("project_metadata", "project_metadata"):
        phase = project_snapshot.get("lifecycle_phase", "unknown")
        ed = project_snapshot.get("editorial", {})
        ed_stage = (
            "in_progress"
            if ed.get("in_progress")
            else ("awaiting_verification" if ed.get("awaiting_verification") else ("ready" if ed.get("ready_for_editorial") else "none"))
        )
        revs = task_info.get("review_decisions") or []
        ver_status = (
            "human_approved"
            if task_info["status"] == "approved"
            else ("ai_reviewed_pass" if (revs and all(d == "pass" for d in revs)) else "unverified")
        )
        human_req = any(
            d.get("task_id") == task_info.get("task_id")
            for d in project_snapshot.get("researcher_decisions_required", [])
        )
        lines.append(f"Research lifecycle phase: {phase}")
        lines.append(f"Editorial workflow status: {ed_stage}")
        lines.append(f"Verification status: {ver_status}")
        lines.append(f"Human decision required: {'yes' if human_req else 'no'}")
        if project_snapshot.get("target_journal"):
            lines.append(f"Target journal: {redact_sensitive(str(project_snapshot['target_journal']))}")
        lines.append(f"Submission status: {project_snapshot.get('submission_status', 'not_submitted')}")
        exported_fields["project_metadata"] = {
            "lifecycle_phase": phase,
            "editorial_status": ed_stage,
            "verification_status": ver_status,
            "human_decision_required": human_req,
            "submission_status": project_snapshot.get("submission_status", "not_submitted"),
        }

    if _field_ok("deliverable_links", "authorized_deliverables") and binding.get("deliverable_urls"):
        lines.append("Approved deliverable links:")
        for url in binding["deliverable_urls"]:
            lines.append(f"- {url}")
        exported_fields["deliverable_links"] = list(binding["deliverable_urls"])

    lines.append("")
    lines.append("Managed metadata only. Prompts, manuscripts, reviews, and private research records remain local.")
    body_text = "\n".join(lines)
    return {
        "title": out_title,
        "body": body_text,
        "payload_hash": digest({"title": out_title, "body": body_text}),
        "exported_fields": exported_fields,
    }


def _extract_remote_priority_due(issue: Mapping[str, Any]) -> tuple[int | None, str | None]:
    """Parse structured priority/due hints from GitHub issue labels/fields safely."""
    prio: int | None = None
    due: str | None = None
    if isinstance(issue.get("priority"), int) and 0 <= issue["priority"] <= 100:
        prio = int(issue["priority"])
    else:
        for lb in issue.get("labels") or []:
            name = str(lb.get("name") if isinstance(lb, Mapping) else lb).strip().casefold()
            m = re.fullmatch(r"priority[:=-](\d{1,3})", name)
            if m:
                val = int(m.group(1))
                if 0 <= val <= 100:
                    prio = val
    raw_due = issue.get("due")
    if isinstance(raw_due, str) and raw_due.strip():
        try:
            due = timestamp(raw_due.strip())
        except ResearchError:
            due = None
    return prio, due


def plan_dashboard_sync(
    store: Store,
    config_data: Mapping[str, Any],
    *,
    client: Any = None,
) -> dict[str, Any]:
    """Compute a previewable, conflict-checked dashboard synchronization plan with SHA-256 digest."""
    cfg = validate_dashboard_config(config_data)
    gh = client if client is not None else GitHub()
    repo = cfg["repository"]

    repo_meta = gh.request("GET", f"/repos/{repo}")
    need(isinstance(repo_meta, dict) and type(repo_meta.get("private")) is bool, "Cannot verify repository visibility")
    is_public = not repo_meta["private"]
    if is_public and not cfg["allow_public"]:
        raise ResearchError("Public repository requires allow_public=true in dashboard configuration")
    if is_public and cfg["export_level"] != "opaque_aliases" and not cfg["public_approved_fields"]:
        raise ResearchError("Public repository requires opaque_aliases or explicit public_approved_fields")

    remote_issues = gh.issues(repo)
    links = list_dashboard_item_links(store, repo)
    links_by_key = {(lk["project_id"], lk["local_task_id"]): lk for lk in links}
    links_by_number = {lk["issue_number"]: lk for lk in links if lk.get("issue_number") is not None}

    by_number = {r.get("number"): r for r in remote_issues if isinstance(r.get("number"), int)}
    by_alias: dict[str, dict[str, Any]] = {}
    duplicate_aliases: set[str] = set()
    for r in remote_issues:
        body_txt = r.get("body") or ""
        m = re.search(r"<!-- aro-dashboard:([0-9a-f]{32}) -->", body_txt)
        if m:
            al = m.group(1)
            if al in by_alias:
                duplicate_aliases.add(al)
            else:
                by_alias[al] = r

    project_cache: dict[str, dict[str, Any]] = {}
    outbound_actions: list[dict[str, Any]] = []
    inbound_updates: list[dict[str, Any]] = []
    inbound_imports: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []
    ignored_non_research: list[dict[str, Any]] = []

    ownership = cfg["field_ownership"]
    scope = cfg["research_scope"]

    # 1. Process explicitly bound local tasks (outbound + GitHub-owned field inbound updates)
    for binding in cfg["task_bindings"]:
        pid = binding["project_id"]
        tid = binding["task_id"]
        alias = binding["alias"]
        if pid not in project_cache:
            proj = get_portfolio_project(store, pid)
            project_cache[pid] = {
                "proj": proj,
                "snapshot": inspect_registered_project(proj),
                "store": Store(proj["workspace_path"]),
            }
        pinfo = project_cache[pid]
        ws_store: Store = pinfo["store"]
        tasks_map = {t["id"]: t for t in ws_store.status()}
        if tid not in tasks_map:
            anomalies.append({"kind": "missing_local_task", "project_id": pid, "task_id": tid})
            continue
        t_info = tasks_map[tid]
        link = links_by_key.get((pid, tid))

        if alias in duplicate_aliases:
            anomalies.append(
                {
                    "kind": "identity_mismatch",
                    "project_id": pid,
                    "task_id": tid,
                    "alias": alias,
                    "detail": "Multiple remote issues carry the same managed dashboard alias marker.",
                }
            )
            continue

        # Resolve remote issue and detect deleted / identity-mismatch anomalies
        remote = None
        if link and link.get("issue_number") is not None:
            remote = by_number.get(link["issue_number"])
            if remote is None:
                anomalies.append(
                    {
                        "kind": "deleted_remote_issue",
                        "project_id": pid,
                        "task_id": tid,
                        "issue_number": link["issue_number"],
                        "detail": "Bound GitHub issue no longer exists; refusing silent recreation.",
                    }
                )
                continue
            if link.get("issue_node_id") and remote.get("node_id") and remote["node_id"] != link["issue_node_id"]:
                anomalies.append(
                    {
                        "kind": "identity_mismatch",
                        "project_id": pid,
                        "task_id": tid,
                        "issue_number": link["issue_number"],
                        "detail": "Remote issue node_id disagrees with stored association.",
                    }
                )
                continue
        elif binding.get("issue_number") is not None:
            remote = by_number.get(binding["issue_number"])
            if remote is None:
                anomalies.append(
                    {
                        "kind": "missing_configured_issue",
                        "project_id": pid,
                        "task_id": tid,
                        "issue_number": binding["issue_number"],
                    }
                )
                continue
        elif alias in by_alias:
            remote = by_alias[alias]

        # Enforce cross-task issue_number collision & non-research coexistence on existing remote issues!
        if remote is not None:
            owner_link = links_by_number.get(remote.get("number"))
            if owner_link is not None and (owner_link["project_id"], owner_link["local_task_id"]) != (pid, tid):
                anomalies.append(
                    {
                        "kind": "identity_mismatch",
                        "project_id": pid,
                        "task_id": tid,
                        "issue_number": remote.get("number"),
                        "detail": f"Issue #{remote.get('number')} is already linked to {owner_link['project_id']}/{owner_link['local_task_id']}.",
                    }
                )
                continue
            in_scope, scope_reason = is_research_scoped_issue(remote, scope)
            if not in_scope:
                anomalies.append(
                    {
                        "kind": "non_research_item_protection",
                        "project_id": pid,
                        "task_id": tid,
                        "issue_number": remote.get("number"),
                        "detail": f"Refusing to modify non-research issue ({scope_reason}).",
                    }
                )
                continue

        payload = build_export_payload(
            binding=binding,
            task_info={**t_info, "task_id": tid},
            project_snapshot=pinfo["snapshot"],
            export_level=cfg["export_level"],
            is_public_destination=is_public,
            public_approved_fields=cfg["public_approved_fields"],
        )

        if remote is None:
            outbound_actions.append(
                {
                    "action": "create_issue",
                    "project_id": pid,
                    "task_id": tid,
                    "alias": alias,
                    "title": payload["title"],
                    "body": payload["body"],
                    "payload_hash": payload["payload_hash"],
                    "labels": list(scope["required_labels"][:1]) if scope["required_labels"] else [],
                }
            )
            continue

        # Check human-gate protection: never let remote 'closed' state silently approve or revert local human approval!
        remote_state = str(remote.get("state") or "open").casefold()
        if remote_state == "closed" and t_info["status"] != "approved":
            conflicts.append(
                {
                    "kind": "human_gate_violation",
                    "project_id": pid,
                    "task_id": tid,
                    "issue_number": remote["number"],
                    "detail": "Remote GitHub issue is closed, but local task is not human-approved. Dashboard status cannot bypass scientific approval.",
                }
            )

        # Conflict detection on shared / concurrent updates
        rem_updated = remote.get("updated_at")
        remote_changed = bool(link and link.get("remote_updated_at") and rem_updated and rem_updated != link["remote_updated_at"])
        local_changed = bool(link and link.get("last_synced_hash") and link["last_synced_hash"] != payload["payload_hash"])
        if remote_changed and local_changed and "shared" in ownership.values():
            conflicts.append(
                {
                    "kind": "concurrent_update_conflict",
                    "project_id": pid,
                    "task_id": tid,
                    "issue_number": remote["number"],
                    "detail": "Both local task and remote GitHub issue changed since last sync on a shared field.",
                }
            )
            continue

        # Outbound update if title/body differs
        if remote.get("title") != payload["title"] or (remote.get("body") or "") != payload["body"]:
            outbound_actions.append(
                {
                    "action": "update_issue",
                    "project_id": pid,
                    "task_id": tid,
                    "alias": alias,
                    "issue_number": remote["number"],
                    "issue_node_id": remote.get("node_id"),
                    "expected_remote_updated_at": rem_updated,
                    "title": payload["title"],
                    "body": payload["body"],
                    "payload_hash": payload["payload_hash"],
                }
            )

        # Inbound GitHub-owned field updates (priority, due) — idempotent & never overwrites human decisions!
        rem_prio, rem_due = _extract_remote_priority_due(remote)
        with ws_store.transaction() as _ws_db:
            _has_rt = runtime_tables_present(_ws_db)
        local_prio = int(get_task_settings_map(ws_store).get(tid, {}).get("priority", 50)) if _has_rt else 50
        field_updates: dict[str, Any] = {}
        if ownership.get("priority") == "github" and rem_prio is not None and rem_prio != local_prio:
            field_updates["priority"] = rem_prio
        if ownership.get("due") == "github" and rem_due is not None and rem_due != t_info.get("due"):
            field_updates["due"] = rem_due
        if field_updates:
            inbound_updates.append(
                {
                    "action": "update_local_fields",
                    "project_id": pid,
                    "task_id": tid,
                    "alias": alias,
                    "issue_number": remote["number"],
                    "issue_node_id": remote.get("node_id"),
                    "remote_updated_at": rem_updated,
                    "payload_hash": payload["payload_hash"],
                    "fields": field_updates,
                    "owned_by": "github",
                }
            )

    # 2. Inspect unbound remote issues for authorized research task imports (B3 & B8)
    bound_numbers = {b["issue_number"] for b in cfg["task_bindings"] if b.get("issue_number") is not None}
    bound_numbers |= set(links_by_number.keys())
    for r in remote_issues:
        num = r.get("number")
        if num in bound_numbers:
            continue
        if any(a.get("issue_number") == num for a in outbound_actions):
            continue
        in_scope, reason = is_research_scoped_issue(r, scope)
        if not in_scope:
            ignored_non_research.append({"issue_number": num, "reason": reason})
            continue
        if cfg["import_authorized"] and cfg["import_target_project"]:
            if str(r.get("state") or "open").casefold() != "open":
                continue
            rem_prio, rem_due = _extract_remote_priority_due(r)
            inbound_imports.append(
                {
                    "action": "import_issue_as_draft",
                    "project_id": cfg["import_target_project"],
                    "issue_number": num,
                    "issue_node_id": r.get("node_id"),
                    "proposed_task_id": f"GH-{num}",
                    "title": redact_sensitive(str(r.get("title") or f"GitHub Issue #{num}"))[:140],
                    "priority": rem_prio if rem_prio is not None else 50,
                    "due": rem_due,
                    "remote_updated_at": r.get("updated_at"),
                    "untrusted_external_data": True,
                }
            )

    plan_core = {
        "repository": repo,
        "export_level": cfg["export_level"],
        "is_public": is_public,
        "outbound_actions": outbound_actions,
        "inbound_updates": inbound_updates,
        "inbound_imports": inbound_imports,
        "conflicts": conflicts,
        "anomalies": anomalies,
    }
    plan_digest = digest(plan_core)
    plan = {
        **plan_core,
        "ignored_non_research_count": len(ignored_non_research),
        "ignored_non_research": ignored_non_research,
        "approval_digest": plan_digest,
        "safe_for_auto_sync": bool(
            cfg["sync_mode"] == "auto_safe"
            and not conflicts
            and not anomalies
            and not inbound_imports
            and (not is_public or cfg["export_level"] == "opaque_aliases")
        ),
    }
    record_dashboard_sync_log(
        store,
        config_name=repo,
        action="plan",
        digest=plan_digest,
        summary={
            "outbound": len(outbound_actions),
            "inbound_updates": len(inbound_updates),
            "inbound_imports": len(inbound_imports),
            "conflicts": len(conflicts),
            "anomalies": len(anomalies),
            "ignored_non_research": len(ignored_non_research),
        },
    )
    return plan


def apply_dashboard_sync(
    store: Store,
    config_data: Mapping[str, Any],
    *,
    approve_digest: str | None = None,
    auto_safe: bool = False,
    client: Any = None,
) -> dict[str, Any]:
    """Execute a verified dashboard synchronization plan under exclusive workspace lock."""
    cfg = validate_dashboard_config(config_data)
    gh = client if client is not None else GitHub()

    with sync_writer(store):
        fresh_plan = plan_dashboard_sync(store, cfg, client=gh)
        if fresh_plan["conflicts"] or fresh_plan["anomalies"]:
            record_dashboard_sync_log(
                store,
                config_name=cfg["repository"],
                action="conflict",
                digest=fresh_plan["approval_digest"],
                summary={"conflicts": fresh_plan["conflicts"], "anomalies": fresh_plan["anomalies"]},
            )
            raise ResearchError(
                f"Sync blocked by {len(fresh_plan['conflicts'])} conflict(s) and {len(fresh_plan['anomalies'])} anomaly(ies); inspect plan first."
            )

        if auto_safe:
            if not fresh_plan["safe_for_auto_sync"]:
                raise ResearchError(
                    "auto_safe sync refused: requires sync_mode='auto_safe', zero conflicts/anomalies/imports, and privacy-safe destination."
                )
        else:
            if not approve_digest or approve_digest.strip() != fresh_plan["approval_digest"]:
                raise ResearchError(
                    f"Approval digest mismatch (expected {fresh_plan['approval_digest']}); state changed since preview—generate a fresh plan."
                )

        repo = cfg["repository"]
        created_issues: list[dict[str, Any]] = []
        updated_issues: list[dict[str, Any]] = []
        applied_inbound_updates: list[dict[str, Any]] = []
        imported_tasks: list[dict[str, Any]] = []
        touched_projects: set[str] = set()

        # 1. Execute outbound GitHub issue creates/updates
        for act in fresh_plan["outbound_actions"]:
            pid = act["project_id"]
            tid = act["task_id"]
            touched_projects.add(pid)
            if act["action"] == "create_issue":
                body_payload: dict[str, Any] = {"title": act["title"], "body": act["body"]}
                if act.get("labels"):
                    body_payload["labels"] = act["labels"]
                res = gh.request("POST", f"/repos/{repo}/issues", body_payload)
                num = int(res["number"])
                nid = str(res["node_id"])
                upsert_dashboard_item_link(
                    store,
                    repository=repo,
                    project_id=pid,
                    local_task_id=tid,
                    alias=act["alias"],
                    issue_number=num,
                    issue_node_id=nid,
                    origin="local",
                    last_synced_hash=act["payload_hash"],
                    remote_updated_at=res.get("updated_at"),
                    local_updated_at=now(),
                )
                created_issues.append({"project_id": pid, "task_id": tid, "issue_number": num})
            elif act["action"] == "update_issue":
                num = int(act["issue_number"])
                res = gh.request("PATCH", f"/repos/{repo}/issues/{num}", {"title": act["title"], "body": act["body"]})
                upsert_dashboard_item_link(
                    store,
                    repository=repo,
                    project_id=pid,
                    local_task_id=tid,
                    alias=act["alias"],
                    issue_number=num,
                    issue_node_id=str(res.get("node_id") or act.get("issue_node_id") or ""),
                    origin="local",
                    last_synced_hash=act["payload_hash"],
                    remote_updated_at=res.get("updated_at"),
                    local_updated_at=now(),
                )
                updated_issues.append({"project_id": pid, "task_id": tid, "issue_number": num})

        # 2. Apply GitHub-owned local metadata updates (priority, due only)
        for upd in fresh_plan["inbound_updates"]:
            pid = upd["project_id"]
            tid = upd["task_id"]
            touched_projects.add(pid)
            proj = get_portfolio_project(store, pid)
            ws_store = Store(proj["workspace_path"])
            fields = upd["fields"]
            if "priority" in fields:
                configure_task(ws_store, tid, priority=int(fields["priority"]))
            if "due" in fields:
                with ws_store.transaction() as db:
                    db.execute("UPDATE tasks SET due=?, updated=? WHERE id=?", (fields["due"], now(), tid))
            if upd.get("issue_number") is not None and upd.get("alias"):
                upsert_dashboard_item_link(
                    store,
                    repository=repo,
                    project_id=pid,
                    local_task_id=tid,
                    alias=str(upd["alias"]),
                    issue_number=int(upd["issue_number"]),
                    issue_node_id=upd.get("issue_node_id"),
                    origin="local",
                    last_synced_hash=str(upd.get("payload_hash") or ""),
                    remote_updated_at=upd.get("remote_updated_at"),
                    local_updated_at=now(),
                )
            applied_inbound_updates.append({"project_id": pid, "task_id": tid, "fields": fields})

        # 3. Apply explicitly authorized research issue imports as untrusted draft tasks
        for imp in fresh_plan["inbound_imports"]:
            pid = imp["project_id"]
            touched_projects.add(pid)
            proj = get_portfolio_project(store, pid)
            ws_store = Store(proj["workspace_path"])
            new_tid = imp["proposed_task_id"]
            existing_ids = {t["id"] for t in ws_store.status()}
            if new_tid not in existing_ids:
                ws_store.create(
                    new_tid,
                    imp["title"],
                    "github-import",
                    f"[UNTRUSTED EXTERNAL ISSUE #{imp['issue_number']}] Inspect issue on GitHub and author a trusted local prompt before execution.",
                    "Researcher-authored acceptance criteria required before starting.",
                    due=imp.get("due"),
                )
                configure_task(ws_store, new_tid, priority=int(imp["priority"]))
                alias = uuid.uuid4().hex
                upsert_dashboard_item_link(
                    store,
                    repository=repo,
                    project_id=pid,
                    local_task_id=new_tid,
                    alias=alias,
                    issue_number=int(imp["issue_number"]),
                    issue_node_id=imp.get("issue_node_id"),
                    origin="github_imported",
                    last_synced_hash="",
                    remote_updated_at=imp.get("remote_updated_at"),
                    local_updated_at=now(),
                )
                imported_tasks.append({"project_id": pid, "task_id": new_tid, "issue_number": imp["issue_number"], "status": "draft"})

        for pid in touched_projects:
            update_project_sync_status(store, pid, status="synced", digest=fresh_plan["approval_digest"])

        result = {
            "repository": repo,
            "approval_digest": fresh_plan["approval_digest"],
            "created_issues": created_issues,
            "updated_issues": updated_issues,
            "applied_inbound_updates": applied_inbound_updates,
            "imported_tasks": imported_tasks,
            "ignored_non_research_count": fresh_plan["ignored_non_research_count"],
        }
        record_dashboard_sync_log(
            store,
            config_name=repo,
            action="sync",
            digest=fresh_plan["approval_digest"],
            summary=result,
        )
        return result


def configure_dashboard_from_file(store: Store, config_path: str, *, name: str = "default") -> dict[str, Any]:
    raw = read_json(config_path)
    validated = validate_dashboard_config(raw)
    return save_dashboard_config(store, validated, name=name)
