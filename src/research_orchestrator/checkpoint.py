"""Structured checkpoint extraction, strict validation, and recovery prompts."""
from __future__ import annotations

import json
import re
from typing import Any

from .policy import redact_sensitive


CHECKPOINT_BLOCK_RE = re.compile(
    r"<<<ARO_CHECKPOINT_JSON>>>(.*?)<<<END_ARO_CHECKPOINT_JSON>>>",
    re.DOTALL,
)

ALLOWED_AI_KEYS = {
    "completed_actions",
    "remaining_work",
    "tests_reported",
    "verification_notes",
    "continuation_instructions",
    "ready_for_review",
    "blocker",
}


def parse_and_validate_ai_checkpoint(raw_output: str) -> tuple[bool, dict[str, Any], str]:
    """Parse optional structured checkpoint emitted by an agent.

    Returns (valid, payload_dict, error_reason). Invalid blocks are marked valid=False
    so the scheduler discards them and falls back to machine-observed evidence + last valid checkpoint.
    """
    match = CHECKPOINT_BLOCK_RE.search(raw_output or "")
    if not match:
        return True, {}, ""
    raw_json = match.group(1)
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        return False, {"raw_excerpt": redact_sensitive(raw_json[:200])}, f"Invalid checkpoint JSON: {exc}"
    if not isinstance(parsed, dict):
        return False, {}, "Checkpoint payload must be a JSON object"
    unknown = set(parsed) - ALLOWED_AI_KEYS
    if unknown:
        return False, {}, "Unknown checkpoint fields: " + ", ".join(sorted(unknown))
    clean: dict[str, Any] = {}
    for list_key in ("completed_actions", "remaining_work"):
        if list_key in parsed:
            val = parsed[list_key]
            if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                return False, {}, f"{list_key} must be a list of strings"
            clean[list_key] = [redact_sensitive(x) for x in val]
    for str_key in ("tests_reported", "verification_notes", "continuation_instructions", "blocker"):
        if str_key in parsed and parsed[str_key] is not None:
            if not isinstance(parsed[str_key], str):
                return False, {}, f"{str_key} must be a string"
            clean[str_key] = redact_sensitive(parsed[str_key])
    if "ready_for_review" in parsed:
        if not isinstance(parsed["ready_for_review"], bool):
            return False, {}, "ready_for_review must be a boolean"
        clean["ready_for_review"] = parsed["ready_for_review"]
    return True, clean, ""


REWORK_MARKER_RE = re.compile(
    r"\n*\[(?:Rework cycle \d+/\d+ triggered by independent verifier [^\]]+|AI Supervisor rework decision \(\d+/\d+\) by [^\]]+)\]:[\s\S]*$",
)


def compact_text(text: str, max_chars: int) -> str:
    """Trim overlong text while preserving head instructions and tail conclusions."""
    raw = str(text or "")
    if max_chars <= 0 or len(raw) <= max_chars:
        return raw
    omitted = len(raw) - max_chars
    head = max(200, int(max_chars * 0.65))
    tail = max(120, max_chars - head - 80)
    if head + tail >= len(raw):
        return raw[:max_chars]
    return (
        raw[:head].rstrip()
        + f"\n\n[... truncated {omitted} chars for token efficiency ...]\n\n"
        + raw[-tail:].lstrip()
    )


def strip_rework_history(prompt_body: str) -> str:
    """Remove appended prior rework sections so rework prompts remain O(1) across cycles."""
    return REWORK_MARKER_RE.sub("", str(prompt_body or "")).rstrip()


def compact_machine_evidence(
    evidence: dict[str, Any] | None,
    *,
    max_files: int = 30,
    max_chars: int = 2500,
) -> dict[str, Any]:
    """Summarize machine-observed workspace state concisely to avoid token bloat."""
    if not isinstance(evidence, dict):
        return {}
    compacted: dict[str, Any] = {}
    for k, v in evidence.items():
        if k == "file_hashes" and isinstance(v, dict) and len(v) > max_files:
            compacted["file_hashes_count"] = len(v)
            continue
        if isinstance(v, list) and len(v) > max_files:
            compacted[k] = [*v[:max_files], f"... (+{len(v) - max_files} more)"]
        else:
            compacted[k] = v
    dumped = json.dumps(compacted, ensure_ascii=False, indent=2)
    if len(dumped) > max_chars and "file_hashes" in compacted:
        compacted.pop("file_hashes", None)
        compacted["file_hashes_omitted"] = True
        dumped = json.dumps(compacted, ensure_ascii=False, indent=2)
    if len(dumped) > max_chars:
        return {"summary": compact_text(dumped, max_chars)}
    return compacted


