"""Configurable academic GitHub Issues & Projects V2 dashboard integration.

Extends github_sync.py and github_state.py with:
- Genuine GitHub Projects V2 support: schema inspection, existing board membership
  preservation, and bidirectional custom field sync (single-select, text, number, date)
- Non-destructive issue description splicing (preserves existing human-written issue
  descriptions and titles) and optional project-fields-only mode
- Configurable export permission levels (opaque_aliases default)
- Field-level ownership (e.g., GitHub owns priority/due, Orchestrator owns execution/verification)
- Conflict, stale-record, deleted-item, archived-item, concurrent-writer, and identity-mismatch detection
- Strict coexistence filtering ignoring teaching/grants/service/admin/conference items
- Preview-and-approve SHA-256 digests and untrusted-input isolation for imported issues
"""
from __future__ import annotations

import re
from typing import Any, Mapping
import uuid

from .github_state import sync_writer
from .github_sync import GitHub, digest, need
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
_ANY_MARKER_RE = re.compile(r"<!-- aro-dashboard:([0-9a-f]{32})(?::start)? -->")
_PRIORITY_LABEL_MAP = {"urgent": 95, "critical": 95, "high": 80, "medium": 50, "normal": 50, "low": 20}


def dashboard_marker(alias: str) -> str:
    return f"{_DASHBOARD_MARKER_PREFIX}{alias} -->"


def managed_block_start(alias: str) -> str:
    return f"{_DASHBOARD_MARKER_PREFIX}{alias}:start -->"


def managed_block_end(alias: str) -> str:
    return f"{_DASHBOARD_MARKER_PREFIX}{alias}:end -->"


def splice_managed_block(existing_body: str | None, alias: str, managed_block: str) -> str:
    """Update ONLY the delimited managed block, preserving all human-written issue description text."""
    current = existing_body or ""
    start_tok = managed_block_start(alias)
    end_tok = managed_block_end(alias)
    s_idx = current.find(start_tok)
    e_idx = current.find(end_tok, s_idx + len(start_tok)) if s_idx != -1 else -1
    if s_idx != -1 and e_idx == -1:
        raise ResearchError(f"Malformed managed dashboard block for alias {alias}: missing closing marker")
    if s_idx == -1 and end_tok in current:
        raise ResearchError(f"Malformed managed dashboard block for alias {alias}: orphaned closing marker")
    if s_idx != -1 and e_idx != -1:
        before = current[:s_idx]
        after = current[e_idx + len(end_tok):]
        return before + managed_block + after

    # Legacy Orchestrator-only body created before delimited blocks: replace only if no trailing human notes.
    stripped = current.strip()
    if not stripped:
        return managed_block
    if stripped.startswith(dashboard_marker(alias)) and stripped.endswith("remain local."):
        return managed_block

    # Pre-existing human-written description: preserve verbatim and append delimited managed block.
    return current.rstrip() + "\n\n" + managed_block


