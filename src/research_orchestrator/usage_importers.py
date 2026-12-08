"""Authorized, opt-in importers for external AI usage records.

Strictly uses official local session logs or user-supplied official data exports.
Never scrapes authenticated browser sessions, never reads credential/auth files,
and never stores raw prompt text, conversation messages, or personal file paths.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any
import zipfile

from .policy import DEFAULT_QUOTA_GROUPS, redact_sensitive
from .store import ResearchError, Store, timestamp
from .usage_state import (
    backfill_attempts_to_usage_ledger,
    get_import_source,
    infer_provider,
    record_usage_event,
    sanitize_project_label,
    update_import_source_watermark,
)


SUPPORTED_EXTERNAL_SOURCES: dict[str, dict[str, Any]] = {
    "claude_code": {
        "provider": "anthropic",
        "platform": "cli",
        "default_path": "~/.claude/projects",
        "accuracy": "provider_measured",
        "notes": "Reads local Claude Code JSONL session logs (usage fields only; message text ignored). Deduplicates streaming updates by (sessionId, requestId).",
    },
    "codex": {
        "provider": "openai",
        "platform": "cli",
        "default_path": "~/.codex/sessions",
        "accuracy": "provider_measured",
        "notes": "Reads local Codex CLI JSONL session logs (token_usage_record / token_count deltas only; message text ignored). Prevents double-counting cumulative snapshots.",
    },
    "gemini_cli": {
        "provider": "google",
        "platform": "cli",
        "default_path": "~/.gemini/tmp",
        "accuracy": "provider_measured",
        "notes": "Reads official Gemini CLI local chat/telemetry JSON or JSONL exports when present (token metadata only; message text ignored).",
    },
    "antigravity": {
        "provider": "google",
        "platform": "ide",
        "default_path": None,
        "accuracy": "unavailable",
        "notes": "Google Antigravity does not currently publish an official public local token-accounting log. Provide an authorized normalized JSON/JSONL export file via --path if available.",
    },
    "chatgpt_web": {
        "provider": "openai",
        "platform": "web",
        "default_path": None,
        "accuracy": "unavailable",
        "notes": "Imports official ChatGPT data export (conversations.json or .zip). Official exports omit provider-measured tokens; pass --estimate-tokens to compute clearly labeled chars/4 estimates.",
    },
    "claude_web": {
        "provider": "anthropic",
        "platform": "web",
        "default_path": None,
        "accuracy": "unavailable",
        "notes": "Imports official Claude.ai data export (conversations.json or .zip). Official exports omit provider-measured tokens; pass --estimate-tokens to compute clearly labeled chars/4 estimates.",
    },
    "generic_json": {
        "provider": "custom",
        "platform": "external",
        "default_path": None,
        "accuracy": "provider_measured",
        "notes": "Imports normalized JSON, JSONL, or CSV usage records for future providers or manual reports.",
    },
}


def probe_external_sources(store: Store | None = None) -> list[dict[str, Any]]:
    """Inspect supported external sources and report actual local availability without importing."""
    out: list[dict[str, Any]] = []
    for name, meta in sorted(SUPPORTED_EXTERNAL_SOURCES.items()):
        cfg = get_import_source(store, name) if store is not None else None
        raw_default = meta.get("default_path")
        resolved = Path(raw_default).expanduser() if raw_default else None
        local_available = bool(resolved and resolved.exists())
        out.append(
            {
                "source": name,
                "provider": meta["provider"],
                "platform": meta["platform"],
                "enabled": bool(cfg["enabled"]) if cfg else False,
                "local_default_available": local_available,
                "expected_accuracy": meta["accuracy"],
                "last_imported_at": cfg.get("last_imported_at") if cfg else None,
                "last_import_count": int(cfg.get("last_import_count") or 0) if cfg else 0,
                "notes": meta["notes"],
            }
        )
    return out


def _require_external_authorized(store: Store, source_name: str, allow_external: bool) -> dict[str, Any] | None:
    cfg = get_import_source(store, source_name)
    if allow_external:
        return cfg
    if cfg and cfg.get("enabled"):
        return cfg
    raise ResearchError(
        f"External usage import for '{source_name}' is disabled by default. "
        f"Enable it first with `research usage sources enable {source_name}` or pass --allow-external."
    )


def _epoch_to_iso(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            v = float(value)
            if v > 1e12:  # milliseconds
                v /= 1000.0
            return datetime.fromtimestamp(v, tz=timezone.utc).isoformat(timespec="seconds")
        except (OSError, OverflowError, ValueError):
            return None
    if isinstance(value, str) and value.strip():
        try:
            return timestamp(value.strip())
        except ResearchError:
            return None
    return None


_ENCODED_HOME_RE = re.compile(r"^(?:-Users-|-home-|[A-Za-z]--Users-)([^-]+)(?:-(.+))?$", re.IGNORECASE)


def _num_int(val: Any) -> int | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return int(val)
    return None


def _project_from_claude_dir(path: Path, explicit_project: str | None) -> str:
    if explicit_project:
        return sanitize_project_label(explicit_project)
    # Claude project folders are encoded paths like "-Users-alice-repo" or "C--Users-alice-repo".
    # Hash the full name and never emit the username segment.
    parent_name = path.parent.name
    m = _ENCODED_HOME_RE.match(parent_name)
    if m:
        digest = hashlib.sha256(parent_name.encode("utf-8")).hexdigest()[:8]
        rest = m.group(2)
        if rest:
            tail = rest.split("-")[-1]
            if tail:
                return sanitize_project_label(f"{tail}-{digest}")
        return f"claude-{digest}"
    return sanitize_project_label(parent_name, fallback="external-claude")


def _iter_jsonl_files(root: Path) -> list[Path]:
    if root.is_file():
        return [root]
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*.jsonl") if p.is_file() and not p.is_symlink())


def import_claude_code_usage(
    store: Store,
    *,
    path: Path | str | None = None,
    project: str | None = None,
    allow_external: bool = False,
) -> dict[str, Any]:
    """Import provider-measured token usage from local Claude Code project JSONL logs."""
    cfg = _require_external_authorized(store, "claude_code", allow_external)
    target = Path(path).expanduser() if path else Path(cfg["source_path"]).expanduser() if (cfg and cfg.get("source_path")) else Path("~/.claude/projects").expanduser()
    files = _iter_jsonl_files(target)
    if not files:
        return {
            "source": "claude_code",
            "files_scanned": 0,
            "imported": 0,
            "skipped_duplicate": 0,
            "skipped_orchestrator_overlap": 0,
            "note": "No Claude Code JSONL session files found at target location.",
        }

    # Deduplicate streaming assistant entries by (session_id, request_id) taking max/final usage.
    requests_by_key: dict[str, dict[str, Any]] = {}
    for fpath in files:
        proj_label = _project_from_claude_dir(fpath, project or (cfg.get("default_project") if cfg else None))
        try:
            fh = fpath.open("r", encoding="utf-8", errors="ignore")
        except OSError:
            continue
        with fh:
            for line_no, raw_line in enumerate(fh, start=1):
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    obj = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else obj.get("usage")
                if not isinstance(usage, dict):
                    continue
                in_base = _num_int(usage.get("input_tokens"))
                cache_create = _num_int(usage.get("cache_creation_input_tokens"))
                cache_read = _num_int(usage.get("cache_read_input_tokens"))
                out_val = _num_int(usage.get("output_tokens"))
                if not any(v is not None for v in (in_base, cache_create, cache_read, out_val)):
                    continue

                sid = str(obj.get("sessionId") or fpath.stem)
                global_req_id = obj.get("requestId") or msg.get("id")
                if global_req_id:
                    dkey = f"ext:claude_code:req:{str(global_req_id).strip()}"
                else:
                    fallback_id = str(obj.get("uuid") or f"line-{line_no}")
                    dkey = f"ext:claude_code:{sid}:{fallback_id}"
                has_cache = cache_create is not None or cache_read is not None
                cached_in = ((cache_create or 0) + (cache_read or 0)) if has_cache else None
                has_in = in_base is not None or has_cache
                total_in = ((in_base or 0) + (cached_in or 0)) if has_in else None
                rec_ts = _epoch_to_iso(obj.get("timestamp"))
                model = str(msg.get("model") or obj.get("model") or "") or None
                prev = requests_by_key.get(dkey)
                if prev is None or (out_val or 0) >= (prev.get("output_tokens") or 0):
                    requests_by_key[dkey] = {
                        "dedupe_key": dkey,
                        "session_id": sid,
                        "model": model,
                        "project": proj_label,
                        "input_tokens": total_in,
                        "cached_input_tokens": cached_in,
                        "output_tokens": out_val,
                        "recorded_at": rec_ts,
                    }

    imported = 0
    skipped_dup = 0
    skipped_orch = 0
    for item in requests_by_key.values():
        res = record_usage_event(
            store,
            dedupe_key=item["dedupe_key"],
            source_category="external",
            source_name="claude_code",
            provider="anthropic",
            platform="cli",
            agent="claude",
            model=item["model"],
            subscription=DEFAULT_QUOTA_GROUPS["claude"],
            quota_group=DEFAULT_QUOTA_GROUPS["claude"],
            project=item["project"],
            session_id=item["session_id"],
            role="external",
            work_category="general",
            input_tokens=item["input_tokens"],
            output_tokens=item["output_tokens"],
            cached_input_tokens=item["cached_input_tokens"],
            token_accuracy="provider_measured",
            requests_count=1,
            spend_verification="unknown",
            recorded_at=item["recorded_at"],
        )
        if res.get("inserted"):
            imported += 1
        elif res.get("skipped_reason") == "already_tracked_by_orchestrator":
            skipped_orch += 1
        else:
            skipped_dup += 1

    update_import_source_watermark(store, "claude_code", imported)
    return {
        "source": "claude_code",
        "files_scanned": len(files),
        "imported": imported,
        "skipped_duplicate": skipped_dup,
        "skipped_orchestrator_overlap": skipped_orch,
    }


def _extract_codex_usage_dict(d: dict[str, Any]) -> dict[str, int | None]:
    def _gi(k: str) -> int | None:
        v = d.get(k)
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    return {
        "input_tokens": _gi("input_tokens"),
        "cached_input_tokens": _gi("cached_input_tokens"),
        "output_tokens": _gi("output_tokens"),
        "reasoning_tokens": _gi("reasoning_output_tokens") if d.get("reasoning_output_tokens") is not None else _gi("reasoning_tokens"),
        "provider_total_tokens": _gi("total_tokens"),
    }


def import_codex_usage(
    store: Store,
    *,
    path: Path | str | None = None,
    project: str | None = None,
    allow_external: bool = False,
) -> dict[str, Any]:
    """Import provider-measured token usage from local OpenAI Codex session JSONL logs.

    Prefers per-response `token_usage_record` events (deduped by response_id) and falls
    back to delta computation on `event_msg/token_count` cumulative snapshots so
    cumulative totals are never double-counted.
    """
    cfg = _require_external_authorized(store, "codex", allow_external)
    target = Path(path).expanduser() if path else Path(cfg["source_path"]).expanduser() if (cfg and cfg.get("source_path")) else Path("~/.codex/sessions").expanduser()
    files = _iter_jsonl_files(target)
    if not files:
        return {
            "source": "codex",
            "files_scanned": 0,
            "imported": 0,
            "skipped_duplicate": 0,
            "skipped_orchestrator_overlap": 0,
            "note": "No Codex JSONL session files found at target location.",
        }

    imported = 0
    skipped_dup = 0
    skipped_orch = 0

    for fpath in files:
        sid = fpath.stem
        session_model: str | None = None
        session_reasoning: str | None = None
        session_project = sanitize_project_label(project or (cfg.get("default_project") if cfg else None), fallback="external-codex")
        per_response_records: dict[str, dict[str, Any]] = {}
        fallback_delta_records: list[dict[str, Any]] = []
        prev_cum_in = 0
        prev_cum_out = 0
        prev_cum_cached = 0
        prev_cum_reasoning = 0
        prev_cum_total = 0

        try:
            fh = fpath.open("r", encoding="utf-8", errors="ignore")
        except OSError:
            continue
        with fh:
            for idx, raw_line in enumerate(fh, start=1):
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    obj = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                ev_type = str(obj.get("type") or "")
                payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}

                if ev_type == "session_meta":
                    sid = str(payload.get("session_id") or payload.get("id") or sid)
                    if not project and payload.get("cwd"):
                        session_project = sanitize_project_label(str(payload["cwd"]), fallback="external-codex")
                    continue

                if ev_type == "turn_context":
                    if payload.get("model"):
                        session_model = str(payload["model"])
                    eff = payload.get("effort") or payload.get("reasoning_effort")
                    if eff:
                        session_reasoning = str(eff)
                    continue

                if ev_type == "token_usage_record":
                    usage = payload.get("usage")
                    if isinstance(usage, dict):
                        resp_id = str(payload.get("response_id") or payload.get("turn_id") or f"ord-{obj.get('ordinal', idx)}")
                        dkey = f"ext:codex:{sid}:resp:{resp_id}"
                        u = _extract_codex_usage_dict(usage)
                        if any(v is not None for v in u.values()):
                            per_response_records[dkey] = {
                                "dedupe_key": dkey,
                                "recorded_at": _epoch_to_iso(obj.get("timestamp")),
                                "model": str(payload.get("model") or session_model or "") or None,
                                "reasoning_level": session_reasoning,
                                **u,
                            }
                    continue

                if ev_type == "event_msg" and payload.get("type") == "token_count":
                    info = payload.get("info")
                    if not isinstance(info, dict):
                        continue
                    tot = info.get("total_token_usage")
                    last = info.get("last_token_usage")
                    if isinstance(tot, dict):
                        u_tot = _extract_codex_usage_dict(tot)
                        cur_in = u_tot["input_tokens"] or 0
                        cur_out = u_tot["output_tokens"] or 0
                        cur_cached = u_tot["cached_input_tokens"] or 0
                        cur_reas = u_tot["reasoning_tokens"] or 0
                        cur_total = u_tot["provider_total_tokens"] or 0
                        # Only emit a delta if cumulative total strictly advanced.
                        d_in = max(0, cur_in - prev_cum_in)
                        d_out = max(0, cur_out - prev_cum_out)
                        d_cached = max(0, cur_cached - prev_cum_cached)
                        d_reas = max(0, cur_reas - prev_cum_reasoning)
                        d_tot = max(0, cur_total - prev_cum_total)
                        if d_in == 0 and d_out == 0 and d_tot == 0:
                            continue
                        prev_cum_in = max(prev_cum_in, cur_in)
                        prev_cum_out = max(prev_cum_out, cur_out)
                        prev_cum_cached = max(prev_cum_cached, cur_cached)
                        prev_cum_reasoning = max(prev_cum_reasoning, cur_reas)
                        prev_cum_total = max(prev_cum_total, cur_total)
                        dkey = f"ext:codex:{sid}:cum:{prev_cum_in}:{prev_cum_out}:{prev_cum_total}"
                        fallback_delta_records.append(
                            {
                                "dedupe_key": dkey,
                                "recorded_at": _epoch_to_iso(obj.get("timestamp")),
                                "model": session_model,
                                "reasoning_level": session_reasoning,
                                "input_tokens": d_in if u_tot["input_tokens"] is not None else None,
                                "cached_input_tokens": d_cached if u_tot["cached_input_tokens"] is not None else None,
                                "output_tokens": d_out if u_tot["output_tokens"] is not None else None,
                                "reasoning_tokens": d_reas if u_tot["reasoning_tokens"] is not None else None,
                                "provider_total_tokens": d_tot if u_tot["provider_total_tokens"] is not None else None,
                            }
                        )
                    elif isinstance(last, dict):
                        u_last = _extract_codex_usage_dict(last)
                        if any(v is not None for v in u_last.values()):
                            dkey = f"ext:codex:{sid}:last:{idx}"
                            fallback_delta_records.append(
                                {
                                    "dedupe_key": dkey,
                                    "recorded_at": _epoch_to_iso(obj.get("timestamp")),
                                    "model": session_model,
                                    "reasoning_level": session_reasoning,
                                    **u_last,
                                }
                            )

        # Use per_response_records when present to avoid double counting against event_msg token_count!
        chosen = list(per_response_records.values()) if per_response_records else fallback_delta_records
        for item in chosen:
            res = record_usage_event(
                store,
                dedupe_key=item["dedupe_key"],
                source_category="external",
                source_name="codex",
                provider="openai",
                platform="cli",
                agent="codex",
                model=item["model"],
                reasoning_level=item["reasoning_level"],
                subscription=DEFAULT_QUOTA_GROUPS["codex"],
                quota_group=DEFAULT_QUOTA_GROUPS["codex"],
                project=session_project,
                session_id=sid,
                role="external",
                work_category="general",
                input_tokens=item["input_tokens"],
                output_tokens=item["output_tokens"],
                cached_input_tokens=item["cached_input_tokens"],
                reasoning_tokens=item["reasoning_tokens"],
                provider_total_tokens=item["provider_total_tokens"],
                token_accuracy="provider_measured",
                requests_count=1,
                spend_verification="unknown",
                recorded_at=item["recorded_at"],
            )
            if res.get("inserted"):
                imported += 1
            elif res.get("skipped_reason") == "already_tracked_by_orchestrator":
                skipped_orch += 1
            else:
                skipped_dup += 1

    update_import_source_watermark(store, "codex", imported)
    return {
        "source": "codex",
        "files_scanned": len(files),
        "imported": imported,
        "skipped_duplicate": skipped_dup,
        "skipped_orchestrator_overlap": skipped_orch,
    }


def import_gemini_cli_usage(
    store: Store,
    *,
    path: Path | str | None = None,
    project: str | None = None,
    allow_external: bool = False,
) -> dict[str, Any]:
    """Import usage metadata from official Gemini CLI session JSON or telemetry JSONL files."""
    cfg = _require_external_authorized(store, "gemini_cli", allow_external)
    target = Path(path).expanduser() if path else Path(cfg["source_path"]).expanduser() if (cfg and cfg.get("source_path")) else Path("~/.gemini/tmp").expanduser()
    files: list[Path] = []
    if target.is_file():
        files = [target]
    elif target.is_dir():
        files = sorted(
            p for p in target.rglob("*")
            if p.is_file() and not p.is_symlink() and p.suffix.casefold() in (".json", ".jsonl")
        )
    if not files:
        return {
            "source": "gemini_cli",
            "files_scanned": 0,
            "imported": 0,
            "skipped_duplicate": 0,
            "skipped_orchestrator_overlap": 0,
            "note": "No Gemini CLI session/telemetry files found at target location.",
        }

    imported = 0
    skipped_dup = 0
    skipped_orch = 0
    proj_label = sanitize_project_label(project or (cfg.get("default_project") if cfg else None), fallback="external-gemini")

    for fpath in files:
        records: list[dict[str, Any]] = []
        try:
            raw_text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if fpath.suffix.casefold() == ".jsonl":
            for ln in raw_text.splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    obj = json.loads(ln)
                    if isinstance(obj, dict):
                        records.append(obj)
                except json.JSONDecodeError:
                    continue
        else:
            try:
                parsed = json.loads(raw_text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and isinstance(parsed.get("messages"), list):
                sid = str(parsed.get("sessionId") or fpath.stem)
                for m_idx, msg in enumerate(parsed["messages"]):
                    if isinstance(msg, dict) and isinstance(msg.get("tokens"), dict):
                        records.append({**msg, "sessionId": sid, "_msg_idx": m_idx})
            elif isinstance(parsed, dict):
                records.append(parsed)
            elif isinstance(parsed, list):
                records.extend(x for x in parsed if isinstance(x, dict))

        for idx, rec in enumerate(records):
            tok = rec.get("tokens") if isinstance(rec.get("tokens"), dict) else rec.get("usage")
            if not isinstance(tok, dict):
                continue
            in_t = _num_int(tok.get("input") if tok.get("input") is not None else tok.get("input_tokens"))
            out_t = _num_int(tok.get("output") if tok.get("output") is not None else tok.get("output_tokens"))
            cached_t = _num_int(tok.get("cached") if tok.get("cached") is not None else tok.get("cached_input_tokens"))
            reas_t = _num_int(tok.get("thoughts") if tok.get("thoughts") is not None else tok.get("reasoning_tokens"))
            tot_t = _num_int(tok.get("total") if tok.get("total") is not None else tok.get("total_tokens"))
            if not any(v is not None for v in (in_t, out_t, cached_t, reas_t, tot_t)):
                continue
            sid = str(rec.get("sessionId") or rec.get("session_id") or fpath.stem)
            mid = str(rec.get("id") or rec.get("_msg_idx") or idx)
            dkey = f"ext:gemini_cli:{sid}:{mid}"
            res = record_usage_event(
                store,
                dedupe_key=dkey,
                source_category="external",
                source_name="gemini_cli",
                provider="google",
                platform="cli",
                agent="gemini",
                model=str(rec.get("model") or "") or None,
                subscription=DEFAULT_QUOTA_GROUPS["gemini"],
                quota_group=DEFAULT_QUOTA_GROUPS["gemini"],
                project=proj_label,
                session_id=sid,
                role="external",
                work_category="general",
                input_tokens=in_t,
                output_tokens=out_t,
                cached_input_tokens=cached_t,
                reasoning_tokens=reas_t,
                provider_total_tokens=tot_t,
                token_accuracy="provider_measured",
                requests_count=1,
                spend_verification="unknown",
                recorded_at=_epoch_to_iso(rec.get("timestamp")),
            )
            if res.get("inserted"):
                imported += 1
            elif res.get("skipped_reason") == "already_tracked_by_orchestrator":
                skipped_orch += 1
            else:
                skipped_dup += 1

    update_import_source_watermark(store, "gemini_cli", imported)
    return {
        "source": "gemini_cli",
        "files_scanned": len(files),
        "imported": imported,
        "skipped_duplicate": skipped_dup,
        "skipped_orchestrator_overlap": skipped_orch,
    }


def _load_web_export_conversations(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise ResearchError(f"Export file not found: {redact_sensitive(str(path))}")
    if path.suffix.casefold() == ".zip":
        with zipfile.ZipFile(path, "r") as zf:
            names = [n for n in zf.namelist() if n.endswith("conversations.json")]
            if not names:
                raise ResearchError("Archive does not contain conversations.json")
            raw = zf.read(names[0]).decode("utf-8", errors="ignore")
    else:
        raw = path.read_text(encoding="utf-8", errors="ignore")
    parsed = json.loads(raw)
    if not isinstance(parsed, list):
        raise ResearchError("Official web export conversations.json must contain a JSON list")
    return [c for c in parsed if isinstance(c, dict)]


def import_chatgpt_web_export(
    store: Store,
    *,
    path: Path | str,
    project: str | None = None,
    estimate_tokens: bool = False,
    allow_external: bool = False,
) -> dict[str, Any]:
    """Import conversation/request counts from an official ChatGPT web data export.

    Never stores message contents. Official ChatGPT exports do not include provider-measured
    tokens, so token counts are marked 'unavailable' unless estimate_tokens=True, in which
    case they are explicitly labeled 'locally_estimated' with 'chars_div_4_heuristic'.
    """
    cfg = _require_external_authorized(store, "chatgpt_web", allow_external)
    convs = _load_web_export_conversations(Path(path).expanduser())
    proj_label = sanitize_project_label(project or (cfg.get("default_project") if cfg else None), fallback="external-chatgpt-web")

    imported = 0
    skipped_dup = 0
    for idx, conv in enumerate(convs):
        cid = str(conv.get("id") or conv.get("conversation_id") or f"conv-{idx}")
        mapping = conv.get("mapping") if isinstance(conv.get("mapping"), dict) else {}
        assistant_turns = 0
        total_chars = 0
        model_slug: str | None = None
        for node in mapping.values():
            if not isinstance(node, dict):
                continue
            msg = node.get("message")
            if not isinstance(msg, dict):
                continue
            author = msg.get("author") if isinstance(msg.get("author"), dict) else {}
            role = str(author.get("role") or "")
            if role == "assistant":
                assistant_turns += 1
            meta = msg.get("metadata") if isinstance(msg.get("metadata"), dict) else {}
            if meta.get("model_slug"):
                model_slug = str(meta["model_slug"])
            content = msg.get("content") if isinstance(msg.get("content"), dict) else {}
            parts = content.get("parts") if isinstance(content.get("parts"), list) else []
            for p in parts:
                if isinstance(p, str):
                    total_chars += len(p)

        est_tok = max(1, total_chars // 4) if (estimate_tokens and total_chars > 0) else None
        accuracy = "locally_estimated" if est_tok is not None else "unavailable"
        method = "chars_div_4_heuristic" if est_tok is not None else ""
        res = record_usage_event(
            store,
            dedupe_key=f"ext:chatgpt_web:{cid}",
            source_category="external",
            source_name="chatgpt_web",
            provider="openai",
            platform="web",
            agent="chatgpt-web",
            model=model_slug,
            subscription=DEFAULT_QUOTA_GROUPS["codex"],
            quota_group=DEFAULT_QUOTA_GROUPS["codex"],
            project=proj_label,
            session_id=cid,
            role="external",
            work_category="general",
            estimated_tokens=est_tok,
            token_accuracy=accuracy,
            estimation_method=method,
            requests_count=max(1, assistant_turns),
            spend_verification="unknown",
            recorded_at=_epoch_to_iso(conv.get("update_time") or conv.get("create_time")),
            skip_if_orchestrator_session=False,
        )
        if res.get("inserted"):
            imported += 1
        else:
            skipped_dup += 1

    update_import_source_watermark(store, "chatgpt_web", imported)
    return {
        "source": "chatgpt_web",
        "conversations_scanned": len(convs),
        "imported": imported,
        "skipped_duplicate": skipped_dup,
        "token_accuracy": "locally_estimated" if estimate_tokens else "unavailable",
    }


def import_claude_web_export(
    store: Store,
    *,
    path: Path | str,
    project: str | None = None,
    estimate_tokens: bool = False,
    allow_external: bool = False,
) -> dict[str, Any]:
    """Import conversation/request counts from an official Claude.ai web data export.

    Never stores message contents. Labels tokens as 'unavailable' unless estimate_tokens=True.
    """
    cfg = _require_external_authorized(store, "claude_web", allow_external)
    convs = _load_web_export_conversations(Path(path).expanduser())
    proj_label = sanitize_project_label(project or (cfg.get("default_project") if cfg else None), fallback="external-claude-web")

    imported = 0
    skipped_dup = 0
    for idx, conv in enumerate(convs):
        cid = str(conv.get("uuid") or conv.get("id") or f"conv-{idx}")
        msgs = conv.get("chat_messages") if isinstance(conv.get("chat_messages"), list) else []
        assistant_turns = 0
        total_chars = 0
        for msg in msgs:
            if not isinstance(msg, dict):
                continue
            if str(msg.get("sender") or "").casefold() == "assistant":
                assistant_turns += 1
            text = msg.get("text")
            if isinstance(text, str):
                total_chars += len(text)

        est_tok = max(1, total_chars // 4) if (estimate_tokens and total_chars > 0) else None
        accuracy = "locally_estimated" if est_tok is not None else "unavailable"
        method = "chars_div_4_heuristic" if est_tok is not None else ""
        res = record_usage_event(
            store,
            dedupe_key=f"ext:claude_web:{cid}",
            source_category="external",
            source_name="claude_web",
            provider="anthropic",
            platform="web",
            agent="claude-web",
            model=str(conv.get("model") or "") or None,
            subscription=DEFAULT_QUOTA_GROUPS["claude"],
            quota_group=DEFAULT_QUOTA_GROUPS["claude"],
            project=proj_label,
            session_id=cid,
            role="external",
            work_category="general",
            estimated_tokens=est_tok,
            token_accuracy=accuracy,
            estimation_method=method,
            requests_count=max(1, assistant_turns),
            spend_verification="unknown",
            recorded_at=_epoch_to_iso(conv.get("updated_at") or conv.get("created_at")),
            skip_if_orchestrator_session=False,
        )
        if res.get("inserted"):
            imported += 1
        else:
            skipped_dup += 1

    update_import_source_watermark(store, "claude_web", imported)
    return {
        "source": "claude_web",
        "conversations_scanned": len(convs),
        "imported": imported,
        "skipped_duplicate": skipped_dup,
        "token_accuracy": "locally_estimated" if estimate_tokens else "unavailable",
    }


def import_generic_usage_file(
    store: Store,
    *,
    source_name: str = "generic_json",
    path: Path | str,
    project: str | None = None,
    allow_external: bool = False,
) -> dict[str, Any]:
    """Import normalized JSON, JSONL, or CSV usage records for future providers or manual exports."""
    cfg = _require_external_authorized(store, source_name, allow_external)
    fpath = Path(path).expanduser()
    if not fpath.is_file():
        raise ResearchError(f"Usage export file not found: {redact_sensitive(str(fpath))}")

    rows: list[dict[str, Any]] = []
    suf = fpath.suffix.casefold()
    if suf == ".csv":
        with fpath.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                rows.append({k: (v if v != "" else None) for k, v in row.items()})
    elif suf == ".jsonl":
        for line in fpath.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                if isinstance(obj, dict):
                    rows.append(obj)
    else:
        parsed = json.loads(fpath.read_text(encoding="utf-8"))
        if isinstance(parsed, list):
            rows = [x for x in parsed if isinstance(x, dict)]
        elif isinstance(parsed, dict) and isinstance(parsed.get("records"), list):
            rows = [x for x in parsed["records"] if isinstance(x, dict)]
        elif isinstance(parsed, dict):
            rows = [parsed]
        else:
            raise ResearchError("Generic usage file must contain a JSON object, list, or {'records': [...]}")

    imported = 0
    skipped_dup = 0
    skipped_orch = 0
    default_proj = project or (cfg.get("default_project") if cfg else None)

    for idx, rec in enumerate(rows):
        prov = str(rec.get("provider") or infer_provider(source_name))
        plat = str(rec.get("platform") or ("ide" if source_name == "antigravity" else "external"))
        sid = str(rec.get("session_id") or "") or None
        raw_id = str(rec.get("dedupe_key") or rec.get("id") or f"{fpath.name}:{idx}")
        dkey = raw_id if raw_id.startswith("ext:") else f"ext:{source_name}:{raw_id}"
        acc = str(rec.get("token_accuracy") or "provider_measured")
        est_method = str(rec.get("estimation_method") or "")
        in_t = int(rec["input_tokens"]) if rec.get("input_tokens") is not None else None
        out_t = int(rec["output_tokens"]) if rec.get("output_tokens") is not None else None
        cached_t = int(rec["cached_input_tokens"]) if rec.get("cached_input_tokens") is not None else None
        reas_t = int(rec["reasoning_tokens"]) if rec.get("reasoning_tokens") is not None else None
        tot_t = int(rec["provider_total_tokens"]) if rec.get("provider_total_tokens") is not None else None
        est_t = int(rec["estimated_tokens"]) if rec.get("estimated_tokens") is not None else None
        dur = float(rec["duration_seconds"]) if rec.get("duration_seconds") is not None else None
        reqs = int(rec["requests_count"]) if rec.get("requests_count") is not None else 1
        spend_ver = str(rec.get("spend_verification") or "unknown")
        spend_val = float(rec["verified_additional_spend_usd"]) if (rec.get("verified_additional_spend_usd") is not None and spend_ver != "unknown") else None

        res = record_usage_event(
            store,
            dedupe_key=dkey,
            source_category="external",
            source_name=source_name,
            provider=prov,
            platform=plat,
            agent=rec.get("agent"),
            model=rec.get("model"),
            reasoning_level=rec.get("reasoning_level"),
            subscription=rec.get("subscription"),
            quota_group=rec.get("quota_group"),
            project=rec.get("project") or default_proj,
            task=rec.get("task"),
            session_id=sid,
            role=str(rec.get("role") or "external"),
            work_category=rec.get("work_category"),
            input_tokens=in_t,
            output_tokens=out_t,
            cached_input_tokens=cached_t,
            reasoning_tokens=reas_t,
            provider_total_tokens=tot_t,
            estimated_tokens=est_t,
            token_accuracy=acc,
            estimation_method=est_method,
            requests_count=reqs,
            duration_seconds=dur,
            verified_additional_spend_usd=spend_val,
            spend_verification=spend_ver,
            recorded_at=_epoch_to_iso(rec.get("recorded_at") or rec.get("timestamp")),
        )
        if res.get("inserted"):
            imported += 1
        elif res.get("skipped_reason") == "already_tracked_by_orchestrator":
            skipped_orch += 1
        else:
            skipped_dup += 1

    update_import_source_watermark(store, source_name, imported)
    return {
        "source": source_name,
        "records_scanned": len(rows),
        "imported": imported,
        "skipped_duplicate": skipped_dup,
        "skipped_orchestrator_overlap": skipped_orch,
    }


def import_external_usage(
    store: Store,
    source: str,
    *,
    path: Path | str | None = None,
    project: str | None = None,
    estimate_tokens: bool = False,
    allow_external: bool = False,
) -> dict[str, Any]:
    """Dispatch an authorized external usage import by source name."""
    backfill_attempts_to_usage_ledger(store)
    key = str(source).strip().casefold()
    if key == "claude_code":
        return import_claude_code_usage(store, path=path, project=project, allow_external=allow_external)
    if key == "codex":
        return import_codex_usage(store, path=path, project=project, allow_external=allow_external)
    if key == "gemini_cli":
        return import_gemini_cli_usage(store, path=path, project=project, allow_external=allow_external)
    if key == "antigravity":
        _require_external_authorized(store, "antigravity", allow_external)
        if not path:
            return {
                "source": "antigravity",
                "imported": 0,
                "token_accuracy": "unavailable",
                "note": SUPPORTED_EXTERNAL_SOURCES["antigravity"]["notes"],
            }
        return import_generic_usage_file(store, source_name="antigravity", path=path, project=project, allow_external=True)
    if key == "chatgpt_web":
        if not path:
            raise ResearchError("chatgpt_web import requires --path pointing to official conversations.json or export .zip")
        return import_chatgpt_web_export(store, path=path, project=project, estimate_tokens=estimate_tokens, allow_external=allow_external)
    if key == "claude_web":
        if not path:
            raise ResearchError("claude_web import requires --path pointing to official conversations.json or export .zip")
        return import_claude_web_export(store, path=path, project=project, estimate_tokens=estimate_tokens, allow_external=allow_external)
    if key in ("generic_json", "manual"):
        if not path:
            raise ResearchError(f"{key} import requires --path pointing to a JSON, JSONL, or CSV file")
        return import_generic_usage_file(store, source_name=key, path=path, project=project, allow_external=allow_external)
    raise ResearchError(f"Unsupported external usage source: {source}")
