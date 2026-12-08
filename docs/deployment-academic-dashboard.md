# Deployment Guide: Connecting Your Academic Work Dashboard & Research Projects

This guide provides step-by-step instructions for connecting **AI Research Orchestrator** to an existing private GitHub Projects V2 Academic Work Dashboard and registering independent local research workspaces—without disrupting teaching, grants, service, or manually maintained issue descriptions and board fields.

---

## 1. Prerequisites

1. Install the latest package into your Python 3.10+ environment:
   ```bash
   python3 -m pip install --upgrade .
   research --version
   ```
2. Verify GitHub CLI authentication has `repo` and `project` scopes (or export a fine-grained `GITHUB_TOKEN` with Issues + Projects V2 read/write access):
   ```bash
   gh auth status
   export GITHUB_TOKEN="$(gh auth token)"
   ```

---

## 2. Initialize a Central Portfolio Hub

Keep a dedicated local directory (outside any public repository) as your central portfolio registry. Each individual research workspace remains authoritative for its own scientific records, prompts, and independent verification history.

```bash
mkdir -p ~/research-portfolio-hub
research --root ~/research-portfolio-hub init
```

---

## 3. Register Independent Research Projects

For each active research project workspace (which must already be initialized with `research init`):

```bash
research --root ~/research-portfolio-hub portfolio register <project-id> \
  --workspace /path/to/<research-workspace> \
  --name "<Display Name>" \
  --repo <owner>/<research-repo> \
  --journal "<Target Journal>" \
  --submission-status preparing \
  --priority 80 \
  --due 2027-03-01T00:00:00Z
```

Optional scientific milestones:

```bash
research --root ~/research-portfolio-hub portfolio milestone add <project-id> \
  --title "Complete editorial pass" \
  --due 2027-02-15T00:00:00Z
```

Verify the consolidated portfolio view (confirming AI-reviewed, delegated-accepted, and human-approved queues are separated):

```bash
research --root ~/research-portfolio-hub portfolio status
```

---

## 4. Inspect Your Existing GitHub Projects V2 Board ID & Field Names (Read-Only)

Find your ProjectV2 node ID (`PVT_...`) and exact field names without modifying anything:

```bash
gh project list --owner <your-github-username> --format json
gh project field-list <PROJECT_NUMBER> --owner <your-github-username> --format json
```

Record:
- Your dashboard repository slug: `<owner>/<academic-dashboard-repo>`
- Your ProjectV2 node ID: `PVT_...`
- The exact names of your existing `Category` field (to isolate `Research` from `Teaching`, `Grants`, `Service`, `Admin`, `Conference`), `Status` field and its option names, `Priority`, `Due Date`, and any optional Orchestrator-owned fields (`Lifecycle Phase`, `Editorial Status`, `Verification`, `AI Measured Tokens`).

---

## 5. Create a Privacy-Safe Dashboard Sync Configuration

Create a local file `~/research-portfolio-hub/dashboard-sync.json` (never commit this file to a public repository). Generate a unique 32-hex alias per bound task with `python3 -c "import uuid; print(uuid.uuid4().hex)"`.

