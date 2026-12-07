# Independent Technical Audit — Live OpenAI Codex Review (`v0.3.0.dev0`)

**Date:** 2026-12-06  
**Branch:** `feature/autonomous-supervision-v0.3`  
**Auditor:** OpenAI Codex (`codex exec -s read-only`) — independent third-party model audit  
**Scope:** End-to-end review of capability routing, math waiting/resumption, cooldown filtering, delegated acceptance, AI supervision, decision registry, security/billing guards, process/stdin/log safety, and Git worktree isolation.

---

## Summary

Following implementation of capability-aware routing, `advanced_mathematical_reasoning` waiting/resumption, delegated acceptance, the AI supervisor, and the `decisions` audit table, an independent read-only technical audit was conducted using `codex exec -s read-only`. The audit identified **11 concrete findings** (**7 High**, **4 Medium**). All 11 findings have been remediated in code and covered by dedicated regression tests.

---

## Findings and Remediations

| # | Severity | Component | Finding Summary | Remediation Applied |
|---|---|---|---|---|
| 1 | High | `scheduler.py` | Non-Git repos or Git repos without an initial `HEAD` commit silently skipped isolation inside `prepare_task_workspace`, letting `max_concurrency > 1` run multiple file-modifying `implement` jobs concurrently on the root directory even under `--isolation worktree`. | Added `_can_isolate_worktrees()` checking `workspace_isolation == "worktree" and is_git_repo(root) and head_commit(root) is not None`; non-isolated modes cap `implement` jobs at `1` per wave and wrap waves containing `implement` inside `workspace_lock(root)`. |
| 2 | High | `isolation.py`, `scheduler.py` | `prepare_task_workspace()` previously ran before `acquire_lease()` and force-removed unexpected non-worktree directories at `.research/worktrees/<tid>` via `shutil.rmtree()`. | `acquire_lease()` now executes **before** `prepare_task_workspace()` (releasing cleanly on error), and `prepare_task_workspace()` fails closed (`ResearchError`) without deleting unexpected directories. |
| 3 | High | `adapters.py`, `scheduler.py`, `cli.py` | Concrete adapters could authorize paid execution even when the agent registry specified `billing_mode="subscription_only"` or `spend_cap_usd=0.0`, and `AntigravityAdapter` could return `eligible=True` under `--allow-paid` without verifying a positive cap. | Added centralized fail-closed `_paid_mode_authorized(policy, agent_billing_mode, agent_spend_cap)` across all concrete adapters, propagated `agent_billing_mode` and `agent_spend_cap` via `AgentRunRequest`, `_refresh_agent_pool()`, and `agents doctor`. |
| 4 | High | `scheduler.py` | `autonomous_decision_policy="human_only"` did not block automatic `delegated_acceptance` when `supervision_required_capabilities` was empty, nor did exhausted supervision budgets always halt delegated acceptance consistently. | Blocked both deterministic `delegated_accepted` and AI-supervised `delegated_acceptance` whenever `autonomous_decision_policy == "human_only"` or supervision decision budget is exhausted, recording `awaiting_human_approval`. |
| 5 | High | `scheduler.py` | Repeated failing `review` or `supervise` attempts could spin across scheduler cycles because only `implement` attempts were bounded by `max_attempts_per_task`. | Bounded `role="review"` and `role="supervise"` attempts by `max_attempts_per_task` in `_collect_work_queue()` and escalated exhausted failures to `needs_human_decision=1` with a `decisions` audit record. |
| 6 | High | `policy.py`, `adapters.py` | Multiline PEM private key bodies emitted across streaming log lines and JSON-quoted credential strings (`"client_secret": "..."`, `"api_key": "..."`) could bypass single-line redaction. | Expanded `_SENSITIVE_PATTERNS` for single-line PEM headers and JSON-quoted credentials (preserving existing `[REDACTED-TOKEN]` placeholders) and added per-stream `pem_active` tracking in `run_streaming_subprocess()`. |
| 7 | High | `adapters.py` | `ClaudeCodeAdapter`, `AntigravityAdapter`, and `GeminiCLIAdapter` passed prompts via process CLI argv (`-p <prompt>`), exposing prompt text in process tables, and Claude usage-limit reset timestamps in `rate_limit_event.rate_limit_info.resetsAt` were not parsed. | Switched prompt delivery to `stdin` (`stdin_text=request.prompt`) across Claude/Antigravity/Gemini adapters and added `_extract_reset_at_from_events()` for structured UTC `resetsAt` extraction. |
| 8 | Medium | `runtime_state.py`, `scheduler.py` | Concurrent attempt completion could clear a newer quota cooldown recorded after an older attempt began. | Added `not_updated_after` guard to `mark_quota_available()` and passed `attempt_started_iso` captured before each attempt execution. |
| 9 | Medium | `adapters.py`, `scheduler.py` | Windows `_kill_process_tree()` did not terminate child trees (`taskkill /F /T /PID`), attempt timeouts were not capped by remaining window `deadline_dt`, and single-job waves did not poll `stop_requested` or `deadline_dt` while waiting. | Updated Windows `_kill_process_tree()` to use `taskkill /F /T /PID`, added `_effective_timeout_seconds(deadline_dt)`, and unified wave polling around `_await_futures()` to check `stop_requested` and `deadline_dt` and trigger `cancel_event`. |
| 10 | Medium | `adapters.py` | Synchronous `proc.stdin.write(stdin_text)` could deadlock subprocess execution on large prompts (>64 KB OS pipe buffer) if the child blocked writing stdout/stderr. | Moved `stdin_text` feeding into a daemon thread (`t_in`) joined on exit. |
| 11 | Medium | `checkpoint.py`, `supervision.py` | JSON `null` values in `note` or `rationale` could raise `AttributeError` when calling `.strip()` inside verdict/decision parsers. | Enforced `isinstance(..., str)` validation in `parse_review_verdict()` and `parse_supervisor_decision()`, failing closed to `"inconclusive"` / `"escalate_human"`. |

---

## Targeted Regression Tests Added

All 11 remediations are verified by dedicated tests in `tests/test_adapters.py` and `tests/test_scheduler.py`:
- `test_redact_sensitive_strips_credentials_emails_orgs_and_paths`
- `test_claude_and_codex_commands_never_include_unsafe_bypass_or_bare_flags`
- `test_paid_preflight_requires_both_policy_and_agent_opt_in`
- `test_claude_rate_limit_event_resets_at_and_streaming_redaction_and_large_stdin`
- `test_ambiguous_review_and_null_json_fields_fail_closed`
- `test_supervisor_parser_fails_closed_and_guardrails`
- `test_23_human_only_policy_blocks_delegated_acceptance`
- `test_24_failed_review_budget_exhausted_escalates_without_looping`
- `test_25_mark_quota_available_preserves_newer_cooldown`
- `test_26_prepare_task_workspace_refuses_to_delete_unexpected_directory`
- `test_27_non_git_workspace_serializes_implement_even_under_worktree_policy`
- `test_28_mid_attempt_stop_requested_cancels_active_worker`