def _validate_project_config(project_v2: Mapping[str, Any]) -> dict[str, Any]:
    need(isinstance(project_v2, Mapping), "Invalid ProjectV2 configuration")
    pid = project_v2.get("id")
    need(isinstance(pid, str) and bool(pid.strip()), "ProjectV2 config requires a non-empty 'id'")
    cat_field = str(project_v2.get("category_field") or "").strip() or None
    status_field = str(project_v2.get("status_field") or "").strip() or None
    status_options_raw = project_v2.get("status_options") or {}
    need(isinstance(status_options_raw, Mapping), "project.status_options must be an object")
    status_options = {str(k): str(v) for k, v in status_options_raw.items() if str(v).strip()}

    fields_raw = project_v2.get("fields") or {}
    need(isinstance(fields_raw, Mapping), "project.fields must be an object")
    clean_fields: dict[str, dict[str, str]] = {}
    for logical_key, spec in fields_raw.items():
        if isinstance(spec, str) and spec.strip():
            clean_fields[str(logical_key)] = {"name": spec.strip(), "type": "auto"}
        elif isinstance(spec, Mapping) and str(spec.get("name") or "").strip():
            ftype = str(spec.get("type") or "auto").strip().casefold()
            need(ftype in ("auto", "text", "number", "date", "single_select"), f"Unsupported field type for '{logical_key}': {ftype}")
            clean_fields[str(logical_key)] = {"name": str(spec["name"]).strip(), "type": ftype}
        else:
            raise ResearchError(f"Invalid ProjectV2 field mapping for '{logical_key}'")

    return {
        "id": pid.strip(),
        "category_field": cat_field,
        "status_field": status_field,
        "status_options": status_options,
        "fields": clean_fields,
    }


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
    need(type(allow_public) is bool, "allow_public must be boolean")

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

    project_fields_only = bool(raw.get("project_fields_only", False))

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
                "manage_issue_title": bool(b.get("manage_issue_title", False)),
                "project_fields_only": bool(b.get("project_fields_only", project_fields_only)),
                "deliverable_urls": urls,
            }
        )

    project_v2 = _validate_project_config(raw["project"]) if raw.get("project") is not None else None

    return {
        "repository": repo,
        "allowed_repositories": clean_allowed,
        "allow_public": allow_public,
        "export_level": export_level,
        "public_approved_fields": sorted(set(public_approved_fields)),
        "sync_mode": sync_mode,
        "project_fields_only": project_fields_only,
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
        "project": project_v2,
    }


def _extract_project_category(project_item: Mapping[str, Any] | None, category_field: str | None) -> str:
    if not project_item or not category_field:
        return ""
    val = (project_item.get("fields") or {}).get(category_field)
    if isinstance(val, Mapping):
        return str(val.get("name") or "").strip().casefold()
    if isinstance(val, str):
        return val.strip().casefold()
    return ""


