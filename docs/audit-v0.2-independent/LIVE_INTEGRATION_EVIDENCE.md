# Disposable Live GitHub Integration Evidence

**Status: PASSED**  
**Executed:** 2026-12-06T17:03:02Z to 2026-12-06T17:05:17Z UTC  
**Candidate Tested:** Clean-room wheel (`0.2.0a1` checkpoint, functionally identical codebase to `0.2.0`) built from `feature/github-sync-v0.2` (`664eedaa1de581c828951970b1a1f8648eb784f2`)  
**Authorized Disposable Repository:** Owner-authorized dedicated private disposable repository (owner type `User`, `private: true`, `visibility: private`, `has_issues: true`; private identifier omitted from public records)  
**Authorized Disposable Board:** Owner-authorized dedicated private Projects V2 board (`public: false`, dedicated single-select field `Research status` with options `draft`, `ready`, `running`, `waiting`, `review`, `approved`; private node IDs omitted from public records)

All task titles, objectives, prompts, agents, and aliases were synthetic (`DEMO-1`–`DEMO-4` mapped to fresh UUID hex strings). No real research repositories or existing private academic boards were accessed or modified. No credentials were written to disk or output.

## Observed Results

| Check | Outcome | Sanitized Observation |
|---|---|---|
| Allowlist enforcement | **PASS** | Omitting repository from `allowed_repositories` aborted locally (`not explicitly allowed`) with zero API calls. |
| Dry-run plan & redaction | **PASS** | Two consecutive `github plan` calls returned identical SHA-256 digests (`public: false`, `association: unknown`, `issue_action: reconcile`); local `SECRET_*` strings and task IDs absent; 0 remote mutations. |
| Reconcile & issue creation | **PASS** | `github reconcile --confirm-absent` set `ready`; `github apply` created open issue `#4` with canonical title/marker/`ready` body and empty labels/assignees/milestone. |
| Idempotency & stale approval | **PASS** | Re-plan showed `issue_action: none`; applying no-op digest created no duplicate. Starting `DEMO-1` (`running`) caused stale digest to fail (`Plan changed`); fresh digest updated `#4` to `running` while keeping it open. |
| Projects V2 membership & status | **PASS** | `github plan` resolved `project.public: false` and all 6 option IDs (`add_and_set`). Immediate reread after `addProjectV2ItemById` hit GitHub GraphQL read-after-write lag and failed closed (`New project item is not yet visible; generate a fresh plan`), leaving the item added without duplicate. Fresh `plan` + `apply` converged (`set` -> `running`), then synced `approved` with `#4` still open. |
| Manual issue edits & durable binding | **PASS** | Editing title only, removing marker from body, removing **both** title and marker, and closing `#4` each blocked `github plan` while still identifying `#4` via local `github_issues` without proposing a duplicate. |
| Projects V2 conflicts | **PASS** | Archiving the board item blocked `github plan` (`archived`). Adding a 7th option (`external-triage`) and assigning it blocked `github plan` (`Unmapped project status`). Restoring the 6-option field and `approved` option converged cleanly (`none`/`none`). |
| Legacy adoption | **PASS** | Canonical issue `#5` created directly via REST was detected as `association_action: adopt` and bound in SQLite (`phase='bound'`) on `apply` with zero writes or duplicates. |
| Pending-create explicit binding | **PASS** | Simulated crash (`phase='pending'`) paired with edited issue `#6` blocked with `association: pending` / `issue_action: reconcile`; `github reconcile --issue-number 6 --node-id ...` bound `#6`, enforced edit conflict until canonical text was restored, then converged. |
| Pending-create absent confirmation | **PASS** | Simulated crash (`phase='pending'`) rejected `--confirm-absent` without matching `--attempt`, accepted matching `--attempt`, and cleanly created issue `#7`. |
| Local OS writer lock | **PASS** | Holding `.research/github-sync.lock` in a child process blocked both `github apply` and `github reconcile` (`Cannot acquire workspace sync lock`) with zero writes, and released cleanly on exit. |
| Final remote inventory | **PASS** | Disposable repository had exactly 4 open synthetic issues (`#4`, `#5`, `#6`, `#7`; plus 3 closed synthetic issues from prior harness setup runs); disposable board had `public: false` and 1 active item on `#4`. |

## Real-World GitHub API Observations

1. **Eventual consistency (read-after-write lag):**
   - REST `GET /repos/{owner}/{repo}/issues?state=all` lagged `POST /issues` by ~3–8 seconds before listing newly created issues.
   - GraphQL `ProjectV2.items` lagged `addProjectV2ItemById` in `github apply`, triggering the documented fail-closed message (`New project item is not yet visible; generate a fresh plan`). Running `github plan` + `github apply` again converged cleanly without duplicating the board item.
2. **Default Projects V2 built-in workflows:**
   - Newly created Projects V2 boards enable built-in `Item closed` and `Auto-close issue` workflows on GitHub's built-in `Status` field (`Todo` / `In Progress` / `Done`). When testing manual issue close/reopen on a boarded item, `Item closed` sets built-in `Status = Done`, and unarchiving later triggers `Auto-close issue` unless built-in workflows are disabled or `Status` is cleared. Dedicated single-select fields (`Research status`) are unaffected by those built-in rules, matching the guidance in [github-sync.md](../github-sync.md).
3. **Auth / token scope observation:**
   - Executed under a `User`-owned repository and Projects V2 board using GitHub CLI OAuth (`repo`, `project`, `read:org` scopes). As noted in [GITHUB_API_COMPATIBILITY.md](GITHUB_API_COMPATIBILITY.md), GitHub fine-grained PATs do not currently support user-owned Projects V2 boards; user-owned board synchronization requires classic `project` (+ `repo` for private repos) or an appropriately scoped app/OAuth token.