def build_continuation_prompt(
    *,
    task: dict[str, Any],
    prompt_body: str,
    last_handoff: dict[str, Any] | None,
    last_checkpoint: dict[str, Any] | None,
    reviews: list[dict[str, Any]],
    compact_session_resume: bool = False,
    max_prompt_chars: int = 16000,
) -> str:
    """Assemble deterministic prompt context distinguishing machine evidence vs AI reports."""
    if compact_session_resume:
        sections = [
            f"RESUME ACTIVE SESSION — Task: {task['id']} (Revision {task['revision']}) | Title: {task['title']}",
            f"Objective Summary: {compact_text(task['objective'], 400)}",
        ]
    else:
        sections = [
            f"Task ID: {task['id']} | Title: {task['title']} | Prompt Revision: {task['revision']}",
            f"Objective:\n{task['objective']}",
            f"Acceptance Criteria:\n{task['acceptance']}",
            f"Current Authoritative Prompt (Revision {task['revision']}):\n{prompt_body}",
        ]
    if last_handoff:
        hb = last_handoff["body"]
        sections.append(
            "Latest Recorded Handoff (inspect workspace artifacts before trusting):\n"
            f"- Last action: {compact_text(str(hb.get('last_action') or ''), 300)}\n"
            f"- Remaining work: {compact_text(str(hb.get('remaining_work') or ''), 400)}\n"
            f"- Next action: {compact_text(str(hb.get('next_action') or ''), 300)}"
        )
    if last_checkpoint:
        me = compact_machine_evidence(last_checkpoint.get("machine_evidence", {}))
        ai = last_checkpoint.get("ai_report", {})
        sections.append(
            "Latest Valid Checkpoint — Machine-Observed Workspace Evidence (verified by scheduler):\n"
            + json.dumps(me, ensure_ascii=False, indent=2)
        )
        if ai and not compact_session_resume:
            sections.append(
                "Latest Valid Checkpoint — AI-Reported Summary (UNVERIFIED claim, re-check against files/tests):\n"
                + compact_text(json.dumps(ai, ensure_ascii=False, indent=2), 1500)
            )
    if reviews:
        rev_lines = [f"- [{r['decision']}] by {r['reviewer']}: {compact_text(r['note'], 400)}" for r in reviews]
        sections.append("Prior Review Feedback to Address:\n" + "\n".join(rev_lines))

    sections.append(
        "Execution Instructions:\n"
        "1. Verify existing repository/worktree files and tests before redoing completed work.\n"
        "2. Make reproducible changes strictly aligned with the acceptance criteria.\n"
        "3. Optionally end your final response with a checkpoint block:\n"
        "<<<ARO_CHECKPOINT_JSON>>>\n"
        '{"completed_actions": [...], "remaining_work": [...], "tests_reported": "...", "ready_for_review": true}\n'
        "<<<END_ARO_CHECKPOINT_JSON>>>"
    )
    return compact_text("\n\n".join(sections), max_prompt_chars)


def build_verification_prompt(
    *,
    task: dict[str, Any],
    prompt_body: str,
    handoff: dict[str, Any],
    machine_evidence: dict[str, Any],
    proof_note: str | None = None,
    max_prompt_chars: int = 16000,
) -> str:
    """Assemble strict read-only independent verification prompt."""
    me_compact = compact_machine_evidence(machine_evidence)
    sections = [
        f"INDEPENDENT VERIFICATION ASSIGNMENT — Task: {task['id']} (Revision {task['revision']})",
        f"Original Objective:\n{task['objective']}",
        f"Acceptance Criteria:\n{task['acceptance']}",
        f"Specification / Prompt:\n{compact_text(prompt_body, max(1200, int(max_prompt_chars * 0.45)))}",
        "Implementation Handoff Summary:\n" + compact_text(json.dumps(handoff["body"], ensure_ascii=False, indent=2), 1800),
        "Machine-Observed Workspace & Artifact Evidence:\n" + json.dumps(me_compact, ensure_ascii=False, indent=2),
    ]
    if proof_note:
        sections.append(f"ResearchProof Ledger Check:\n{proof_note}")
    sections.append(
        "Examine strictly (read-only):\n"
        "- Original specification vs actual produced artifacts.\n"
        "- Mathematical assumptions, derivations, proofs, and edge cases.\n"
        "- Numerical outputs, reproducibility, and potential counterexamples.\n"
        "- Remaining limitations.\n\n"
        "Return a JSON decision block at the end:\n"
        "<<<ARO_REVIEW_JSON>>>\n"
        '{"decision": "pass|fail|inconclusive", "note": "concise evidence-backed justification"}\n'
        "<<<END_ARO_REVIEW_JSON>>>"
    )
    return compact_text("\n\n".join(sections), max_prompt_chars)


REVIEW_BLOCK_RE = re.compile(
    r"<<<ARO_REVIEW_JSON>>>(.*?)<<<END_ARO_REVIEW_JSON>>>",
    re.DOTALL,
)


def parse_review_verdict(raw_output: str) -> tuple[str, str]:
    """Parse conservative verification verdict; ambiguous outputs yield 'inconclusive'."""
    match = REVIEW_BLOCK_RE.search(raw_output or "")
    if not match:
        return "inconclusive", "Verification output lacked a structured <<<ARO_REVIEW_JSON>>> verdict; treated conservatively as inconclusive."
    try:
        parsed = json.loads(match.group(1))
    except json.JSONDecodeError:
        return "inconclusive", "Malformed <<<ARO_REVIEW_JSON>>> payload; treated conservatively as inconclusive."
    if not isinstance(parsed, dict):
        return "inconclusive", "Non-object review payload; treated conservatively as inconclusive."
    raw_decision = parsed.get("decision")
    raw_note = parsed.get("note")
    if not isinstance(raw_decision, str) or not isinstance(raw_note, str):
        return "inconclusive", "Invalid or non-string review verdict fields; treated conservatively as inconclusive."
    decision = raw_decision.strip().casefold()
    note = redact_sensitive(raw_note.strip())
    if decision not in ("pass", "fail", "inconclusive") or not note:
        return "inconclusive", "Incomplete review verdict fields; treated conservatively as inconclusive."
    return decision, note[:500]