def is_research_scoped_issue(
    issue: Mapping[str, Any],
    scope: Mapping[str, Any],
    *,
    project_category: str = "",
) -> tuple[bool, str]:
    """Return (True, 'research') iff an issue/project item belongs to authorized research scope (B8).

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

    category = (project_category or str(issue.get("category") or "")).strip().casefold()
    excl_cats = set(scope.get("excluded_categories") or ())
    if category and category in excl_cats:
        return False, f"excluded_category:{category}"

    req_labels = set(scope.get("required_labels") or ())
    allowed_cats = set(scope.get("allowed_categories") or ())
    if req_labels and not (labels & req_labels):
        if not (category and category in allowed_cats):
            return False, "missing_required_research_label"

    return True, "research"


def _field_permitted(
    field_name: str,
    min_level: str,
    export_level: str,
    is_public_destination: bool,
    public_approved_fields: list[str],
) -> bool:
    if EXPORT_LEVEL_RANK[export_level] < EXPORT_LEVEL_RANK[min_level]:
        return False
    if is_public_destination and min_level != "opaque_aliases":
        return field_name in set(public_approved_fields)
    return True


def _compute_structured_status_fields(
    task_info: Mapping[str, Any],
    project_snapshot: Mapping[str, Any],
) -> dict[str, Any]:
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
    u = project_snapshot.get("usage_summary", {})
    return {
        "status": str(task_info["status"]),
        "ai_execution_status": str(task_info["status"]),
        "lifecycle_phase": str(project_snapshot.get("lifecycle_phase", "unknown")),
        "editorial_status": ed_stage,
        "verification_status": ver_status,
        "human_decision_required": "yes" if human_req else "no",
        "usage_requests": int(u.get("requests_count") or 0),
        "usage_tokens": u.get("measured_or_reported_total_tokens"),
    }


def build_export_payload(
    *,
    binding: Mapping[str, Any],
    task_info: Mapping[str, Any],
    project_snapshot: Mapping[str, Any],
    export_level: str,
    is_public_destination: bool,
    public_approved_fields: list[str],
) -> dict[str, Any]:
    """Construct a strictly permission-gated, delimited managed metadata block (B5).

    Never exports prompts, manuscript contents, detailed reviews, private research
    results, credentials, or local filesystem paths.
    """
    alias = str(binding["alias"])

    def _ok(field_name: str, min_level: str) -> bool:
        return _field_permitted(field_name, min_level, export_level, is_public_destination, public_approved_fields)

    if _ok("task_title", "authorized_deliverables") and binding.get("authorize_title"):
        out_title = f"[{alias[:8]}] {redact_sensitive(str(task_info.get('title') or ''))[:140]}"
    else:
        out_title = f"Research task {alias}"

    struct = _compute_structured_status_fields(task_info, project_snapshot)
    lines = [
        managed_block_start(alias),
        f"Local workflow status: {struct['status']}",
    ]
    exported_fields: dict[str, Any] = {"status": struct["status"]}

    if _ok("aggregate_progress", "aggregate_metrics"):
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

    if _ok("usage_metrics", "aggregate_metrics"):
        tok = struct["usage_tokens"]
        tok_str = str(tok) if tok is not None else "unavailable"
        lines.append(f"Aggregate usage: requests={struct['usage_requests']}, measured_tokens={tok_str}")
        exported_fields["usage_metrics"] = {
            "requests_count": struct["usage_requests"],
            "measured_tokens": tok,
        }

    if _ok("project_metadata", "project_metadata"):
        lines.append(f"Research lifecycle phase: {struct['lifecycle_phase']}")
        lines.append(f"Editorial workflow status: {struct['editorial_status']}")
        lines.append(f"Verification status: {struct['verification_status']}")
        lines.append(f"Human decision required: {struct['human_decision_required']}")
        if project_snapshot.get("target_journal"):
            lines.append(f"Target journal: {redact_sensitive(str(project_snapshot['target_journal']))}")
        lines.append(f"Submission status: {project_snapshot.get('submission_status', 'not_submitted')}")
        exported_fields["project_metadata"] = {
            "lifecycle_phase": struct["lifecycle_phase"],
            "editorial_status": struct["editorial_status"],
            "verification_status": struct["verification_status"],
            "human_decision_required": struct["human_decision_required"] == "yes",
            "submission_status": project_snapshot.get("submission_status", "not_submitted"),
        }

    if _ok("deliverable_links", "authorized_deliverables") and binding.get("deliverable_urls"):
        lines.append("Approved deliverable links:")
        for url in binding["deliverable_urls"]:
            lines.append(f"- {url}")
        exported_fields["deliverable_links"] = list(binding["deliverable_urls"])

    lines.append("Managed metadata only. Prompts, manuscripts, reviews, and private research records remain local.")
    lines.append(managed_block_end(alias))
    managed_block = "\n".join(lines)
    return {
        "title": out_title,
        "body": managed_block,
        "managed_block": managed_block,
        "structured": struct,
        "payload_hash": digest({"title": out_title, "managed_block": managed_block}),
        "exported_fields": exported_fields,
    }


def _extract_remote_priority_due(
    issue: Mapping[str, Any],
    *,
    project_item: Mapping[str, Any] | None = None,
    project_cfg: Mapping[str, Any] | None = None,
) -> tuple[int | None, str | None]:
    """Read GitHub-owned priority and due date from ProjectV2 custom fields first, then issue labels."""
    prio: int | None = None
    due: str | None = None

    # 1. ProjectV2 custom fields take precedence when present.
    if project_item and project_cfg:
        fvals = project_item.get("fields") or {}
        fmap = project_cfg.get("fields") or {}
        if "priority" in fmap:
            p_raw = fvals.get(fmap["priority"]["name"])
            if isinstance(p_raw, (int, float)) and not isinstance(p_raw, bool) and 0 <= int(p_raw) <= 100:
                prio = int(p_raw)
            elif isinstance(p_raw, Mapping) and p_raw.get("name"):
                nm = str(p_raw["name"]).strip().casefold()
                if nm in _PRIORITY_LABEL_MAP:
                    prio = _PRIORITY_LABEL_MAP[nm]
                elif nm.isdigit() and 0 <= int(nm) <= 100:
                    prio = int(nm)
            elif isinstance(p_raw, str) and p_raw.strip():
                nm = p_raw.strip().casefold()
                if nm in _PRIORITY_LABEL_MAP:
                    prio = _PRIORITY_LABEL_MAP[nm]
                elif nm.isdigit() and 0 <= int(nm) <= 100:
                    prio = int(nm)
        if "due" in fmap:
            d_raw = fvals.get(fmap["due"]["name"])
            if isinstance(d_raw, str) and d_raw.strip():
                val = d_raw.strip()
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", val):
                    val = f"{val}T00:00:00+00:00"
                try:
                    due = timestamp(val)
                except ResearchError:
                    due = None

    # 2. Fallback to issue attributes / labels.
    if prio is None:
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
    if due is None:
        raw_due = issue.get("due")
        if isinstance(raw_due, str) and raw_due.strip():
            try:
                due = timestamp(raw_due.strip())
            except ResearchError:
                due = None
    return prio, due


def _plan_project_v2_field_updates(
    *,
    project_cfg: Mapping[str, Any],
    project_schema: Mapping[str, Any],
    project_item: Mapping[str, Any] | None,
    structured: Mapping[str, Any],
    ownership: Mapping[str, str],
    export_level: str,
    is_public: bool,
    public_approved_fields: list[str],
    pid: str,
    tid: str,
    alias: str,
    issue_number: int | None,
    issue_node_id: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Plan Orchestrator-owned ProjectV2 custom field updates and detect human-gate violations."""
    actions: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    schema_fields = project_schema.get("fields") or {}
    current_vals = (project_item.get("fields") or {}) if project_item else {}

    # 1. Status single-select field (human-gate violation check runs unconditionally!)
    status_field_name = project_cfg.get("status_field")
    status_options = project_cfg.get("status_options") or {}
    if status_field_name and status_field_name in schema_fields:
        sf = schema_fields[status_field_name]
        cur_sel = current_vals.get(status_field_name)
        cur_opt_name = cur_sel.get("name") if isinstance(cur_sel, Mapping) else None
        approved_opt_name = status_options.get("approved")
        if approved_opt_name and cur_opt_name == approved_opt_name and structured["status"] != "approved":
            conflicts.append(
                {
                    "kind": "human_gate_violation",
                    "project_id": pid,
                    "task_id": tid,
                    "issue_number": issue_number,
                    "detail": f"ProjectV2 Status is '{approved_opt_name}', but local task is not human-approved. Board status cannot bypass scientific approval.",
                }
            )
        if ownership.get("status") == "orchestrator":
            desired_opt_name = status_options.get(structured["status"])
            if desired_opt_name and desired_opt_name in sf.get("options", {}):
                desired_opt_id = sf["options"][desired_opt_name]
                cur_opt_id = cur_sel.get("optionId") if isinstance(cur_sel, Mapping) else None
                if cur_opt_id != desired_opt_id:
                    actions.append(
                        {
                            "action": "update_project_field",
                            "project_id": pid,
                            "task_id": tid,
                            "alias": alias,
                            "issue_number": issue_number,
                            "issue_node_id": issue_node_id,
                            "project_item_id": project_item["id"] if project_item else None,
                            "field_key": "status",
                            "field_name": status_field_name,
                            "field_id": sf["id"],
                            "value": {"singleSelectOptionId": desired_opt_id},
                            "display_value": desired_opt_name,
                        }
                    )

    # 2. Custom fields gated by ownership + export_level
    logical_specs = (
        ("lifecycle_phase", "lifecycle_phase", "project_metadata", "project_metadata"),
        ("editorial_status", "editorial_status", "project_metadata", "project_metadata"),
        ("verification_status", "verification_status", "project_metadata", "project_metadata"),
        ("ai_execution_status", "ai_execution_status", "project_metadata", "project_metadata"),
        ("human_decision_required", "human_decision_required", "project_metadata", "project_metadata"),
        ("usage_requests", "usage_metrics", "usage_metrics", "aggregate_metrics"),
        ("usage_tokens", "usage_metrics", "usage_metrics", "aggregate_metrics"),
    )
    mapped_fields = project_cfg.get("fields") or {}
    for logical_key, owner_key, pub_field, min_lvl in logical_specs:
        if logical_key not in mapped_fields:
            continue
        if ownership.get(owner_key) != "orchestrator":
            continue
        if not _field_permitted(pub_field, min_lvl, export_level, is_public, public_approved_fields):
            continue
        fname = mapped_fields[logical_key]["name"]
        if fname not in schema_fields:
            continue
        sf = schema_fields[fname]
        dtype = sf.get("dataType") or ""
        desired = structured.get(logical_key)
        if desired is None:
            continue  # Never fabricate 0 for unavailable telemetry!

        cur_v = current_vals.get(fname)
        value_input: dict[str, Any] | None = None
        changed = False
        if dtype == "NUMBER" or mapped_fields[logical_key]["type"] == "number":
            try:
                num_val = float(desired)
                cur_num = float(cur_v) if cur_v is not None else None
            except (TypeError, ValueError) as exc:
                raise ResearchError(f"Non-numeric value for ProjectV2 number field '{fname}'") from exc
            if cur_num is None or cur_num != num_val:
                value_input = {"number": num_val}
                changed = True
        elif dtype == "SINGLE_SELECT" or mapped_fields[logical_key]["type"] == "single_select":
            opt_id = sf.get("options", {}).get(str(desired))
            cur_oid = cur_v.get("optionId") if isinstance(cur_v, Mapping) else None
            if opt_id and cur_oid != opt_id:
                value_input = {"singleSelectOptionId": opt_id}
                changed = True
        elif dtype == "DATE" or mapped_fields[logical_key]["type"] == "date":
            date_str = str(desired)[:10]
            if str(cur_v or "")[:10] != date_str:
                value_input = {"date": date_str}
                changed = True
        else:
            txt_val = redact_sensitive(str(desired))[:200]
            if str(cur_v or "") != txt_val:
                value_input = {"text": txt_val}
                changed = True

        if changed and value_input is not None:
            actions.append(
                {
                    "action": "update_project_field",
                    "project_id": pid,
                    "task_id": tid,
                    "alias": alias,
                    "issue_number": issue_number,
                    "issue_node_id": issue_node_id,
                    "project_item_id": project_item["id"] if project_item else None,
                    "field_key": logical_key,
                    "field_name": fname,
                    "field_id": sf["id"],
                    "value": value_input,
                    "display_value": desired,
                }
            )
    return actions, conflicts


