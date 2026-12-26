# Default-branch evidence per implementation feature

The PM builds an initiative's feature graph from the handoff manifest, which says how the
spec changed. The manifest does not say what the component already ships. A graph derived
from it alone has planned behaviour the component's default branch had carried for weeks
(one initiative: 6 of 13 features), and briefs that contradicted the code. `issue-drafting`
re-verifies every claim against the component repo and catches this, but it runs after the
human has approved the plan, so each catch costs an escalation and a re-plan.

So the check moves before approval (#223): `task-decomposition` looks at the default branch
for every candidate implementation feature, records what it found on the graph entry, and
`plan-review` shows that record and refuses a plan in which an implementation feature has
none.

## The record

On each `implementation` entry of `feature_graph` (or `task_graph`), in the registry and in
the plan file's YAML block:

```yaml
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
    main_evidence:
      status: exists
      commit: f35d0533f
      paths:
        - src/Widgets/ExportHandler.cs
      approach: validate-and-pin
  - id: F02
    type: implementation
    depends_on: [F01]
    assigned_repo: acme/web
    main_evidence:
      status: not-found
      commit: 3535daf0d
      searched: "git grep -i 'widgetExport' 3535daf0d -- lib"
      approach: build
```

| Field | Meaning |
|---|---|
| `status` | `exists`: the behaviour is on the default branch. `not-found`: the explicit statement that nothing was found. `partial`: some of it is there. |
| `commit` | The default-branch commit that was read (7 to 40 hex digits). |
| `branch` | The default branch's name, when it is not `main`. Optional. |
| `paths` | Where the behaviour is at `commit`: the operation's hand-written override, the code producing the events or behaviours the feature names. Required for `exists` and `partial`. |
| `searched` | What was looked for and how. Required for `not-found`. |
| `approach` | `validate-and-pin` or `build`. `exists` requires `validate-and-pin`, `not-found` requires `build`, `partial` takes either. |
| `note` | Free text shown with the evidence. Required for `partial`: what is not there yet. |

The field is optional in
[`feature-frontmatter.schema.json`](../shared/schemas/feature-frontmatter.schema.json), which
checks its shape only: a registry written before the field existed validates as before. QA
entries carry none; a `qa_execution` entry carries `environment` instead
([`environment-and-preflight.md`](environment-and-preflight.md)).

## Validate-and-pin instead of build

Where the behaviour already exists, the plan has **one validate-and-pin feature for the
repo** instead of a build feature per surface. That feature finds or adds the test that
proves each behaviour against the current spec, and fixes the gaps the tests expose. Its
brief names the paths and the commit, so the work starts from the code that exists.

`specfuse pm evidence` warns when one repo has several validate-and-pin features; merge them,
or say in `note` why they cannot be proven together.

## The command

```sh
specfuse pm evidence --initiative INIT-2026-0050 [--check] [--strict] [--from-plan] \
  [--clone owner/repo=PATH ...] [--markdown] [--json] [--state-root PATH]
```

Read only and offline: a clone is read, never fetched.

- Without flags it prints, per implementation feature, the status, commit and approach
  recorded, and exits `0`.
- `--check` exits `1` when the check is enforced and there is a finding. Each finding is an
  `error:` line on stderr naming the feature and its repo, for example
  `error: F02 (acme/web): implementation feature has no evidence from the default branch of acme/web. …`.
  Findings: no `main_evidence`; a missing or malformed `commit`; `exists` or `partial`
  without `paths`; `partial` without `note`; `not-found` without `searched`; an `approach`
  that contradicts the status.
- `--from-plan` reads the graph from `features/<ID>-plan.md`'s fenced YAML block instead of
  the registry (what Phase B re-ingests), and also requires the plan's "How the graph was
  derived" section to exist and to name every implementation feature. Exit `2` when there
  is no plan file.
- `--clone owner/repo=PATH` (repeatable) confirms in a local clone that the commit exists,
  is on the default branch (`origin/HEAD`, or `origin/<branch>`), and that every path exists
  at it. A feature whose repo has no clone given is not verified; the report's `verified`
  says which were.
- `--markdown` prints the plan's `## How the graph was derived` section, one line per
  implementation feature, and exits.
- `--json` prints the report: `{initiative, state, enforced, ok, source, features[],
  findings[], warnings[]}`. Each feature is `{id, assigned_repo, status, approach, commit,
  paths, verified}`; each finding `{feature, message}`.

## When the check is enforced

The check refuses only a plan that is **not yet approved**: registry state `planning` or
`plan_review`. On any later state (`generating`, `in_progress`, `done`, …) the findings are
printed as notes and the command exits `0`, so a plan approved before the field existed is
never refused retroactively. `--strict` enforces whatever the state; use it when re-planning
an initiative that is already running.

| Where | Command | On a finding |
|---|---|---|
| `task-decomposition` Step 7 | `--check`, with `--clone` for each repo read | The graph is not written. |
| `plan-review` Phase A, before emission | `--check` | No plan file, no state flip, no `plan_ready`. |
| `plan-review` Phase A, after writing | `--check --from-plan` | The emission is corrected before returning. |
| `plan-review` Phase B, re-ingest | `--check --from-plan` | No write to the registry; `spec_level_blocker`. |

## The plan's "How the graph was derived"

The plan file shows the record before its graph block. Phase A writes the section from
`specfuse pm evidence --markdown`:

```markdown
## How the graph was derived

Each implementation feature was checked against its repo's default branch before it was
planned (#223). Where the behaviour is already there, the feature validates and pins it
instead of building it.

- **F01** (`acme/api`, validate-and-pin): exists on main at `f35d0533f`: `src/Widgets/ExportHandler.cs`.
- **F02** (`acme/web`, build): not found on main at `3535daf0d`; searched: git grep -i 'widgetExport' 3535daf0d -- lib.
```

The PM may add prose under the generated lines (what exists to build on, overlaps with other
work). The `main_evidence` fields are canonical; the section is their rendering. A plan
written earlier with a bold paragraph lead (`**How the graph was derived.**`) instead of a
heading is read the same way.

The same command also checks the environment of QA-execution and live-host features
(`environment` on the graph entry) and prints the plan's "Environment" section after this
one (#224): see [`environment-and-preflight.md`](environment-and-preflight.md). Its `--json`
report gains `environment`, and a `qa_execution` entry without one is a finding of `--check`.

It also checks how the close of each live-host or long-suite feature is judged (`close_judge`
on the graph entry) and prints the plan's "Close judge" section last (#225): see
[`close-judge.md`](close-judge.md). `--approval` adds, just before the plan is approved, that
a mode other than `default` cites the human's recorded answer; `--json` gains `approval` and
`close_judge`.

And it shows the estimated size of each implementation feature (`size` on the graph entry)
against the project's bound, and prints the plan's "Feature size" section last (#226): see
[`feature-size.md`](feature-size.md). A feature above the bound is a warning, and a refusal
with `--approval` unless the human accepted it; `--json` gains `size` and `size_bound`.
An `implementation` entry that carries `regen` is a regeneration planned as its own graph
entry (#228, [`regeneration-gate.md`](regeneration-gate.md)): it needs no `main_evidence` and
is not listed in "How the graph was derived". The same command checks that every feature
naming regenerated groups in `needs_regen` depends on its regen entry.

Code: `specfuse/orchestrator/evidence.py`. Skills: `agents/pm/skills/task-decomposition`
(Step 3a) and `agents/pm/skills/plan-review` (§"How the graph was derived").