```json
{
  "repository": "<owner>/<academic-dashboard-repo>",
  "allowed_repositories": [
    "<owner>/<academic-dashboard-repo>"
  ],
  "allow_public": false,
  "export_level": "project_metadata",
  "sync_mode": "manual",
  "project_fields_only": false,
  "field_ownership": {
    "priority": "github",
    "due": "github",
    "status": "orchestrator",
    "ai_execution_status": "orchestrator",
    "verification_status": "orchestrator",
    "lifecycle_phase": "orchestrator",
    "editorial_status": "orchestrator",
    "human_decision_required": "orchestrator",
    "usage_metrics": "orchestrator"
  },
  "research_scope": {
    "required_labels": ["research"],
    "excluded_labels": ["teaching", "grants", "service", "admin", "administrative", "conference"],
    "allowed_categories": ["research"],
    "excluded_categories": ["teaching", "grants", "service", "admin", "administrative", "conference"]
  },
  "import_authorized": false,
  "task_bindings": [
    {
      "project_id": "<project-id>",
      "task_id": "<LOCAL-TASK-ID>",
      "alias": "<32-hex-uuid>",
      "issue_number": 123,
      "authorize_title": false,
      "manage_issue_title": false,
      "project_fields_only": false,
      "deliverable_urls": []
    }
  ],
  "project": {
    "id": "PVT_...",
    "category_field": "Category",
    "status_field": "Status",
    "status_options": {
      "draft": "Backlog",
      "ready": "Ready",
      "running": "In Progress",
      "waiting": "Waiting",
      "review": "In Review",
      "approved": "Done"
    },
    "fields": {
      "priority": {"name": "Priority", "type": "number"},
      "due": {"name": "Due Date", "type": "date"},
      "lifecycle_phase": {"name": "Lifecycle Phase", "type": "text"},
      "editorial_status": {"name": "Editorial Status", "type": "text"},
      "verification_status": {"name": "Verification", "type": "text"},
      "usage_tokens": {"name": "AI Measured Tokens", "type": "number"}
    }
  }
}
```

### Key Safety Controls
- **Preserve existing issue descriptions & titles:** For existing issues bound via `issue_number`, Orchestrator keeps your original title (`manage_issue_title: false`) and splices only a delimited `<!-- aro-dashboard:<alias>:start --> ... <!-- aro-dashboard:<alias>:end -->` block into the body—leaving all human-written notes untouched. Set `"project_fields_only": true` if you want Orchestrator to update only ProjectV2 custom fields without touching the issue body at all.
- **Preserve manually maintained board fields:** Only fields explicitly mapped under `project.fields` AND owned by `"orchestrator"` in `field_ownership` are written. All other custom board fields remain untouched.
- **Coexistence with non-research work:** Items with `teaching`, `grants`, `service`, `admin`, `administrative`, or `conference` labels or `Category` values are strictly ignored.
- **Export permission levels:** Start with `"opaque_aliases"` (default) or `"aggregate_metrics"` / `"project_metadata"` on private dashboards. Public destinations require `"allow_public": true` and explicit `"public_approved_fields"`. Prompts, manuscripts, detailed reviews, credentials, and local paths are never exported.

---

## 6. Configure, Preview, and Apply First Sync

1. Save and validate the configuration:
   ```bash
   research --root ~/research-portfolio-hub dashboard configure \
     --config ~/research-portfolio-hub/dashboard-sync.json
   ```
2. Preview the exact sync plan (read-only; inspects conflicts, non-research exclusions, and computes a SHA-256 approval digest):
   ```bash
   research --root ~/research-portfolio-hub dashboard plan --format json
   ```
3. Verify the preview shows:
   - `conflicts: []` and `anomalies: []`
   - Expected `ignored_non_research_count`
   - Only intended `outbound_actions`, `project_actions`, and `inbound_updates`
4. Apply with the exact SHA-256 digest from the preview:
   ```bash
   research --root ~/research-portfolio-hub dashboard sync \
     --approve-digest <APPROVAL_DIGEST>
   ```
5. Re-run `research --root ~/research-portfolio-hub dashboard plan` to confirm 0 pending actions (idempotency check).

---

## 7. Enable Optional Local Usage Analytics & Dashboard

In your central hub or any registered workspace:

```bash
# Explicitly opt in to local CLI usage logs (read-only; conversation text is never stored)
research --root ~/research-portfolio-hub usage sources enable claude_code
research --root ~/research-portfolio-hub usage sources enable codex

# Import and verify deduplication
research --root ~/research-portfolio-hub usage import --source claude_code
research --root ~/research-portfolio-hub usage import --source codex

# Inspect summary and generate the self-contained local HTML dashboard
research --root ~/research-portfolio-hub usage summary --period weekly
research --root ~/research-portfolio-hub usage dashboard --output ~/research-portfolio-hub/usage-dashboard.html
# Or serve locally on loopback only (127.0.0.1):
research --root ~/research-portfolio-hub usage dashboard --serve --port 8765
```
