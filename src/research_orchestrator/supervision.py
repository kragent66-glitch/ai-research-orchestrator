"""AI supervisor prompts, strict fail-closed decision parsing, and guardrails."""
from __future__ import annotations

import json
import re
from typing import Any, Iterable

from .checkpoint import compact_machine_evidence, compact_text
from .policy import redact_sensitive


SUPERVISION_BLOCK_RE = re.compile(
    r"<<<ARO_SUPERVISION_JSON>>>(.*?)<<<END_ARO_SUPERVISION_JSON>>>",
    re.DOTALL,
)

HUMAN_ONLY_TRIGGERS = frozenset({
    "conflict_detected",
    "billing_auth_blocked",
    "spend_auth_required",
    "attempt_budget_exhausted",
    "supervision_budget_exhausted",
})


def is_human_only_escalation(trigger: str) -> bool:
    """Return True for triggers where AI supervision must never override human control."""
    return str(trigger).strip() in HUMAN_ONLY_TRIGGERS


def build_supervision_prompt(
    *,
    trigger: str,
    task: dict[str, Any],
    prompt_body: str,
    handoff: dict[str, Any] | None,
    reviews: list[dict[str, Any]],
    machine_evidence: dict[str, Any],
    allowed_outcomes: Iterable[str],
    proof_note: str | None = None,
    max_prompt_chars: int = 14000,
) -> str:
    """Assemble a read-only supervision brief for routine triage or delegated acceptance."""
    outcomes_str = "|".join(allowed_outcomes)
    me_compact = compact_machine_evidence(machine_evidence)
    sections = [
        f"AI SUPERVISOR DECISION REQUEST — Trigger: {trigger} | Task: {task['id']} (Revision {task['revision']})",
        f"Objective:\n{task['objective']}",
        f"Acceptance Criteria:\n{task['acceptance']}",
        f"Specification / Prompt:\n{compact_text(prompt_body, max(1000, int(max_prompt_chars * 0.4)))}",
        "Machine-Observed Evidence (authoritative local workspace state):\n" + json.dumps(me_compact, ensure_ascii=False, indent=2),
    ]
    if handoff:
        sections.append("Latest Handoff:\n" + compact_text(json.dumps(handoff["body"], ensure_ascii=False, indent=2), 1600))
    if reviews:
        rev_lines = [f"- [{r['decision']}] by {r['reviewer']}: {compact_text(r['note'], 400)}" for r in reviews]
        sections.append("Recorded Independent Reviews:\n" + "\n".join(rev_lines))
    if proof_note:
        sections.append(f"ResearchProof Ledger Audit:\n{proof_note}")
    sections.append(
        "Read-only supervision rules:\n"
        "- Do not modify files or fabricate verification results.\n"
        "- Choose 'escalate_human' whenever scientific assumptions, ambiguity, or missing evidence require human researcher judgment.\n"
        "- You CANNOT mark a task human-approved; delegated acceptance only unblocks routine downstream workflow progression.\n\n"
        "Respond with a JSON block at the end:\n"
        "<<<ARO_SUPERVISION_JSON>>>\n"
        f'{{"outcome": "{outcomes_str}", "rationale": "concise evidence-backed reasoning"}}\n'
        "<<<END_ARO_SUPERVISION_JSON>>>"
    )
    return compact_text("\n\n".join(sections), max_prompt_chars)


def parse_supervisor_decision(
    raw_output: str,
    allowed_outcomes: Iterable[str],
) -> tuple[str, str]:
    """Conservatively parse AI supervisor output; fails closed to 'escalate_human'."""
    allowed = {str(x).strip().casefold() for x in allowed_outcomes}
    match = SUPERVISION_BLOCK_RE.search(raw_output or "")
    if not match:
        return "escalate_human", "Supervisor output lacked <<<ARO_SUPERVISION_JSON>>>; escalated to human researcher."
    try:
        parsed = json.loads(match.group(1))
    except json.JSONDecodeError:
        return "escalate_human", "Malformed <<<ARO_SUPERVISION_JSON>>> payload; escalated to human researcher."
    if not isinstance(parsed, dict):
        return "escalate_human", "Non-object supervisor payload; escalated to human researcher."
    raw_outcome = parsed.get("outcome")
    raw_rationale = parsed.get("rationale")
    if not isinstance(raw_outcome, str) or not isinstance(raw_rationale, str):
        return "escalate_human", "Invalid or non-string supervisor decision fields; escalated to human researcher."
    outcome = raw_outcome.strip().casefold()
    rationale = redact_sensitive(raw_rationale.strip())
    if outcome not in allowed or not rationale:
        return "escalate_human", "Invalid or incomplete supervisor decision fields; escalated to human researcher."
    return outcome, rationale[:500]
