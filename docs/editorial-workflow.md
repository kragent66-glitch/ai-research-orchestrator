# Academic Editorial Workflow

AI Research Orchestrator includes a reusable, researcher-controlled academic editorial workflow built directly on the existing `Store`, `AutonomousScheduler`, Git worktree isolation, and `ResearchProof` primitives.

## 1. Persistent Research Lifecycle

Projects track an explicit, append-only lifecycle across seven distinguishable phases:

1. `discovery` — Research discovery and literature investigation
2. `scientific_development` — Core modeling, proofs, code, and experiments
3. `scientific_verification` — Independent verification of scientific claims and artifacts
4. `editorial_refinement` — Publication-quality editorial passes (human-gated activation)
5. `post_editorial_verification` — Independent scientific equivalence and preservation checks
6. `researcher_review` — Researcher inspection of diff, preservation report, and deliverables
7. `submission_preparation` — Final submission readiness (human-gated activation)

Researchers can repeat editorial passes, inspect full transition history, and return to `scientific_development` at any point without losing historical prompts, handoffs, reviews, or baselines.

**Human control boundary:** AI agents may record a transition recommendation with supporting evidence (`research lifecycle recommend ...`), but cannot autonomously activate `editorial_refinement` or `submission_preparation`.

```sh
research lifecycle status --project my-paper
research lifecycle recommend editorial_refinement --actor claude --evidence "All claims pass ResearchProof audit" --project my-paper
research lifecycle set editorial_refinement --researcher dr-smith --reason "Scientific results complete" --project my-paper
research lifecycle history --project my-paper
```

## 2. Layered Academic Writing Standards

Editorial preferences resolve across four layers (lowest to highest precedence), followed by a locked integrity layer:

1. `general_defaults` — General scholarly writing defaults distributed with the software
2. `researcher` — Researcher-specific standards reusable across projects
3. `project` — Project-specific standards and overrides
4. `journal` — Target journal preset (`operations-research`, `management-science`, `msom`, `pom`, `general-academic`) or custom journal rules
5. **Universal integrity invariants (locked)** — Non-overridable rules preserving conclusions, assumptions, proofs, citations, and prohibiting AI-detection evasion or metric gaming

Import an existing Markdown guideline verbatim (preserving exact UTF-8 bytes and SHA-256 hash), or import the bundled reference profile [ACADEMIC_WRITING_STANDARDS.md](../src/research_orchestrator/data/ACADEMIC_WRITING_STANDARDS.md) (shipped inside the installed package; `research editorial standards import --layer researcher --use-reference`):

```sh
research editorial init --manuscript paper.tex --companion ecompanion.tex --proof-ledger claims.json --use-reference-standards --journal operations-research
research editorial standards import --layer project --file my-project-style.md
research editorial standards set --layer journal --key abstract_word_guidance --value 180
research editorial standards validate
research editorial standards show
```

Attempts to override universal scientific integrity safeguards (e.g., `preserve_scientific_conclusions`, `skip_scientific_verification`, `optimize_ai_detection_score`) are rejected with an error.

## 3. Ten-Dimension Editorial Assessment

Before editing any manuscript, run an independent assessment:

```sh
research editorial assess --manuscript paper.tex --companion ecompanion.tex
research editorial assess --sections "Introduction,Model Formulation"
```

The assessment evaluates 10 dimensions and produces an actionable diagnosis and prioritized revision plan (`assessment.json` and `assessment.md`):

1. `narrative_and_contribution`
2. `natural_academic_writing`
3. `redundancy_and_fragmentation`
4. `mathematical_notation_complexity`
5. `model_presentation_accessibility`
6. `theoretical_motivation_and_interpretation`
7. `literature_positioning`
8. `numerical_and_empirical_exposition`
9. `tables_figures_and_formatting`
10. `main_vs_companion_consistency`

Readability and complexity metrics carry an explicit disclaimer: they are diagnostic indicators only and must never be optimized at the expense of scientific clarity or rigor.

## 4. Configurable Editorial Passes & Resource-Aware Routing

Fourteen pass types are supported via `--pass-type`:

- **Economical prose/organization passes** (require `editorial_prose`, reviewed by `verification`): `prose`, `narrative`, `introduction`, `literature`, `organization`, `numerical`, `tables_figures`, `abstract_conclusion`, `length_redundancy`, `journal_formatting`.
- **Mathematical-rigor passes** (require `mathematical_exposition`, `mathematical_analysis`, `advanced_mathematical_reasoning`): `notation`, `math_exposition`.
- **Combined / referee passes**: `referee_assessment`, `comprehensive`.

With `research run --conserve-math-capacity`, the scheduler reserves scarce mathematical-reasoning agents for math-sensitive passes while routing prose/formatting passes to economical agents. Passes can target specific sections (`--sections "Introduction,Numerical Study"`) or the entire manuscript.

```sh
research editorial start --pass-type prose --sections "Introduction" --activate-editorial --researcher dr-smith
research run --conserve-math-capacity --max-cycles 10
```

## 5. Scientific Preservation, Post-Editorial Verification, and Deliverables

Each `editorial start` creates:

- An immutable read-only baseline snapshot under `.research/editorial/baselines/<id>/` with SHA-256 hashes, Git commit/branch, formal environments, numeric values, ResearchProof snapshot, and prior review snapshot.
- An isolated Git worktree/branch (`aro/ED-...`).
- A paired `edit` task (`ED-...`) and dependent `verify` task (`EDV-...`).

Run deterministic preservation checks, ResearchProof freshness checks, and optional LaTeX PDF compilation (`--build-pdf`), then generate all 9 deliverables:

```sh
research editorial verify EDP-XXXXXX --notation-map notation.json --build-pdf
research editorial report EDP-XXXXXX
```

Deliverables written to `.research/editorial/passes/<pass_id>/deliverables/`:

1. `revised/` — Revised manuscript and companion
2. `baseline_ref.json` — Immutable baseline reference and snapshot digests
3. `manuscript.diff` — Original-versus-revised unified diff
4. `editorial_changelog.md` — Editorial change log and relocated/condensed material
5. `notation_mapping.json` / `.md` — Symbol mapping and unmapped-residue checks
6. `readability_complexity_report.json` / `.md` — Before-and-after diagnostic metrics
7. `scientific_preservation_report.json` / `.md` — Formal environments, numeric values, citations, and cross-references
8. `verification_results.json` — Deterministic checks, ResearchProof audit, and independent review status
9. `author_decisions.json` / `.md` — Outstanding author decisions and flagged scientific concerns

## 6. Scientific Concerns, Rework, and Researcher Acceptance

If an editorial pass uncovers a genuine mathematical or scientific issue, flag it as a separate scientific task rather than silently changing conclusions:

```sh
research editorial flag-scientific EDP-XXXXXX --title "Verify assumption scope" --objective "..." --acceptance "..." --return-to-scientific --researcher dr-smith
```

Researchers can request rework (saving a new prompt revision while preserving all prior history and invalidating stale approvals) or accept after independent verification passes:

```sh
research editorial rework EDP-XXXXXX --researcher dr-smith --reason "Tighten paragraph 2 of Introduction"
research editorial accept EDP-XXXXXX --researcher dr-smith --note "Verified diff, preservation report, and independent review."
```
