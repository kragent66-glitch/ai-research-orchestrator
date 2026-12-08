# Architecture Overview

AI Research Orchestrator is a zero-dependency Python 3.10+ package split into two cooperating standard-library modules: `research_orchestrator` (`research` CLI) and `researchproof` (`researchproof` / `research proof` CLI).

## Module Boundaries

```
src/
├── research_orchestrator/
│   ├── cli.py          # Argparse entrypoint; dispatches core, autonomous, privacy, github, and proof commands
│   ├── store.py        # Transactional SQLite workspace (.research/state.sqlite3) and Git ignore guard
│   ├── policy.py       # Subscription-only & paid opt-in policy, capability constants, and redaction
│   ├── runtime_state.py# Additive SQLite scheduler tables, task DAG, leases, capacity cooldowns, decisions
│   ├── adapters.py     # Claude/Codex/guarded Google adapters, stdin streaming runner, error classifiers
│   ├── isolation.py    # Git worktree/branch management, snapshot preservation, and conflict detection
│   ├── checkpoint.py   # Machine-evidence vs AI-report checkpoint extraction and verification prompts
│   ├── supervision.py  # Read-only AI supervisor prompt & fail-closed decision parser
│   ├── scheduler.py    # Capability-aware scheduling, failover, delegated acceptance, bounded review loop
│   ├── editorial_state.py    # Additive lifecycle phases & editorial pass SQLite tables
│   ├── editorial_standards.py# 4-layer writing standards, verbatim Markdown import & locked integrity rules
│   ├── editorial_analysis.py # 10-dimension assessment, section slicing, preservation diff & PDF check
│   ├── editorial.py          # Editorial workflow orchestration, baselines, deliverables & acceptance gates
│   ├── usage_state.py        # Additive usage ledger, quota events, budgets, and opt-in external source state
│   ├── usage_importers.py    # Authorized opt-in external importers (Claude Code, Codex, Gemini, web exports)
│   ├── usage_analytics.py    # Usage reports, optimization insights, JSON/CSV export, and local HTML dashboard
│   ├── portfolio_state.py    # Central multi-workspace portfolio registry, milestones, and dashboard item links
│   ├── portfolio.py          # Cross-workspace portfolio views, acceptance queues, and editorial pass triggers
│   ├── dashboard_sync.py     # Configurable GitHub Issues/Projects V2 sync with field ownership & coexistence
│   ├── reporting.py    # Overnight report synthesis without fabricated quota or completion claims
│   ├── privacy.py      # Heuristic publication scanner (secrets, user paths, emails, DB companions)
│   ├── github_state.py # OS file lock (github-sync.lock) and local github_issues association table
│   └── github_sync.py  # Opt-in one-way GitHub REST + GraphQL status exporter with SHA-256 approval digests
└── researchproof/
    └── cli.py          # File-backed SHA-256 claim & evidence review ledger with exclusive writer lock
```

## Local Workspace Data Model (`.research/state.sqlite3`)

- **`tasks`**: `id`, `title`, `project`, `objective`, `acceptance`, `due`, `status` (`draft`, `ready`, `running`, `waiting`, `review`, `approved`), `revision`, `handoff_id`, `owner`, `updated`.
- **`prompts`**: `(task, revision)` primary key preserving exact UTF-8 prompt body, `author`, `created`.
- **`handoffs`**: `id`, `task`, `revision`, `agent`, validated JSON `body`, `created`.
- **`reviews`**: `id`, `task`, `revision`, `handoff_id`, `reviewer`, `decision` (`pass`, `fail`, `inconclusive`), `note`, `created`.
- **`events`**: append-only audit trail of local state transitions.
- **`github_issues`** *(created on first GitHub reconciliation/adoption)*: `(repo_id, alias)` primary key storing `phase` (`ready`, `pending`, `bound`), `attempt`, `number`, `node_id`.

All store mutations use `BEGIN IMMEDIATE` SQLite transactions with `PRAGMA foreign_keys=ON` and rollback on exception.

## Data Flow & Privacy Boundary

```mermaid
flowchart LR
    Local["Local Workspace (.research/state.sqlite3)"] -->|"Core CLI (offline)"| Reports["status / resume / weekly-report / history"]
    Local -->|"Only (id, status)"| Sync["github_sync (plan -> SHA-256 digest -> apply)"]
    Sync -->|"Opaque alias + state only"| GH["GitHub REST Issues & GraphQL ProjectV2"]
    Evidence["Claim Evidence Files"] -->|"SHA-256 fingerprints"| Proof["ResearchProof Ledger (claims.json)"]
    Staging["Public Staging Dir"] -->|"Read-only scan"| Scan["privacy-scan"]
```

- **Local-only by default:** Core workflow commands, `weekly-report`, `privacy-scan`, and `researchproof` never open network sockets.
- **Explicit export boundary:** `github_sync` reads `store.sync_states()` (only `id` and `status`), maps selected task IDs to local 32-hex UUID aliases, and never transmits titles, prompts, handoffs, blockers, reviewer notes, or evidence paths.
