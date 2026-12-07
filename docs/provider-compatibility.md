# Provider Compatibility & Feasibility Matrix (Milestone A)

**Scope & Verification Basis:** Assessment of officially documented non-interactive automation interfaces, billing enforcement, quota sharing, and safety constraints as inspected locally on macOS (`claude 2.1.326`, `codex-cli 0.172.0`) and against official vendor CLI help/documentation. Capabilities not directly observed locally are explicitly separated from assumptions.

> [!IMPORTANT]
> This matrix assumes subscription-only execution (`max_additional_spend_usd = 0.0`). `ai-research-orchestrator` never uses unofficial endpoints, never extracts authentication tokens, never automates browser interfaces, and never rotates accounts to evade limits.

---

## 1. Local Environment Snapshot (Observed Facts)

| Provider / CLI | Local Binary Status | Auth Preflight Observed | Default Scheduler Adapter Status |
|---|---|---|---|
| **Claude Code (`claude`)** | Installed (`2.1.326`) | `claude auth status` JSON reports `loggedIn=true`, `authMethod="claude.ai"`, `apiProvider="firstParty"`, subscription tier set | **Enabled by default** |
| **OpenAI Codex (`codex`)** | Installed (`codex-cli 0.172.0`) | `codex login status` reports `Logged in using ChatGPT` | **Enabled by default** |
| **Google Antigravity (`agy`)** | **Not installed** on host `PATH` or app paths (`~/.gemini/antigravity-cli/settings.json` absent; `~/.gemini/config/config.json` lacks credit opt-out flags `useAiCredits: false` / `useG1Credits: false`) | Cannot verify auth or safe subscription-only settings without `agy` installed and explicit credit opt-outs configured | **Disabled by default** |
| **Gemini CLI (`gemini`)** | **Not installed** on host `PATH` (`~/.gemini/settings.json` absent) | Cannot verify interactive OAuth vs free-tier/API billing non-interactively | **Disabled by default** |

