# Usage Analytics and Subscription Management

AI Research Orchestrator provides a local-first, privacy-preserving usage ledger, opt-in external usage importers, scheduler budget integration, optimization analytics, and a self-contained local HTML dashboard.

## Verified Provider Usage Sources

External usage imports are **disabled by default** and must be explicitly enabled (`research usage sources enable <source>`) or authorized per command (`--allow-external`). Only official local logs or user-supplied official data exports are read; browser scraping and credential inspection are never performed.

| Source | Provider / Platform | Official Source | Token Accuracy | Deduplication |
|---|---|---|---|---|
| `orchestrator` | All configured adapters (`orchestrator_cli`) | Built-in `execution_attempts` + `usage_records` | `provider_measured` when emitted, else `unavailable` | Idempotent `orch:attempt:<id>` |
| `claude_code` | Anthropic / CLI | `~/.claude/projects/*/*.jsonl` (usage fields only) | `provider_measured` | Streaming lines deduplicated by `(sessionId, requestId)`; skips sessions already tracked by Orchestrator |
| `codex` | OpenAI / CLI | `~/.codex/sessions/**/*.jsonl` | `provider_measured` | Prefers per-response `token_usage_record` (`response_id`); computes strict deltas for cumulative `token_count` snapshots; skips Orchestrator sessions |
| `gemini_cli` | Google / CLI | Official Gemini CLI chat/telemetry JSON or JSONL | `provider_measured` when present, else `unavailable` | Deduplicated by `(sessionId, message_id)` |
| `antigravity` | Google / IDE | No public local token-accounting log; accepts authorized normalized JSON/JSONL via `--path` | `unavailable` unless normalized export provided | Deduplicated by `dedupe_key` |
| `chatgpt_web` | OpenAI / Web | Official `conversations.json` or `.zip` export | `unavailable` by default; `locally_estimated` (`chars_div_4_heuristic`) only with `--estimate-tokens` | Deduplicated by conversation ID; message text discarded immediately |
| `claude_web` | Anthropic / Web | Official `conversations.json` or `.zip` export | `unavailable` by default; `locally_estimated` (`chars_div_4_heuristic`) only with `--estimate-tokens` | Deduplicated by conversation UUID; message text discarded immediately |
| `generic_json` / `manual` | Any | User-supplied JSON, JSONL, or CSV | Preserves declared accuracy | Deduplicated by `dedupe_key` |

## Accuracy and Uncertainty Guarantees

- Every record explicitly declares `token_accuracy`: `provider_measured`, `locally_estimated`, `manual_reported`, or `unavailable`.
- Missing telemetry is stored and exported as `null` (JSON) or empty string (CSV) — **never coerced to `0`**.
- **Token counts and provider subscription quota consumption are distinct quantities.** Orchestrator never infers remaining subscription capacity from token counts.
- Additional expenditure is reported as `unknown` unless verifiable; subscription-only safeguards remain strictly enforced.

## Scheduler Budget Integration & Capability Safety

Budgets (`research usage budget set`) support token, request, and execution-time limits across `global`, `quota_group`, `agent`, `project`, and `task_type` scopes over `daily`, `weekly`, `monthly`, or `run` windows, with actions `warn`, `pause_non_critical`, or `block_low_priority`.

**Critical invariant:** Budgets never cause the scheduler to silently substitute an insufficiently capable agent for complex scientific tasks (such as `advanced_mathematical_reasoning`). If a capable agent is paused by a budget and no equally capable agent is eligible, the task waits rather than downgrading.

## CLI Reference

```bash
# Inspect supported external sources and enable opt-in import
research usage sources list
research usage sources enable claude_code
research usage import --source claude_code

# Summarize usage across periods and categories
research usage summary --period weekly
research usage summary --period custom --since 2026-12-01T00:00:00Z --format json

# Configure budgets and inspect optimization insights
research usage budget set --scope agent --value claude --period daily --max-tokens 250000 --action warn
research usage optimize --period monthly

# Export sanitized JSON/CSV and generate or serve the local-first HTML dashboard
research usage export --format json --output usage-summary.json
research usage export --format csv --output usage-records.csv
research usage dashboard --output usage-dashboard.html
research usage dashboard --serve --port 8765   # binds strictly to 127.0.0.1
```

## Privacy

Raw research prompts, manuscript contents, diffs, authentication tokens, and personal home directory paths are never collected into the usage ledger, exports, or local dashboard.
