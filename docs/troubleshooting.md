# Troubleshooting & Recovery

## Core CLI errors

### `Only ready/waiting tasks can be started; save a handoff before switching agents`
- **Cause:** The task is currently `running` under another agent label, or is already in `review` / `approved`.
- **Fix:**
  - If an agent was interrupted while `running`, record a `waiting` handoff as that agent first, then start the next agent.
  - If the task is `review` or `approved` and needs changes, save a new prompt revision (`research prompt save ...`) to reopen it to `ready`.

### `Only the assigned running agent can record a handoff`
- **Cause:** The `"agent"` field in your handoff JSON does not match the current `owner` recorded by `task start` (compared case-insensitively after trimming).
- **Fix:** Check `research status` to see the current owner, or update `"agent"` in your handoff JSON if you are closing out that owner's session.

### `Review handoff requires uncommitted_changes = 'none'`
- **Cause:** You submitted `"status": "review"` without explicitly setting `"uncommitted_changes": "none"`.
- **Fix:** Verify your working tree is clean (`git status`), commit or stash changes if appropriate, and set `"uncommitted_changes": "none"` in the handoff JSON.

### `Reviewer identifier matches an implementation agent`
- **Cause:** The `--reviewer` label matches an agent that submitted a handoff in the current prompt revision.
- **Fix:** Have a separate reviewer inspect the deliverables and run `verify` with their own distinct reviewer label.

### `Approval requires at least one current pass and no current fail/inconclusive`
- **Cause:** Either no passing review exists for the current `handoff_id` and `prompt_revision`, or another reviewer's latest decision is `fail` or `inconclusive`.
- **Fix:** Inspect `research resume <TASK_ID>`. Address any `fail`/`inconclusive` findings (either via a superseding review by that reviewer if clarified, or via a new `prompt save` revision for rework).

---

## Workspace Git & Privacy Warnings

### `Warning: Git already tracks files under .research/. Ignore rules do not protect tracked files.`
- **Cause:** Someone previously ran `git add` (or `git add -f`) on files inside `.research/` before `.research/.gitignore` protected them.
- **Fix:** Inspect locally with `git ls-files -- .research/`. If no sensitive data was pushed yet, untrack them safely with `git rm --cached -r .research/` (keeping the local files on disk). If already pushed to a remote, rotate any exposed tokens and consult your institution/maintainer about history cleanup.

---

## ResearchProof Errors

### `status: stale` in `research proof audit`
- **Cause:** An evidence file's SHA-256 fingerprint or the claim statement/evidence list changed after the last review was recorded.
- **Fix:** Re-inspect the updated evidence and record a fresh review decision (`research proof record ...`).

### `Another review writer holds the ledger lock; inspect before retrying`
- **Cause:** A sibling lock file `.<ledger>.researchproof-lock` exists (either another writer is active or a prior process crashed mid-write).
- **Fix:** Confirm no other `researchproof` process is running, inspect the ledger JSON for integrity, remove the stale lock file only after confirming no active writer, reload, and retry.

---

## GitHub Synchronization Errors

### `Cannot acquire workspace sync lock; check for an active writer`
- **Cause:** Another `research github apply` or `reconcile` process is currently running against `.research/github-sync.lock`.
- **Fix:** Wait for the other command to exit. Do **not** delete `github-sync.lock` while another writer may be running; the OS automatically releases the lock on process exit.

### `issue_action: reconcile` (`unknown` or `pending`)
- **Cause:** Either the alias has never been reconciled in `.research/state.sqlite3`, or a previous `POST /repos/.../issues` was interrupted before the local binding could be saved.
- **Fix:** Inspect the target repository's issues (including closed issues) on GitHub first:
  - If the issue exists, bind it explicitly with:
    `research --root . github reconcile --config CONFIG --repository-id ID --alias ALIAS --issue-number N --node-id NODE_ID`
  - If you have verified no issue exists, confirm absence (passing `--attempt ATTEMPT_ID` if `association` is `pending`):
    `research --root . github reconcile --config CONFIG --repository-id ID --alias ALIAS --confirm-absent`
  - Then run `research --root . github plan` to inspect the fresh digest before `apply`.

### `Managed issue #N was edited; inspect and restore its managed fields`
- **Cause:** The GitHub issue's title or managed body text was manually altered, or it was closed.
- **Fix:** Inspect issue `#N` on GitHub. Restore the canonical title (`Research task <alias>`) and body format (or reopen if closed) before re-running `github plan`.

### `New project item is not yet visible; generate a fresh plan`
- **Cause:** GitHub's GraphQL `ProjectV2.items` query can exhibit brief read-after-write lag immediately after `addProjectV2ItemById`. The adapter fails closed so it will not overwrite a status it has not verified.
- **Fix:** Wait 2–5 seconds and run `research --root . github plan --config CONFIG`. Confirm the item now appears (`project_action: "set"` with no duplicate), then apply the fresh digest.

### `Managed issue is closed; resolve manually` after reopening an issue on a Projects V2 board
- **Cause:** Default Projects V2 boards enable built-in `Item closed` and `Auto-close issue` workflows on GitHub's built-in `Status` field. Closing the issue can move `Status` to `Done`, and subsequent board actions can re-close the reopened issue.
- **Fix:** Clear or reset GitHub's built-in `Status` field (or disable the `Item closed` / `Auto-close issue` workflows in your Projects V2 settings) before reopening the issue and re-running `github plan`.