def plan_dashboard_sync(
    store: Store,
    config_data: Mapping[str, Any],
    *,
    client: Any = None,
) -> dict[str, Any]:
    """Compute a previewable, conflict-checked Issues + Projects V2 sync plan with SHA-256 digest."""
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

    # Inspect GitHub Projects V2 board when configured!
    project_cfg = cfg.get("project")
    project_schema: dict[str, Any] | None = None
    project_items_by_issue_nid: dict[str, dict[str, Any]] = {}
    project_items_by_repo_num: dict[tuple[str, int], dict[str, Any]] = {}
    if project_cfg is not None:
        project_schema = gh.project_schema(project_cfg["id"], cfg["allow_public"])
        need(isinstance(project_schema, dict) and type(project_schema.get("public")) is bool, "Cannot verify ProjectV2 visibility")
        if project_schema["public"] and not cfg["allow_public"]:
            raise ResearchError("Public ProjectV2 board requires allow_public=true in dashboard configuration")
        if project_schema["public"]:
            is_public = True
            if cfg["export_level"] != "opaque_aliases" and not cfg["public_approved_fields"]:
                raise ResearchError("Public ProjectV2 board requires opaque_aliases or explicit public_approved_fields")
        for pitem in gh.project_items_full(project_cfg["id"]):
            if pitem.get("issue_node_id"):
                project_items_by_issue_nid[str(pitem["issue_node_id"])] = pitem
            if pitem.get("issue_number") is not None and pitem.get("issue_repo"):
                project_items_by_repo_num[(str(pitem["issue_repo"]).casefold(), int(pitem["issue_number"]))] = pitem

    def _find_project_item(issue_obj: Mapping[str, Any] | None) -> dict[str, Any] | None:
        if issue_obj is None or project_cfg is None:
            return None
        nid = issue_obj.get("node_id")
        if nid:
            return project_items_by_issue_nid.get(str(nid))
        num = issue_obj.get("number")
        if num is not None:
            return project_items_by_repo_num.get((repo.casefold(), int(num)))
        return None

    remote_issues = gh.issues(repo)
    links = list_dashboard_item_links(store, repo)
    links_by_key = {(lk["project_id"], lk["local_task_id"]): lk for lk in links}
    links_by_number = {lk["issue_number"]: lk for lk in links if lk.get("issue_number") is not None}

    by_number = {r.get("number"): r for r in remote_issues if isinstance(r.get("number"), int)}
    by_alias: dict[str, dict[str, Any]] = {}
    duplicate_aliases: set[str] = set()
    for r in remote_issues:
        body_txt = r.get("body") or ""
        m = _ANY_MARKER_RE.search(body_txt)
        if m:
            al = m.group(1)
            if al in by_alias:
                duplicate_aliases.add(al)
            else:
                by_alias[al] = r

    project_cache: dict[str, dict[str, Any]] = {}
    outbound_actions: list[dict[str, Any]] = []
    project_actions: list[dict[str, Any]] = []
    inbound_updates: list[dict[str, Any]] = []
    inbound_imports: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []
    ignored_non_research: list[dict[str, Any]] = []

    ownership = cfg["field_ownership"]
    scope = cfg["research_scope"]
    cat_field = project_cfg.get("category_field") if project_cfg else None

    # 1. Process explicitly bound local tasks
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

        remote = None
        is_preexisting_user_issue = binding.get("issue_number") is not None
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
            is_preexisting_user_issue = True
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

        # Resolve existing ProjectV2 board membership strictly by globally unique node_id (or same-repo number fallback)
        pitem = _find_project_item(remote)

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
            pcat = _extract_project_category(pitem, cat_field)
            in_scope, scope_reason = is_research_scoped_issue(remote, scope, project_category=pcat)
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
            if pitem is not None and pitem.get("archived"):
                anomalies.append(
                    {
                        "kind": "archived_project_item",
                        "project_id": pid,
                        "task_id": tid,
                        "issue_number": remote.get("number"),
                        "project_item_id": pitem["id"],
                        "detail": "ProjectV2 board item is archived; refusing to unarchive or duplicate.",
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
                    "body": payload["managed_block"],
                    "payload_hash": payload["payload_hash"],
                    "labels": list(scope["required_labels"][:1]) if scope["required_labels"] else [],
                }
            )
            if project_cfg is not None and project_schema is not None:
                project_actions.append(
                    {
                        "action": "add_project_item",
                        "project_id": pid,
                        "task_id": tid,
                        "alias": alias,
                        "issue_number": None,
                        "issue_node_id": None,
                    }
                )
                p_field_acts, _ = _plan_project_v2_field_updates(
                    project_cfg=project_cfg,
                    project_schema=project_schema,
                    project_item=None,
                    structured=payload["structured"],
                    ownership=ownership,
                    export_level=cfg["export_level"],
                    is_public=is_public,
                    public_approved_fields=cfg["public_approved_fields"],
                    pid=pid,
                    tid=tid,
                    alias=alias,
                    issue_number=None,
                    issue_node_id=None,
                )
                project_actions.extend(p_field_acts)
            continue

        # Human-gate protection on remote issue closed state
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

        # Non-destructive issue body splicing & existing title preservation (Requirement #2)
        if not binding.get("project_fields_only"):
            cur_title = str(remote.get("title") or "")
            cur_body = remote.get("body") or ""
            # Preserve pre-existing human-written titles unless explicitly opted in.
            is_orch_created_title = cur_title == f"Research task {alias}" or cur_title.startswith(f"[{alias[:8]}] ")
            preserve_title = (is_preexisting_user_issue or not is_orch_created_title) and not binding.get("manage_issue_title")
            target_title = cur_title if preserve_title else payload["title"]
            target_body = splice_managed_block(cur_body, alias, payload["managed_block"])

            if cur_title != target_title or cur_body != target_body:
                outbound_actions.append(
                    {
                        "action": "update_issue",
                        "project_id": pid,
                        "task_id": tid,
                        "alias": alias,
                        "issue_number": remote["number"],
                        "issue_node_id": remote.get("node_id"),
                        "project_item_id": pitem["id"] if pitem else None,
                        "expected_remote_updated_at": rem_updated,
                        "title": target_title,
                        "update_title": cur_title != target_title,
                        "body": target_body,
                        "payload_hash": payload["payload_hash"],
                    }
                )

        # Plan ProjectV2 membership & custom field updates (preserving existing memberships!)
        if project_cfg is not None and project_schema is not None:
            if pitem is None:
                project_actions.append(
                    {
                        "action": "add_project_item",
                        "project_id": pid,
                        "task_id": tid,
                        "alias": alias,
                        "issue_number": remote["number"],
                        "issue_node_id": remote.get("node_id"),
                    }
                )
            p_field_acts, p_conflicts = _plan_project_v2_field_updates(
                project_cfg=project_cfg,
                project_schema=project_schema,
                project_item=pitem,
                structured=payload["structured"],
                ownership=ownership,
                export_level=cfg["export_level"],
                is_public=is_public,
                public_approved_fields=cfg["public_approved_fields"],
                pid=pid,
                tid=tid,
                alias=alias,
                issue_number=remote["number"],
                issue_node_id=remote.get("node_id"),
            )
            project_actions.extend(p_field_acts)
            conflicts.extend(p_conflicts)

        # Inbound GitHub-owned field updates (priority, due) from ProjectV2 fields or issue labels
        rem_prio, rem_due = _extract_remote_priority_due(remote, project_item=pitem, project_cfg=project_cfg)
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
                    "project_item_id": pitem["id"] if pitem else None,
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
        pitem = _find_project_item(r)
        pcat = _extract_project_category(pitem, cat_field)
        in_scope, reason = is_research_scoped_issue(r, scope, project_category=pcat)
        if not in_scope:
            ignored_non_research.append({"issue_number": num, "reason": reason})
            continue
        if cfg["import_authorized"] and cfg["import_target_project"]:
            if str(r.get("state") or "open").casefold() != "open":
                continue
            rem_prio, rem_due = _extract_remote_priority_due(r, project_item=pitem, project_cfg=project_cfg)
            inbound_imports.append(
                {
                    "action": "import_issue_as_draft",
                    "project_id": cfg["import_target_project"],
                    "issue_number": num,
                    "issue_node_id": r.get("node_id"),
                    "project_item_id": pitem["id"] if pitem else None,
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
        "project_id": project_cfg["id"] if project_cfg else None,
        "export_level": cfg["export_level"],
        "is_public": is_public,
        "outbound_actions": outbound_actions,
        "project_actions": project_actions,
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
            "project_actions": len(project_actions),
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
    """Execute a verified Issues + Projects V2 sync plan under exclusive workspace lock."""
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
        project_cfg = cfg.get("project")
        created_issues: list[dict[str, Any]] = []
        updated_issues: list[dict[str, Any]] = []
        added_project_items: list[dict[str, Any]] = []
        updated_project_fields: list[dict[str, Any]] = []
        applied_inbound_updates: list[dict[str, Any]] = []
        imported_tasks: list[dict[str, Any]] = []
        touched_projects: set[str] = set()

        # Track newly created issue_node_ids & project_item_ids by (project_id, task_id)
        resolved_issue_by_task: dict[tuple[str, str], tuple[int, str]] = {}
        resolved_pitem_by_task: dict[tuple[str, str], str] = {}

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
                resolved_issue_by_task[(pid, tid)] = (num, nid)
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
                patch_body: dict[str, Any] = {"body": act["body"]}
                if act.get("update_title", True):
                    patch_body["title"] = act["title"]
                res = gh.request("PATCH", f"/repos/{repo}/issues/{num}", patch_body)
                nid = str(res.get("node_id") or act.get("issue_node_id") or "")
                resolved_issue_by_task[(pid, tid)] = (num, nid)
                if act.get("project_item_id"):
                    resolved_pitem_by_task[(pid, tid)] = str(act["project_item_id"])
                upsert_dashboard_item_link(
                    store,
                    repository=repo,
                    project_id=pid,
                    local_task_id=tid,
                    alias=act["alias"],
                    issue_number=num,
                    issue_node_id=nid,
                    project_item_id=act.get("project_item_id"),
                    origin="local",
                    last_synced_hash=act["payload_hash"],
                    remote_updated_at=res.get("updated_at"),
                    local_updated_at=now(),
                )
                updated_issues.append({"project_id": pid, "task_id": tid, "issue_number": num})

        # 2. Execute GitHub Projects V2 board membership additions & custom field updates
        if project_cfg is not None:
            pv2_id = project_cfg["id"]
            for pact in fresh_plan["project_actions"]:
                pid = pact["project_id"]
                tid = pact["task_id"]
                touched_projects.add(pid)
                if pact["action"] == "add_project_item":
                    issue_nid = pact.get("issue_node_id") or (resolved_issue_by_task.get((pid, tid)) or (None, None))[1]
                    issue_num = pact.get("issue_number") or (resolved_issue_by_task.get((pid, tid)) or (None, None))[0]
                    need(bool(issue_nid), f"Cannot add {pid}/{tid} to ProjectV2 without issue_node_id")
                    item_id = gh.add_item(pv2_id, issue_nid)
                    resolved_pitem_by_task[(pid, tid)] = str(item_id)
                    upsert_dashboard_item_link(
                        store,
                        repository=repo,
                        project_id=pid,
                        local_task_id=tid,
                        alias=pact["alias"],
                        issue_number=int(issue_num) if issue_num is not None else None,
                        issue_node_id=str(issue_nid),
                        project_item_id=str(item_id),
                        origin="local",
                        local_updated_at=now(),
                    )
                    added_project_items.append({"project_id": pid, "task_id": tid, "project_item_id": str(item_id)})
                elif pact["action"] == "update_project_field":
                    item_id = pact.get("project_item_id") or resolved_pitem_by_task.get((pid, tid))
                    need(bool(item_id), f"Cannot update ProjectV2 field '{pact['field_name']}' without project_item_id")
                    gh.set_project_field_value(pv2_id, str(item_id), pact["field_id"], pact["value"])
                    if pact.get("issue_number") is not None and pact.get("alias"):
                        upsert_dashboard_item_link(
                            store,
                            repository=repo,
                            project_id=pid,
                            local_task_id=tid,
                            alias=str(pact["alias"]),
                            issue_number=int(pact["issue_number"]),
                            issue_node_id=pact.get("issue_node_id"),
                            project_item_id=str(item_id),
                            origin="local",
                            local_updated_at=now(),
                        )
                    updated_project_fields.append(
                        {
                            "project_id": pid,
                            "task_id": tid,
                            "project_item_id": str(item_id),
                            "field_name": pact["field_name"],
                            "value": pact["display_value"],
                        }
                    )

        # 3. Apply GitHub-owned local metadata updates (priority, due only)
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
                    project_item_id=upd.get("project_item_id") or resolved_pitem_by_task.get((pid, tid)),
                    origin="local",
                    last_synced_hash=str(upd.get("payload_hash") or ""),
                    remote_updated_at=upd.get("remote_updated_at"),
                    local_updated_at=now(),
                )
            applied_inbound_updates.append({"project_id": pid, "task_id": tid, "fields": fields})

        # 4. Apply explicitly authorized research issue imports as untrusted draft tasks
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
                    project_item_id=imp.get("project_item_id"),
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
            "project_id": project_cfg["id"] if project_cfg else None,
            "approval_digest": fresh_plan["approval_digest"],
            "created_issues": created_issues,
            "updated_issues": updated_issues,
            "added_project_items": added_project_items,
            "updated_project_fields": updated_project_fields,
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
