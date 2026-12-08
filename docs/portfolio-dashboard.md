# Academic Portfolio and GitHub Dashboard Integration

AI Research Orchestrator integrates with existing academic work dashboards (GitHub Issues and Projects V2) without replacing them or disrupting non-research responsibilities.

## Central Portfolio Registry

Register multiple independent research workspaces while keeping each workspace authoritative for its own scientific records, prompts, and independent verification history:

```bash
research portfolio register paper-alpha --workspace /path/to/paper-alpha --repo org/paper-alpha --journal "Target Journal" --priority 85
research portfolio milestone add paper-alpha --title "Complete editorial pass" --due 2027-01-20T00:00:00Z
research portfolio list
research portfolio status
research portfolio report --format json --output portfolio-report.json
```

Portfolio views group projects by lifecycle phase and surface active/completed AI tasks, tasks waiting for quota recovery, tasks blocked by insufficient capabilities, researcher decisions required, editorial queues, upcoming milestones/deadlines, and portfolio-wide AI usage.

- **Explicit acceptance distinction:** AI-reviewed, delegated-accepted, and human-approved tasks are always shown separately.
- **No misleading completion percentages:** Scientific completion percentages are intentionally omitted because task counts do not measure proof soundness or publication readiness.

## Configurable GitHub Dashboard Sync

Extend the existing `github_sync` architecture with configurable export permissions, field-level ownership, coexistence filtering, and preview-and-approve SHA-256 digests:

```bash
research dashboard configure --config examples/dashboard-sync.json
research dashboard plan
research dashboard sync --approve-digest <SHA256_DIGEST>
```

### Export Permission Levels (Privacy-Preserving Default)

| Level | Exported Content |
|---|---|
| `opaque_aliases` *(default)* | Opaque 32-hex aliases and workflow statuses only |
| `aggregate_metrics` | Above + aggregate task progress counts and aggregate usage metrics |
| `project_metadata` | Above + lifecycle phase, editorial stage, verification status, human-decision flag, target journal, submission status |
| `authorized_deliverables` | Above + explicitly authorized task titles (`authorize_title: true`) and approved `https://` deliverable URLs |

- Public destinations default to `opaque_aliases` and refuse higher levels unless `public_approved_fields` explicitly authorizes non-sensitive fields.
- Prompts, manuscript contents, detailed reviews, private research results, credentials, and local filesystem paths (`file://`, home paths) are **never** exported.

### Field Ownership, Conflicts & Human-Gated Safeguards

- Configure `field_ownership` (default: GitHub owns `priority` and `due`; Orchestrator owns `status`, `ai_execution_status`, `verification_status`, `lifecycle_phase`, `editorial_status`, `human_decision_required`, and `usage_metrics`).
- Detects concurrent updates, stale plans, deleted remote issues, identity mismatches, and human-gate violations (closing a GitHub issue can **never** silently approve a local task or bypass lifecycle transitions).
- Authorized imported research issues are created strictly as `draft` tasks tagged as untrusted external data; arbitrary GitHub issue text is never executed or treated as a trusted prompt.

### Coexistence with Non-Research Responsibilities

Issues or project items labeled or categorized as `teaching`, `grants`, `service`, `admin`, `administrative`, or `conference` (or missing required research labels) are strictly ignored—never imported, modified, or executed.

### Academic Editorial Integration

Researchers can explicitly initiate an editorial pass for any registered workspace:

```bash
research dashboard trigger-editorial paper-alpha --researcher pi --pass-type prose
```

This delegates to the workspace's authoritative editorial module and enforces all human-gated lifecycle transitions and scientific preservation checks.