Conflicting API/cloud-billing environment variables (`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY`, `CODEX_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_CLOUD_PROJECT`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`) were confirmed **UNSET** on the host.

---

## 2. Detailed Compatibility Matrix

| Dimension | Claude Code (`claude`) | OpenAI Codex (`codex`) | Google Antigravity (`agy`) | Gemini CLI (`gemini`) |
|---|---|---|---|---|
| **Non-interactive execution** | **Verified locally (`claude --help` + stdin test):** `claude -p --output-format stream-json --verbose` reading prompt via `stdin` (avoids argv exposure) | **Verified locally (`codex exec --help`):** `codex exec -C <dir> -` (prompt via stdin) | **Docs only (not locally installed):** `agy -p --output-format stream-json` reading prompt via `stdin` | **Docs only (not locally installed):** `gemini -p --output-format stream-json` reading prompt via `stdin` |
| **Machine-readable output & streaming** | **Verified locally:** `--output-format json` or `stream-json` (requires `--verbose` with `-p`) | **Verified locally:** `--json` emits JSONL events; `-o` writes final message | **Docs only:** `--output-format json` or `stream-json` (NDJSON) | **Docs only:** `--output-format json` or `stream-json` |
| **Session IDs & resumption** | **Verified locally:** `--session-id <uuid>`, `-r/--resume [value]`, `--continue` | **Verified locally:** `codex exec resume <session_id> [prompt] --json` | **Docs only:** conversation ID in JSON metadata; resume support varies | **Docs only:** session checkpoints where configured |
| **Authentication mechanisms** | `claude auth status` JSON (`claude.ai` OAuth subscription vs API key / Bedrock / Vertex) | `codex login status` (`Logged in using ChatGPT` vs `codex login --with-api-key`) | Interactive login / OAuth via Antigravity account | Google OAuth login, Gemini Code Assist license, or `GEMINI_API_KEY` |
| **Subscription-only verification** | **Strong local signal + caveat:** CLI confirms `authMethod == "claude.ai"` and `apiProvider == "firstParty"` | **Moderate local signal + caveat:** CLI confirms `Logged in using ChatGPT` | **Partial (config guard needed):** must verify `useAiCredits: false` & `useG1Credits: false` if configured | **Weak non-interactive signal:** no machine-readable auth preflight equivalent verified locally |
| **Conflicting billing / API override risks** | `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, or **`--bare`** (forces API key auth!) | `OPENAI_API_KEY`, `CODEX_API_KEY` | `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_CLOUD_PROJECT`, or `useAiCredits: true` | `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_CLOUD_PROJECT` |
| **Server-side overage / hidden charge caveat** | Account-level **Usage Credits ("extra usage")** on `claude.ai` cannot be reliably detected or disabled via local CLI flags | ChatGPT Plus/Pro **purchased extra credits** cannot be verified locally via `codex login status` | `useAiCredits` / `useG1Credits` settings; server-side credit balance not verifiable pre-flight | Consumer **Google AI Pro** web plan may receive restricted developer CLI free-tier quotas rather than paid tier |
| **Usage-limit error formats** | JSON/NDJSON `"rate_limit_error"`, `"rate_limit_exceeded"`, or text `"hit your session limit"` / `"weekly limit"` | JSONL `turn.failed` / `error` with `plan_limit_reached`, `rate_limited`, `rate_limit_exceeded`, `insufficient_quota`, `429` | Docs: quota/rate-limit JSON error when baseline plan quota exhausted | Docs: `RESOURCE_EXHAUSTED` (`429`), quota/rate-limit JSON error |
| **Exit codes** | `0` success; nonzero (`1`) on fatal failure / usage limit | `0` success; nonzero (`1`) on fatal failure / `turn.failed` | `0` success; nonzero on failure (not verified locally) | Docs: `0` success, `1` API/general error, `42` `FatalInputError`, `53` `FatalTurnLimitedError` |
| **Quota visibility & reset time** | Remaining quota not exposed in headless `-p`; stream-json emits structured `rate_limit_event` (`rate_limit_info.resetsAt` epoch UTC) extracted when usage limits trigger | Remaining subscription quota not exposed in `codex exec`; `Retry-After` or reset phrasing may appear | Interactive `/usage` or `agy --print /usage --output-format json` per docs (unverified locally) | Docs: daily quotas often reset midnight Pacific Time, not always included in error text |
| **Permission & sandbox flags** | **Verified locally:** `--permission-mode acceptEdits|plan|dontAsk`, `--permission-prompts none`, `--tools`. **Refuse** `--dangerously-skip-permissions` | **Verified locally:** `-s workspace-write|read-only`, `--approve-for-me`, `--skip-git-repo-check`. **Refuse** `--dangerously-bypass-approvals-and-sandbox` | Docs: `--mode accept-edit`, `--sandbox` | Docs: read-only / approval flags |
| **Cancellation & duration control** | Process-group termination (`SIGINT`/`SIGTERM`/`SIGKILL` on POSIX group); `--max-budget-usd` applies to API calls | Process-group termination (`SIGINT`/`SIGTERM`); OS timeout enforced by scheduler | OS process-group termination + scheduler timeout | OS process-group termination + scheduler timeout |
| **Automatic model fallback** | `--fallback-model` supported (same provider subscription/account if no API key set) | Configured via `~/.codex/config.toml` or `-m` | Managed by Antigravity CLI config | Managed by Gemini CLI model routing |
| **Shared quota groups** | **`anthropic-claude-subscription`** (shared across Claude Web, Desktop, Claude Code under same account) | **`openai-chatgpt-subscription`** (shared across ChatGPT Web and Codex under same account) | **`google-ai-subscription`** (shared across Antigravity IDE, `agy`, Google AI plan under same account) | **`google-ai-subscription`** (may also share Google AI / Code Assist quotas depending on login) |
| **Automation & ToS caveats** | Standard `claude -p` scripting supported; avoid retry storms/quota circumvention; `--bare` drops OAuth | Standard `codex exec` CI/automation supported; respect plan usage limits | **Caution:** consumer plans can trigger automated abuse detection on unattended background polling loops | **Caution:** consumer plans often map CLI traffic to free-tier caps; enterprise automation typically expects Gemini Code Assist or paid API |

---

## 3. Verified Facts vs. Assumptions

### Directly Verified on This Host
1. `claude 2.1.326` supports `-p` reading prompts via `stdin` (`--output-format stream-json --verbose`), `--resume`, `--permission-mode`, `--permission-prompts none`, `--tools`, `--disallowedTools`, emits structured `rate_limit_event` (`rate_limit_info.resetsAt`, `overageEnabled`, `overageStatus`), and `claude auth status` JSON output.
2. **Privacy observation:** `claude auth status` prints personal `email`, `orgId`, `orgName`, and local user paths (`projectsDirectory`, `configDirectory`). The scheduler parses these fields in memory to validate billing mode and **never persists, logs, or displays** them. Streaming log writers also mask multiline PEM private key bodies and JSON-quoted secret fields.
3. `codex-cli 0.172.0` supports `codex exec --json -C <dir> -s workspace-write|read-only --skip-git-repo-check -`, `codex exec resume <session_id>`, and `codex login status` returning `"Logged in using ChatGPT"`.
4. `agy` and `gemini` binaries are not installed locally (`~/.gemini/antigravity-cli/settings.json` and `~/.gemini/settings.json` are absent, and `~/.gemini/config/config.json` contains no `useAiCredits=false` / `useG1Credits=false` safeguards). Safe subscription-only billing and non-interactive automation cannot be verified locally, so both adapters remain **disabled by default**.

### Provider Uncertainties & Explicit Safeguards
1. **Server-side overage credits cannot be blocked locally:** Neither `claude auth status` nor `codex login status` reports whether server-side extra-usage credits are enabled on your web account. Researchers must verify `claude.ai` Usage Credits / ChatGPT extra credits are disabled in account billing settings if `$0` additional charges are mandatory.
2. **Shared quotas across desktop/web tools:** Triggering a usage limit in `claude` or `codex` places the entire shared **`quota_group`** (`anthropic-claude-subscription` or `openai-chatgpt-subscription`) into cooldown—not merely one CLI process.
3. **Why `antigravity` and `gemini` are disabled by default:** Because neither binary is installed locally and Google consumer subscriptions carry stricter ToS / abuse-detection ambiguity for unattended background loops (plus weaker non-interactive billing preflight in `gemini`), both adapters ship disabled (`enabled=0`). Enabling them requires installing the CLI, verifying subscription billing and safe config settings (`useAiCredits: false`), and explicitly opting in via `research agents configure`.
