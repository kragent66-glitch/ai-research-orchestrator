# Workflow and data reference

Workspace state is a SQLite database in `.research/`, selected with `research --root PATH`. Commands transact against one local database. Keep backups using an SQLite-aware backup method while no commands are active; do not copy a live database during writes. v0.1 has no import, synchronization, migration or multi-host support. The CLI serializes writes with SQLite transactions; simultaneous agents may still edit external artifacts and must coordinate separately.

## Task state

- `draft`: objective and acceptance criteria exist; no prompt.
- `ready`: a new prompt revision is available.
- `running`: an agent label is assigned. An additional running handoff can record progress. To switch agents or revise the prompt, first record a waiting/review handoff.
- `waiting`: an interrupted or deferred session; blocker required. A follow-up timestamp is optional, and must contain an offset or Z.
- `review`: recorded deliverables ready for review; explicitly state `uncommitted_changes` as `none` (the CLI does not check Git). Reviewers must target the current handoff ID.
- `approved`: a researcher label explicitly accepted the current review handoff after at least one current passing review and no current failing or inconclusive review. A new prompt reopens the task.

`prompt save` creates a new revision and resets the active handoff/review context. Old records remain accessible with `history`. Prompts are preserved as UTF-8 text without trimming or newline conversion. The database is editable by anyone with sufficient filesystem access: history is not a tamper-evident log. A reviewer can supersede their own decision with a new review while the task is in review. To reconsider an approved task, save a new revision and repeat the workflow. IDs are case-sensitive; reviewer and agent labels are compared with trimmed case-folding. Identity verification and actual independence are outside the software's scope.

## Handoff JSON

See `templates/handoff.json`. Required nonempty string fields: `agent`, `last_action`, `remaining_work`, `continuation_prompt`, `expected_deliverables`, `next_action`. Also required: integer `prompt_revision` >= 1 and `status` (`running`, `waiting`, `review`). `blocker` is required for waiting; `uncommitted_changes` must explicitly equal `none` for review. Optional fields (strings): `branch`, `base_commit`, `commit`, `pr`, `working_directory`, `commands`, `outputs`, `tests`, `blocker`, `next_agent`, `uncommitted_changes`; `resume_at` is an ISO-8601 timestamp with timezone or null. Optional strings can be omitted or null. Unknown fields and duplicate JSON keys are rejected. Never record secrets in commands or paths. Use workspace-relative paths where possible.

## Review and proof audit

Task verification records a supplied decision for a handoff; it does not inspect external files. Run `research proof audit PATH --require-human` separately to check that claim reviews match their listed evidence files. An artifact may change without a new handoff; re-audit and record a new revision if anything material changes. Review labels and approval identities are self-reported, not authenticated.

## Reporting

`weekly-report --days 14 --stale-days 7` includes open tasks, deadlines through the next 14 days (including overdue), waiting tasks, due waiting follow-ups, tasks in review, and tasks not updated for at least seven days. Unknown dates remain null. It does not read GitHub, calendars or funding feeds. `status` shows the current state and next recorded action; review decisions and metadata are available in JSON. No notification scheduling is provided.

Exit status: 0 for successful ordinary commands; 2 for invalid input or I/O errors; 1 for privacy findings or nonpassing ResearchProof audits. CLI output and JSON can contain private task data; never upload to public logs.
