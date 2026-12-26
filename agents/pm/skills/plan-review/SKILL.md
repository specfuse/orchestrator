# PM agent — plan-review UX skill (v1.5)

## Purpose

This skill is the PM agent's surface for the `plan_review` stage of a feature's lifecycle. It takes the task graph that [`../task-decomposition/SKILL.md`](../task-decomposition/SKILL.md) wrote into the feature frontmatter, materializes it as a **human-editable markdown document** at a predictable path, and provides the re-ingest procedure that writes human edits back into the feature frontmatter.

The plan-review document is the human's primary decision point on a feature. Its quality is a UX-quality decision that compounds across every feature: a format that is difficult to diff, edit, or parse forces friction into every planning session.

## Scope

In scope:

- **Phase A — Plan-file emission.** Once, after task decomposition completes. Writes the plan-review file, flips the feature state `planning → plan_review`, and emits `plan_ready`.
- **Phase B — Re-ingest.** Each time the plan file is edited by the human (typically many times during `plan_review`). Re-reads the plan file, re-validates, re-writes the updated task graph into the feature frontmatter, and re-invokes template-coverage-check against the post-edit graph (§"Template-coverage re-chain"). Emits one `template_coverage_checked` event on success; escalates `spec_level_blocker` on coverage or pre-flight failure.

Out of scope (and therefore not touched by this skill):

- The `plan_review → generating` transition. The human owns it per [`/shared/rules/state-vocabulary.md`](../../../../shared/rules/state-vocabulary.md) and architecture §6.3.
- The `plan_approved` event emission. The human emits it through whatever signaling mechanism the deployment uses (see §"Approval signaling" below). This skill does not emit `plan_approved`.
- The **trigger-detection loop** that invokes Phase B on plan-file edits. That is a polling-loop / commit-hook / CLI concern, outside the skill. The skill provides the re-ingest subroutine; something else decides when to call it.
- Drafting GitHub issue bodies. That is [`../issue-drafting/SKILL.md`](../issue-drafting/SKILL.md) (WU 2.4), triggered by `plan_approved` and the transition to `generating`.
- Modifying the task-decomposition skill's output shape. The task graph's schema is the upstream contract and this skill consumes it unchanged.

## Inputs

- The feature registry file at `/features/<correlation_id>.md` — its frontmatter is the canonical source for Phase A emission, and the canonical sink for Phase B re-ingest.
- The plan-review file at `/features/<correlation_id>-plan.md` — the human-edited surface this skill reads during Phase B.
- [`/shared/schemas/feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json) — the validation contract both phases enforce.
- [`/shared/schemas/event.schema.json`](../../../../shared/schemas/event.schema.json) — the contract for the `plan_ready` event emitted in Phase A.
- This skill and [`../../CLAUDE.md`](../../CLAUDE.md) — re-read on every invocation per [`/shared/rules/role-switch-hygiene.md`](../../../../shared/rules/role-switch-hygiene.md).

## Outputs

**Phase A:**

- `/features/<correlation_id>-plan.md` — the plan-review file, newly written.
- Update to `/features/<correlation_id>.md` frontmatter: `state` flipped from `planning` to `plan_review`. The `task_graph` is unchanged on emission — it is what 2.2 wrote.
- One `plan_ready` event appended to `/events/<root_correlation_id>.jsonl`.

**Phase B (success):**

- Update to `/features/<correlation_id>.md` frontmatter: `task_graph`, `involved_repos`, and `autonomy_default` synchronized with the plan file. `state` remains `plan_review`. `correlation_id` never changes.
- One `template_coverage_checked` event appended to `/events/<root_correlation_id>.jsonl` (emitted by the template-coverage re-chain after structural validation; validated through `specfuse validate-event` before append).

**Phase B (escalation — structural validation):**

- No write to feature frontmatter. One `human_escalation` event appended.

**Phase B (escalation — re-chain coverage failure):**

- Feature frontmatter written (structural validation passed). No `template_coverage_checked` event. One `human_escalation` event appended. Escalation file written at `/inbox/human-escalation/<correlation_id>-template-coverage.md`.

## Plan-file format

The plan-review file has five parts, in order: a YAML frontmatter header, a `## How the graph was derived` section showing the default-branch evidence of each implementation task (v1.4, #223; see §"How the graph was derived"), a `## Environment` section showing what each QA-execution or live-host task needs running and whether it exists today (v1.5, #224; see §"Environment"), one canonical `## Task graph` fenced YAML block (the source of truth for structural fields), and one `### Task TNN` prose section per task (the source of truth for work unit prompt drafts).

```markdown
---
feature_correlation_id: FEAT-YYYY-NNNN
plan_pass: 1
---

# Plan review — FEAT-YYYY-NNNN

<one-paragraph reminder of what this file is, generated by the skill>

## How the graph was derived

<the output of `specfuse pm evidence --markdown`: one line per implementation task>

- **T01** (`owner/repo-a`, build): not found on main at `4d7f0c3`; searched: git grep -i 'WidgetExport' 4d7f0c3 -- src.

## Environment

<the second section `specfuse pm evidence --markdown` prints: one entry per QA-execution or live-host task>

- **T03** (`owner/repo-a`, qa_execution; preflight: api-up):
  - host: the API on the local HTTPS host — exists today.
  - auth: not needed.
  - data: three widgets with tags (the functional-test seed script) — exists today.

## Task graph

```yaml
involved_repos:
  - owner/repo-a
  - owner/repo-b
autonomy_default: review
task_graph:
  - id: T01
    type: implementation
    depends_on: []
    assigned_repo: owner/repo-a
    main_evidence:
      status: not-found
      commit: 4d7f0c3
      searched: "git grep -i 'WidgetExport' 4d7f0c3 -- src"
      approach: build
  - id: T02
    type: qa_authoring
    depends_on: []
    assigned_repo: owner/repo-a
  - id: T03
    type: qa_execution
    depends_on: [T01, T02]
    assigned_repo: owner/repo-a
    autonomy: review
    preflight: [api-up]
    environment:
      host: {needs: "the API on the local HTTPS host", exists: true}
      auth: {needs: none}
      data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
```

## Task T01 — implementation, owner/repo-a

### Work unit prompt

<free-form prose that the human and the PM agent co-author. This becomes the
working draft that the issue-drafting skill (WU 2.4) will consume into a
work-unit-issue.md-compliant body.>

## Task T02 — qa_authoring, owner/repo-a

### Work unit prompt

<prose>

## Task T03 — qa_execution, owner/repo-a

### Work unit prompt

<prose>
```

### Two edit surfaces

The file has two kinds of editable content, with a clear split:

- **Structural edits** — changes inside the single fenced YAML block under `## Task graph`: task additions, task removals, `assigned_repo` changes, `depends_on` changes, `required_templates` changes, `resources` changes, `environment` and `preflight` changes, `involved_repos` changes, `autonomy_default` changes, `verification` changes. These are the fields the feature-frontmatter schema governs. **Structural edits trigger Phase B re-ingest.**
- **Prose edits** — drafting or revising the text of `### Work unit prompt` sections. Free-form; the schema does not constrain them. They live in the plan file only and are consumed by [`../issue-drafting/SKILL.md`](../issue-drafting/SKILL.md) (WU 2.4) at drafting time. **Prose edits are the primary human authoring task during `plan_review` and do not trigger Phase B re-ingest in a structural-validation sense.** (A Phase B re-invocation on an unchanged YAML block — prose-only edit — still runs the full read-parse-validate cycle and the template-coverage re-chain per §"Template-coverage re-chain"; this is acceptable and by design.)

When WU 2.7's acceptance criterion says "no edits during plan review", it means **no structural edits** — no YAML-block changes — during that particular happy-path walkthrough. It does not mean prompt prose must remain empty; drafting work unit prompts is expected at this stage.

The `## Task TNN — <type>, <repo>` heading line is a human-readable rendering of the task's structural fields. **Heading lines are regenerated on Phase A emission only.** Phase B leaves the plan file untouched — this preserves Phase B's stateless-by-design invariant and the "don't write to the plan file during re-ingest" rule. Consequently, **heading lines can become stale** between Phase A emissions: if Phase B re-ingest accepts a YAML-block change that retargets a task to a different repo or changes its type, the corresponding heading line keeps the pre-edit text until the next Phase A emission. Example: after a structural edit that changes T03's `assigned_repo` from `owner/repo-a` to `owner/repo-b`, the heading `## Task T03 — implementation, owner/repo-a` stays as-is; the YAML block now says `owner/repo-b`. **The YAML block is canonical.** Heading lines are informational — useful for human scanning but not machine-read. Consumers of the plan file (the human, the issue-drafting skill, etc.) read from the YAML block; they do not parse the heading lines. If staleness becomes a readability concern, the human can trigger a fresh Phase A emission (which regenerates all heading lines from the current YAML), but this is not required. If the human wants to change a task's type or repo, they edit the YAML block; the heading reflows on the next Phase A round-trip.

### Why this format

- **Diffable.** Edits to structural fields show as small YAML diffs (e.g. one `depends_on:` line changes). Edits to prompts show as small prose diffs inside the relevant `### Task TNN` section. A git diff of a realistic edit is readable line-by-line, not a wholesale replacement.
- **Parseable.** The YAML block is a single fenced region with a known header; extracting it for re-ingest is a small deterministic operation. No table parsing, no prose-to-structure inference.
- **Two-surface split.** Structural edits and prompt edits do not collide. The YAML is the machine contract; the prose is the human-to-agent contract for drafting.
- **No duplicate source of truth.** The feature frontmatter's `task_graph` is always the canonical live state during `plan_review`; the plan file's YAML block is overwritten back into the frontmatter on every re-ingest, keeping them in sync. When the next phase (`generating`) begins, the plan file is historical and the frontmatter alone governs.

### How the graph was derived (v1.4; #223)

[`task-decomposition`](../task-decomposition/SKILL.md) Step 3a checks every candidate implementation task against the default branch of its assigned repo and records what it found in the entry's `main_evidence`: the paths and the commit where the behaviour already is (`status: exists` or `partial`), or the explicit statement that nothing was found, with what was searched (`status: not-found`), and the `approach` that follows (`validate-and-pin` where the behaviour exists, `build` where it does not).

The plan shows that record in its `## How the graph was derived` section, before the graph, so the human approving the plan sees for each implementation task whether it builds something new or proves and pins something the component already ships:

- **The section is written from the fields**, by `specfuse pm evidence --initiative <correlation_id> --markdown`; do not write the lines by hand. Prose the PM adds about how the graph was derived (what exists to build on, overlaps with other work) goes under the generated lines, in the same section.
- **The fields are canonical, the section is their rendering.** A human who adds or changes an implementation task during `plan_review` edits `main_evidence` in the YAML block (a structural edit) and names the task in the section; the PM fills the evidence in by running Step 3a for that task when the human asks.
- **A plan with an implementation task that has no evidence is refused**: Phase A does not emit it and Phase B does not re-ingest it (see each procedure). The check is `specfuse pm evidence --check`; it names the task and its repo.
- **Plans approved before v1.4 are not refused.** The check is enforced while the registry state is `planning` or `plan_review`; on a later state it reports the entries without evidence and exits `0`. When such an initiative is re-decomposed, the new pass records evidence for every implementation task as usual. `--strict` enforces whatever the state.

A legacy plan may carry the section as a bold paragraph lead (`**How the graph was derived.**`) instead of a heading; the check reads both.

### Environment (v1.5; #224)

[`task-decomposition`](../task-decomposition/SKILL.md) Step 4a names, on every `qa_execution` entry and on any other entry whose acceptance needs a running host, the `environment` the task needs: the `host`, the `auth` (with `identity_provider`: what the assertions need from the identity provider, such as the grant type or a consent grant) and the `data` setup, each with whether it exists today and, when it does not, a `resolution` (a task of this graph builds it, the plan is scoped to what exists, or the assertions that need it were moved). The entry's `preflight` names the checks of `project/preflight.yml` that `specfuse runner` and the QA dispatcher run before starting it.

The plan shows that record in its `## Environment` section, after `## How the graph was derived` and before the graph, so the human approving the plan sees, before any implementation task is dispatched, whether the QA run at the end of the graph has something to run against:

- **The section is written from the fields**, by the same `specfuse pm evidence --initiative <correlation_id> --markdown` call that writes "How the graph was derived" (it prints both sections, in this order); do not write the lines by hand. Prose the PM adds (a check the project should declare, a piece the human should confirm) goes under the generated lines, in the same section.
- **The fields are canonical, the section is their rendering.** A human who adds a `qa_execution` task, or changes what one needs, edits `environment` and `preflight` in the YAML block (a structural edit) and names the task in the section.
- **A plan whose `qa_execution` task has no environment is refused, and so is one with a piece that does not exist and has no resolution**: Phase A does not emit it and Phase B does not re-ingest it. The check is the same `specfuse pm evidence --check`; it names the task, its repo and the piece. It also refuses an environment without all three pieces, an `auth` piece that does not say what is needed from the identity provider, a `feature` resolution naming a task that is not in the graph or that the entry does not depend on, and a `preflight` name `project/preflight.yml` does not declare.
- **A task that needs a host and names no preflight check is a warning**, shown to the human: nothing would confirm the host before the task is dispatched.
- **Plans approved before v1.5 are not refused**, as for default-branch evidence: the check is enforced while the registry state is `planning` or `plan_review`.
- **Tasks that share standing users are serialized by `resources`** (#209): when two entries' `auth` names the same standing test users, both carry the same `resources` entry, `exclusive`. A plan where they do not is corrected in the YAML block before approval; point it out to the human.

A plan with no QA-execution or live-host task still carries the section; it says that no task needs a running host.

### Progress log and amended briefs

Two parts of an initiative's plan file outlive `plan_review` (#208, #210):

- **The progress log.** After approval the plan is also the initiative's running record: its
  last section whose heading starts with `## Progress` (`## Progress log` by default; a dated
  `## Progress (YYYY-MM-DD)` is read the same way) holds one dated line per status change,
  newest last. Append to it only through `specfuse pm update --progress "<line>"`, which
  writes `- YYYY-MM-DD: <line>`, rewrites the registry's `next_step`, adds any decisions,
  re-renders the decision page and commits once
  ([`docs/pm-update.md`](../../../../docs/pm-update.md)). Do not edit earlier lines, and do
  not hand-copy the status into a goal file or panel elsewhere: those derive from the
  registry (`specfuse pm status --json`).
- **Amended briefs.** A feature's brief (its prompt prose) is written at decomposition and is
  not rewritten when a later decision changes its premise; the decision lists the feature in
  `amends` instead ([`docs/decision-log.md`](../../../../docs/decision-log.md)
  §"Decisions that amend a feature's brief"). Whenever the plan is shown for review, or a
  question about a feature is answered from it, run
  `specfuse pm decisions amending --initiative <INIT> --feature <FNN>` for each feature that
  `specfuse pm status` marks "brief amended by …" and present that output with the brief:
  where they disagree, the decision holds.

## Phase A — Plan-file emission

Invoked once, after task decomposition has written a `task_graph` into the feature frontmatter and emitted `task_graph_drafted`.

### Pre-conditions

The skill confirms, by direct read:

1. `/features/<correlation_id>.md` exists and its frontmatter has `state: planning`.
2. The frontmatter's `task_graph` is non-empty (decomposition has run).
3. No plan file currently exists at `/features/<correlation_id>-plan.md`. If it does, the skill is running an **emission pass ≥ 2** (re-decomposition has occurred and this is a fresh emission); the existing plan file is overwritten, the `plan_pass` counter is incremented, and the overwrite is the expected behavior.

### Procedure

1. State intent per [`verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §1: "I will emit the plan-review file for `<correlation_id>`."
2. **Refuse a plan without default-branch evidence (v1.4; #223) or without a named environment (v1.5; #224).** Run `specfuse pm evidence --initiative <correlation_id> --check`, with `--clone <owner/repo>=<path>` for every component clone at hand. On a non-zero exit, **stop: write no plan file, flip no state, emit no `plan_ready`.** Each error names an implementation task and its repo (no `main_evidence`, evidence without a path or a searched statement, a commit or path the clone does not have, behaviour that exists planned as `build`), or a QA-execution or live-host task and its repo (no `environment`, a piece not named, a piece that does not exist with no resolution, a preflight check `project/preflight.yml` does not declare). Return to [`task-decomposition`](../task-decomposition/SKILL.md) Step 3a for the named implementation tasks and Step 4a for the named QA-execution and live-host tasks, then run Phase A again. Never write `exists: true` or a resolution here to get past the check. Never fill in `main_evidence` here to get past the check: evidence is what a search of the default branch returned, and Phase A runs none.
3. Construct the plan-file content:
   - Frontmatter `feature_correlation_id: <id>`, `plan_pass: <n>` (1 for initial emission, else the previous pass + 1).
   - The `## How the graph was derived` section: the output of `specfuse pm evidence --initiative <correlation_id> --markdown`, placed before `## Task graph` (§"How the graph was derived"). On emission pass ≥ 2, regenerate the generated lines and keep the prose the previous plan file had under them.
   - The `## Environment` section: the second section the same `--markdown` call prints, placed after "How the graph was derived" and before `## Task graph` (§"Environment"). Same rule on emission pass ≥ 2.
   - Copy `involved_repos`, `autonomy_default`, `verification` (when the registry sets it), and `task_graph` (or `feature_graph`) verbatim into the `## Task graph` YAML block. Per-entry `resources`, `main_evidence`, `environment` and `preflight` ride inside the graph entries.
   - Generate a `### Task TNN — <type>, <assigned_repo>` section per task, in `task_graph` order. The `### Work unit prompt` subsection starts with a placeholder line (`<draft the work unit prompt for this task>`) on initial emission. On emission pass ≥ 2, preserve any existing prose from the previous plan file for tasks whose `id` is unchanged — re-emission is about structural refresh, not prose reset.
   - On emission pass ≥ 2, carry an existing progress log (§"Progress log and amended briefs") over verbatim as the file's last section.
   - **Close verification and resources (v1.3; #211, #209).** Under each implementation entry's heading, before `### Work unit prompt`, add two informational lines: `**Close verification:**` with the entry's `close` and `reason` from `specfuse pm verification --initiative <correlation_id> --json` (`full`: its close runs the full suite; `area`: the gate's tests plus the nearby functional areas), and `**Resources:**` with the entry's `resources` (or `none`). When the graph has `contenders` in `specfuse.orchestrator.resources.assess` (two entries needing one resource, one side exclusive, with no `depends_on` path between them), say so in the plan's opening paragraph: the runner will serialize them at run time; a `depends_on` edge makes the order explicit. Like heading lines, these are regenerated on Phase A emission only and are not machine-read.
4. Write the plan file to `/features/<correlation_id>-plan.md`. Re-read it back; confirm the YAML block parses and the task ordering matches the source frontmatter, and that `specfuse pm evidence --initiative <correlation_id> --check --from-plan` exits `0` (the file's graph carries the evidence and its "How the graph was derived" names every implementation task).
5. Update the feature frontmatter: flip `state` from `planning` to `plan_review`. Touch no other field.
6. Construct the `plan_ready` event:
   - `timestamp`: ISO-8601 now.
   - `correlation_id`: the feature-level ID.
   - `event_type`: `plan_ready`.
   - `source`: `pm`.
   - `source_version`: from `python3 -m specfuse.orchestrator._version pm` at emission time.
   - `payload`: `{"plan_file_path": "features/<id>-plan.md", "task_count": <n>, "plan_pass": <pass>}`.
7. Pipe the event through `specfuse validate-event`; require exit 0; append to `/events/<root_correlation_id>.jsonl`. Re-read the appended line.

### Phase A exit criteria

`plan_ready` is in the event log. Feature state is `plan_review`. Plan file exists on disk. The skill **does not loop**: control returns to whatever invoked it, and Phase B waits for a separate external trigger. The skill is not a daemon.

### Human-authoring steps during `plan_review`

After Phase A exits, the human authors the plan interactively. The expected sequence is:

1. **Phase A emits the plan file** with the task graph mirrored from the feature frontmatter. At this point, `required_templates` on the task objects is **typically absent** — task-decomposition v1 does not populate it (see [`../task-decomposition/SKILL.md`](../task-decomposition/SKILL.md) §Out-of-scope).
2. **The human populates `required_templates` on each task** — either with a list of needed generator tokens (e.g. `[api-controller, test-plan]`), or with an explicit empty array `[]` if the task genuinely needs no generator output (conventional for `qa_execution` and `qa_curation` tasks). This is a **structural edit** that triggers Phase B re-ingest.
3. **Phase B re-ingest's template-coverage re-chain** (§"Template-coverage re-chain") runs the pre-flight check that gates on the `required_templates` field being present on every task. The re-chain escalates `spec_level_blocker` if any task is missing the field entirely (absent is different from `[]`).
4. **The human drafts the `### Work unit prompt` prose bodies** — the primary authoring task during `plan_review`. These are **prose edits** and do NOT trigger re-ingest structurally (see §"Two edit surfaces").
5. **The PM re-runs the readiness check on the plan as it stands** — [`../readiness-check/SKILL.md`](../readiness-check/SKILL.md), `--stage plan`: the plan now has a feature graph, so the human-load dimension can say whether the human-only steps cluster at the end, and anything that moved since intake (a generator release, a regeneration PR, a new blocking issue) shows up. The PM presents the report; when the human goes ahead with risks, the decision is recorded before approval.
6. **The human signals approval** per §"Approval signaling", transitioning the feature to `generating`.

Steps 2 and 4 may be interleaved or repeated in any order; step 5 runs last, just before approval, so the report reflects the plan the human approves; Phase B re-ingest is idempotent and may be called any number of times. The sequence above is the canonical path for a first-time author of a feature plan.

## Phase B — Re-ingest

Invoked each time the human edits the plan file. The trigger-detection mechanism is outside this skill's scope (see §"Approval signaling" and §"The trigger-detection loop is external"). When invoked, the skill performs the following procedure **from scratch** — no caching of prior reads, no incremental diff, no assumption about which fields changed.

### Procedure

1. State intent: "I will re-ingest the plan-review file for `<correlation_id>`."
2. Read `/features/<correlation_id>-plan.md` in full.
3. Parse the top-level frontmatter. Confirm `feature_correlation_id` matches the target feature file. If it does not, escalate `spec_level_blocker` with reason "plan file's `feature_correlation_id` does not match feature registry".
4. Extract the `## Task graph` fenced YAML block. It must be the only fenced YAML block under that heading. Parse it.
5. Build the candidate feature-frontmatter object by merging:
   - `correlation_id`: from the existing feature frontmatter (never taken from the plan file body — the plan file's frontmatter is metadata about the plan file, not about the feature).
   - `state`: forced to `plan_review` (re-ingest does not change feature state).
   - `involved_repos`, `autonomy_default`, `task_graph` (or `feature_graph`), and `verification`: from the plan file's YAML block. A `verification` key absent from the block removes it from the registry (the default, `every-close`, applies).
6. Validate the candidate against [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json). Any schema failure → escalate `spec_level_blocker` with reason "re-ingest schema validation failed: <error path and message>".
7. Structural validation beyond the schema:
   - **Cycle check** on `task_graph.depends_on` edges (topological sort must sort all tasks).
   - **Orphan check**: every `TNN` in any `depends_on` array must match a task `id`.
   - **Assigned-repo sanity**: every task's `assigned_repo` ∈ `involved_repos`.
   - **Task-ID uniqueness**: no duplicate `id`.
   - **Default-branch evidence (v1.4; #223)**: `specfuse pm evidence --initiative <correlation_id> --check --from-plan` exits `0`. It reads the graph from the plan file's YAML block, so an implementation task the human added or retargeted without `main_evidence`, or one the plan's "How the graph was derived" does not name, fails here and is named in the error. Not applied retroactively: once the plan is approved (a state after `plan_review`), the command reports and exits `0`.
   - **Environment (v1.5; #224)**: the same `--check --from-plan` run. A `qa_execution` task the human added without `environment`, a piece changed to `exists: false` with no resolution, or a QA-execution or live-host task the plan's "Environment" section does not name, fails here and is named in the error.
   - **Correlation-ID immutability**: the plan file's YAML block must not attempt to change the feature correlation ID (step 5 already enforces this, but check explicitly for the case where someone adds a `correlation_id` field inside the YAML block).
   Any failure → escalate `spec_level_blocker`.
8. Write the validated object to `/features/<correlation_id>.md` frontmatter. Preserve the prose body unchanged.
9. Re-read the feature file back. Confirm the frontmatter round-trips.
10. Do **not** emit a `plan_reingested` event. The plan file's git history and the feature file's git history are the audit trail; adding a `plan_reingested` event per edit would add noise without new information.
11. **Run the template-coverage re-chain** (see §"Template-coverage re-chain" below). This is the final step of every successful Phase B pass; it runs unconditionally after structural validation succeeds.

### Template-coverage re-chain

After every successful Phase B structural validation (steps 1–10), Phase B re-invokes the template-coverage-check procedure against the post-edit task graph. This is **unconditional** — the re-chain runs whether or not `required_templates` or `assigned_repo` changed during the human's edit. Unconditional chaining is preferred over conditional chaining (e.g., "re-run only if `assigned_repo` or `required_templates` changed") for two reasons: (a) it is deterministic and auditable — every Phase B pass leaves a `template_coverage_checked` event in the log, making the coverage status at each re-ingest observable; (b) it avoids change-detection logic that would itself need to be correct and tested.

The re-chain procedure follows the full coverage-check discipline defined in [`../template-coverage-check/SKILL.md`](../template-coverage-check/SKILL.md), applied to the post-edit task graph now stored in the feature frontmatter. Specifically:

1. **Re-run the pre-flight check (Step 2.5 of template-coverage-check).** If any task in the post-edit graph is missing the `required_templates` field entirely (the human added a new task during their edit but did not populate the field), escalate `spec_level_blocker` exactly as the direct coverage-check invocation would:
   - Write the escalation file at `/inbox/human-escalation/<feature_correlation_id>-template-coverage.md` naming the tasks with the absent field.
   - Append a `human_escalation` event with `reason: spec_level_blocker`, validated through `specfuse validate-event` (exit 0) before append.
   - Return escalation to the caller. Do **not** proceed to emit `template_coverage_checked`. Phase B exits in escalation state; the feature frontmatter has already been written in step 8 — this is acceptable because the frontmatter write was structurally valid; the escalation is about the coverage contract, not structural integrity.

2. **Re-run the coverage walk (Steps 3–5 of template-coverage-check).** Enumerate demand, fetch declarations, cross-reference tokens. A coverage gap found at this point triggers the same `spec_level_blocker` escalation as a primary coverage-check invocation: escalation file + `human_escalation` event. Same exit semantics as above — frontmatter has been written; escalation is on the coverage contract.

3. **On coverage pass:** emit one `template_coverage_checked` event with the updated `involved_repos` and `task_count` from the post-edit graph:

   ```json
   {
     "timestamp": "<ISO-8601 now>",
     "correlation_id": "<feature_correlation_id>",
     "event_type": "template_coverage_checked",
     "source": "pm",
     "source_version": "<from python3 -m specfuse.orchestrator._version pm>",
     "payload": {
       "involved_repos": ["<post-edit involved repos>"],
       "task_count": <post-edit task count>
     }
   }
   ```

   Pipe through `specfuse validate-event` (top-level + per-type payload schema per [`/shared/schemas/events/template_coverage_checked.schema.json`](../../../../shared/schemas/events/template_coverage_checked.schema.json)); require exit 0 before appending. Append to `/events/<root_correlation_id>.jsonl`. Re-read the appended line.

**Idempotency:** A Phase B pass on an unchanged plan file (e.g., prose-only edit, or identical structural re-submit) still emits a fresh `template_coverage_checked` event. This is correct — the event asserts "coverage held at `<timestamp>` for this graph shape"; multiple assertions are not harmful and make the audit trail dense rather than sparse.

**Escalation file naming:** Because the re-chain runs after Phase B's structural validation has already succeeded, the escalation file for a coverage failure from the re-chain uses the same path as a primary coverage escalation: `/inbox/human-escalation/<feature_correlation_id>-template-coverage.md`. If an earlier primary coverage escalation file already exists at that path, overwrite it — the new escalation describes the current (post-edit) state of the task graph, which supersedes the prior escalation.

### What re-ingest does NOT enforce

Re-ingest enforces **structural integrity and schema conformance**, not the full set of heuristics the task-decomposition skill applied at decomposition time. In particular, re-ingest does not check:

- QA task pairing (every `qa_execution` has a matching `qa_authoring` on the same repo). The human may deliberately decouple them or drop a QA task entirely; the skill does not second-guess.
- Target-repo inference rules. If the human retargets a task to a repo whose inference-rule mapping would have assigned a different repo at decomposition time, the human's choice wins. They have context the skill does not.
- Autonomy override heuristics (qa_execution never auto, sensitive-path → supervised). The human can weaken or strengthen autonomy on any task.

The human is the authority during `plan_review`; the skill validates that their edits are **structurally coherent**, not that they match the agent's original policy. This is by design — the `plan_review` stage exists precisely so the human can override heuristic decisions.

### Phase B exit criteria

Three possible outcomes:

1. **Structural validation failed (steps 1–7):** The skill has escalated `spec_level_blocker` with a specific reason. The feature state remains `plan_review`. The plan file is untouched. The feature frontmatter is untouched. No `template_coverage_checked` event emitted.

2. **Structural validation passed; template-coverage re-chain failed:** The feature frontmatter has been updated (step 8). The coverage re-chain found either (a) a task missing `required_templates` or (b) a coverage gap. The skill has escalated `spec_level_blocker` and appended a `human_escalation` event. No `template_coverage_checked` event emitted.

3. **Full success:** The feature frontmatter has been updated and the coverage re-chain passed. One `template_coverage_checked` event is appended to the event log. Control returns to the caller.

Re-ingest is idempotent. Running it twice in a row on an unchanged plan file produces no-op writes (same content) plus a duplicate `template_coverage_checked` emission — both are acceptable. The skill still performs the full read-parse-validate cycle each time; there is no "skip because nothing changed" shortcut.

## Approval signaling

The `plan_review → generating` transition belongs to the human. The human signals approval; the skill does not detect approval by reading the plan file.

The recommended convention for the initial deployment is a **human-escalation-style inbox file** at `/inbox/plan-approved/<correlation_id>.md`, written by the human (or a helper script acting on the human's explicit request). A polling loop detects the file, emits a `plan_approved` event (with `source: human`), and moves the file to an `archive/` subdirectory. This mechanism is consistent with [`escalation-protocol.md`](../../../../shared/rules/escalation-protocol.md) and does not require GitHub labels (which would require a feature-level tracking issue that does not otherwise exist during `plan_review`).

Alternative signaling mechanisms (GitHub label, commit-message convention, manual event append) are acceptable; the skill is agnostic to the specific mechanism and does not read any signal file. The skill's responsibility ends at writing the feature frontmatter correctly; what the human does next is the polling loop's concern.

### The trigger-detection loop is external

The Phase B re-ingest runs in response to plan-file edits. Detecting that edits have occurred is not this skill's responsibility. Candidate mechanisms (any of which are acceptable, depending on deployment):

- A polling loop that `git diff`s the plan file against its last-ingested revision.
- A git post-commit hook that invokes the skill.
- A manual CLI (`scripts/reingest-plan.sh FEAT-YYYY-NNNN`) the human runs after each edit.
- A file-watcher (inotify / FSEvents) during local development.

The skill is a function the loop calls; it is not a daemon. Choosing a trigger mechanism is a deployment decision and lives in the orchestrator's runtime scripts, not in this skill.

## Verification

Before the human signals approval (step 5 of §"Human-authoring steps during `plan_review`"):

- `specfuse pm readiness --stage plan --initiative <INIT> --github` ran on the current plan and its report was presented to the human; a `go-with-risks` or `wait` the human chose to go ahead on is recorded in the decision log (`specfuse pm decisions check` exits 0).

Before returning from Phase A:

- `specfuse pm evidence --initiative <correlation_id> --check` exited `0` before anything was written, and `--check --from-plan` exits `0` on the written file (v1.4, #223): this covers the default-branch evidence of every implementation task and the environment of every QA-execution and live-host task (v1.5, #224).
- The plan file exists at the declared path.
- The YAML block inside the plan file parses and matches the source frontmatter.
- The feature frontmatter's `state` is `plan_review`.
- The `plan_ready` event passed `specfuse validate-event` (exit 0) and is the last line of the feature's event log.
- `source_version` on the event was produced by `python3 -m specfuse.orchestrator._version pm` at emission.
- No path written is in [`never-touch.md`](../../../../shared/rules/never-touch.md).

Before returning from Phase B (success — full pass):

- The feature frontmatter re-validates against [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json).
- Topological sort of `depends_on` succeeds; no cycles.
- No orphan `TNN` references.
- Every `assigned_repo` ∈ `involved_repos`.
- No duplicate task IDs.
- `specfuse pm evidence --check --from-plan` exits `0`: every implementation task has default-branch evidence and is named in "How the graph was derived", and every QA-execution and live-host task has its environment, with no unresolved missing piece, and is named in "Environment".
- The feature file's prose body is byte-identical to its pre-ingest content. The skill touches the frontmatter only.
- The template-coverage re-chain (§"Template-coverage re-chain") ran against the post-edit graph and passed.
- A `template_coverage_checked` event passed `specfuse validate-event` (top-level + per-type payload schema) with exit 0, was appended to the event log, and was re-read.
- `source_version` on the `template_coverage_checked` event was produced by `python3 -m specfuse.orchestrator._version pm` at emission time.

Before returning from Phase B (escalation — structural validation failed):

- No write was made to the feature frontmatter. Plan file untouched. No `template_coverage_checked` event emitted.
- A `human_escalation` event was appended and validated (exit 0).

Before returning from Phase B (escalation — re-chain failed):

- The feature frontmatter was updated (structural validation passed).
- No `template_coverage_checked` event was emitted.
- A `human_escalation` event was appended and validated (exit 0).
- The escalation file at `/inbox/human-escalation/<feature_correlation_id>-template-coverage.md` names the specific cause (absent `required_templates` field on one or more tasks, or a missing token gap).

Failure handling per [`verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §3: locally-correctable failures retry; three consecutive failures → `spinning_detected`; fundamentally-blocked → `spec_level_blocker`.

## Worked example

Feature `FEAT-2026-0051 — Widget search by tag`. The task-decomposition skill (2.2) ran first and produced a three-task graph on a single repo.

### Initial feature frontmatter (after 2.2, before 2.3 Phase A)

```yaml
---
correlation_id: FEAT-2026-0051
state: planning
involved_repos:
  - acme/api-sample
autonomy_default: review
task_graph:
  - id: T01
    type: implementation
    depends_on: []
    assigned_repo: acme/api-sample
    main_evidence:
      status: not-found
      commit: 4d7f0c3
      searched: "git grep -n -i 'SearchByTag' 4d7f0c3 -- src"
      approach: build
  - id: T02
    type: qa_authoring
    depends_on: []
    assigned_repo: acme/api-sample
  - id: T03
    type: qa_execution
    depends_on: [T01, T02]
    assigned_repo: acme/api-sample
    preflight: [api-up]
    environment:
      host: {needs: "the API on the local HTTPS host", exists: true}
      auth: {needs: none}
      data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
---
```

### Phase A — emission

`specfuse pm evidence --initiative FEAT-2026-0051 --check` exits `0`: T01, the only implementation task, carries `main_evidence`, and T03, the `qa_execution` task, carries its `environment` (a host and seeded data that exist today, no auth) and names the `api-up` check `project/preflight.yml` declares. Had T03 carried no `environment`, the command would exit `1` with `error: T03 (acme/api-sample): no `environment` on the entry …`. Had it carried none, the command would exit `1` with `error: T01 (acme/api-sample): implementation feature has no evidence from the default branch of acme/api-sample. …` and Phase A would stop here, with no plan file, no state flip and no `plan_ready`.

The skill writes `/features/FEAT-2026-0051-plan.md`:

````markdown
---
feature_correlation_id: FEAT-2026-0051
plan_pass: 1
---

# Plan review — FEAT-2026-0051

Edit the YAML block under "## Task graph" to adjust structural fields
(dependencies, autonomy, repo assignments, involved repos). Edit the prose
under each "### Work unit prompt" section to co-author the prompt draft
that the issue-drafting skill will consume. The `## Task TNN …` heading
line is regenerated on every round-trip; edits to it are ignored.

## How the graph was derived

Each implementation feature was checked against its repo's default branch before it was planned (#223). Where the behaviour is already there, the feature validates and pins it instead of building it.

- **T01** (`acme/api-sample`, build): not found on main at `4d7f0c3`; searched: git grep -n -i 'SearchByTag' 4d7f0c3 -- src.

## Environment

What each QA-execution or live-host feature needs running, and whether it exists today (#224). A piece that does not exist names the feature that builds it, or how the plan was scoped or the assertions moved.

- **T03** (`acme/api-sample`, qa_execution; preflight: api-up):
  - host: the API on the local HTTPS host — exists today.
  - auth: not needed.
  - data: three widgets with tags (the functional-test seed script) — exists today.

## Task graph

```yaml
involved_repos:
  - acme/api-sample
autonomy_default: review
task_graph:
  - id: T01
    type: implementation
    depends_on: []
    assigned_repo: acme/api-sample
    main_evidence:
      status: not-found
      commit: 4d7f0c3
      searched: "git grep -n -i 'SearchByTag' 4d7f0c3 -- src"
      approach: build
  - id: T02
    type: qa_authoring
    depends_on: []
    assigned_repo: acme/api-sample
  - id: T03
    type: qa_execution
    depends_on: [T01, T02]
    assigned_repo: acme/api-sample
    preflight: [api-up]
    environment:
      host: {needs: "the API on the local HTTPS host", exists: true}
      auth: {needs: none}
      data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
```

## Task T01 — implementation, acme/api-sample

### Work unit prompt

<draft the work unit prompt for this task>

## Task T02 — qa_authoring, acme/api-sample

### Work unit prompt

<draft the work unit prompt for this task>

## Task T03 — qa_execution, acme/api-sample

### Work unit prompt

<draft the work unit prompt for this task>
````

The feature frontmatter's `state` flips to `plan_review`. A `plan_ready` event is appended:

```json
{
  "timestamp": "2026-04-22T19:00:00Z",
  "correlation_id": "FEAT-2026-0051",
  "event_type": "plan_ready",
  "source": "pm",
  "source_version": "1.0.0",
  "payload": {
    "plan_file_path": "features/FEAT-2026-0051-plan.md",
    "task_count": 3,
    "plan_pass": 1
  }
}
```

### Human edit (non-trivial)

The human, reviewing the plan, decides three things:

1. The search logic belongs in the persistence repo, not the API repo. T01 is retargeted to `acme/persistence-sample`, and `involved_repos` gains that repo. The evidence recorded for T01 was read on `acme/api-sample`, so the human asks the PM to run task-decomposition Step 3a for T01 on the new repo; the PM searches `acme/persistence-sample` at `9c1e2ab`, finds nothing, and the plan's `main_evidence` for T01 and its line in "How the graph was derived" are replaced with that result.
2. The test plan (T02) should be authored after the implementation exists (the human wants to test against the real impl shape). T02's `depends_on` becomes `[T01]`.
3. T02's work unit prompt is tightened from a placeholder to a specific directive.

The human edits the plan file:

````markdown
## How the graph was derived

- **T01** (`acme/persistence-sample`, build): not found on main at `9c1e2ab`; searched: git grep -n -i 'SearchByTag' 9c1e2ab -- src.

## Environment

- **T03** (`acme/api-sample`, qa_execution; preflight: api-up):
  - host: the API on the local HTTPS host — exists today.
  - auth: not needed.
  - data: three widgets with tags (the functional-test seed script) — exists today.

## Task graph

```yaml
involved_repos:
  - acme/api-sample
  - acme/persistence-sample
autonomy_default: review
task_graph:
  - id: T01
    type: implementation
    depends_on: []
    assigned_repo: acme/persistence-sample
    main_evidence:
      status: not-found
      commit: 9c1e2ab
      searched: "git grep -n -i 'SearchByTag' 9c1e2ab -- src"
      approach: build
  - id: T02
    type: qa_authoring
    depends_on: [T01]
    assigned_repo: acme/api-sample
  - id: T03
    type: qa_execution
    depends_on: [T01, T02]
    assigned_repo: acme/api-sample
    preflight: [api-up]
    environment:
      host: {needs: "the API on the local HTTPS host", exists: true}
      auth: {needs: none}
      data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
```

## Task T01 — implementation, acme/api-sample

### Work unit prompt

<draft the work unit prompt for this task>

## Task T02 — qa_authoring, acme/api-sample

### Work unit prompt

Author a test plan for the tag-search widget endpoint. Cover: (a) happy-path
lookup by single tag, (b) multi-tag intersection semantics, (c) empty-result
behavior, (d) tag normalization (case, whitespace). Read the implementation
in acme/persistence-sample's search port before finalizing assertions;
the behavior the tests assert must match what T01 delivers, not a
speculative contract.

## Task T03 — qa_execution, acme/api-sample

### Work unit prompt

<draft the work unit prompt for this task>
````

Note: the `## Task T01 — implementation, acme/api-sample` heading still says `api-sample`, unchanged by the human. That heading is a rendering artifact from Phase A; **Phase B does not regenerate heading lines** (see §"Two edit surfaces" — headings are regenerated on Phase A emission only, YAML is canonical). The heading will stay stale until the next Phase A emission. The human does not need to re-write heading lines, and the machine reads T01's target repo from the YAML block, not the heading.

### Phase B — re-ingest

The skill, invoked by whatever external trigger detected the edit:

1. Reads the plan file. Frontmatter `feature_correlation_id` matches. ✓
2. Extracts the `## Task graph` YAML block.
3. Builds the candidate frontmatter:
   ```yaml
   correlation_id: FEAT-2026-0051  # from existing frontmatter
   state: plan_review              # forced
   involved_repos:
     - acme/api-sample
     - acme/persistence-sample
   autonomy_default: review
   task_graph:
     - id: T01
       type: implementation
       depends_on: []
       assigned_repo: acme/persistence-sample
       main_evidence:
         status: not-found
         commit: 9c1e2ab
         searched: "git grep -n -i 'SearchByTag' 9c1e2ab -- src"
         approach: build
     - id: T02
       type: qa_authoring
       depends_on: [T01]
       assigned_repo: acme/api-sample
     - id: T03
       type: qa_execution
       depends_on: [T01, T02]
       assigned_repo: acme/api-sample
       preflight: [api-up]
       environment:
         host: {needs: "the API on the local HTTPS host", exists: true}
         auth: {needs: none}
         data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
   ```
4. Schema validation: passes. ✓
5. Cycle check: `T01 → T02 → T03`, topologically sorted. ✓
6. Orphan check: `{T01, T02}` ⊆ `{T01, T02, T03}`. ✓
7. Assigned-repo sanity: `{persistence-sample, api-sample, api-sample}` ⊆ `{api-sample, persistence-sample}`. ✓
8. Task-ID uniqueness: `{T01, T02, T03}` all distinct. ✓
9. Default-branch evidence: `specfuse pm evidence --initiative FEAT-2026-0051 --check --from-plan` exits `0`; T01 has `main_evidence` and is named in "How the graph was derived"; T03 has its `environment` and is named in "Environment". ✓ (Had the human retargeted T01 and deleted its evidence, this is where re-ingest would stop, naming T01.)
10. Writes the frontmatter.
11. Re-reads; confirms.
12. **No event emitted.** Re-ingest is silent.

The feature frontmatter is now:

```yaml
---
correlation_id: FEAT-2026-0051
state: plan_review
involved_repos:
  - acme/api-sample
  - acme/persistence-sample
autonomy_default: review
task_graph:
  - id: T01
    type: implementation
    depends_on: []
    assigned_repo: acme/persistence-sample
    main_evidence:
      status: not-found
      commit: 9c1e2ab
      searched: "git grep -n -i 'SearchByTag' 9c1e2ab -- src"
      approach: build
  - id: T02
    type: qa_authoring
    depends_on: [T01]
    assigned_repo: acme/api-sample
  - id: T03
    type: qa_execution
    depends_on: [T01, T02]
    assigned_repo: acme/api-sample
    preflight: [api-up]
    environment:
      host: {needs: "the API on the local HTTPS host", exists: true}
      auth: {needs: none}
      data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
---
```

The prose body of the feature file is unchanged. A `git diff` on the feature file shows the added `involved_repos` entry, the retargeted `assigned_repo` on T01 with its replaced `main_evidence` (commit and `searched`), and the `depends_on: [T01]` on T02 — and nothing else. The plan file's `git diff` shows the corresponding YAML edits plus the prose edit under T02's prompt section. Both diffs are readable line-by-line.

### Next steps (outside this skill)

The human, satisfied, signals approval — e.g. by writing `/inbox/plan-approved/FEAT-2026-0051.md`. A polling loop detects the file, emits `plan_approved` with `source: human`, and begins the `plan_review → generating` flip. None of that is the plan-review skill's concern.

## What this skill does not do

- It does **not** flip `plan_review → generating`. That transition is the human's, per architecture §6.3.
- It does **not** emit `plan_approved`. The human emits it (directly or via a helper).
- It does **not** detect plan-file edits. The trigger-detection loop is external; this skill is a function, not a daemon.
- It does **not** modify the feature file's prose body. It writes the frontmatter only.
- It does **not** emit a `plan_reingested` event on re-ingest. Git history is the primary audit surface for per-edit changes; the `template_coverage_checked` event emitted by the re-chain (§"Template-coverage re-chain") provides the machine-readable signal that re-ingest succeeded and coverage held.
- It does **not** re-apply task-decomposition heuristics (QA pairing, target-repo inference rules, autonomy override rules) on re-ingest. The human is the authority during `plan_review`; the skill validates structural integrity only.
- It does **not** search a component repo, and does not write `main_evidence`. It shows the evidence task-decomposition recorded and refuses a plan that lacks it (#223).
- It does **not** decide whether a host, a token or a data set exists, and does not run a preflight check. It shows the environment task-decomposition recorded and refuses a plan that lacks it (#224); the checks run at dispatch.
- It does **not** draft GitHub issue bodies. That is [`../issue-drafting/SKILL.md`](../issue-drafting/SKILL.md) (WU 2.4), invoked after `plan_approved` and the state flip to `generating`.

## References

- [`/docs/orchestrator-architecture.md`](../../../../docs/orchestrator-architecture.md) §6.1 (feature state machine — `planning`, `plan_review`, `generating`), §6.3 (transition ownership — PM owns `planning → plan_review`, human owns `plan_review → generating`).
- [`/shared/schemas/feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json) — the canonical schema Phase B re-ingest validates against.
- [`/shared/schemas/event.schema.json`](../../../../shared/schemas/event.schema.json) — includes `plan_ready` (this skill), `plan_approved` (human-emitted), `plan_generated` (Specfuse, after approval).
- [`/shared/rules/state-vocabulary.md`](../../../../shared/rules/state-vocabulary.md) — single-owner invariants on state transitions.
- [`/shared/rules/verify-before-report.md`](../../../../shared/rules/verify-before-report.md) — the four-step discipline every action here sits under.
- [`/shared/rules/role-switch-hygiene.md`](../../../../shared/rules/role-switch-hygiene.md) — re-read before this skill runs.
- [`/shared/rules/escalation-protocol.md`](../../../../shared/rules/escalation-protocol.md) — inbox conventions for human signaling, relied on by the suggested `plan_approved` mechanism.
- [`../task-decomposition/SKILL.md`](../task-decomposition/SKILL.md) — the upstream skill whose output this one materializes for review.
- [`/docs/default-branch-evidence.md`](../../../../docs/default-branch-evidence.md) — `main_evidence`, `specfuse pm evidence` and the "How the graph was derived" section (#223).
- [`/docs/environment-and-preflight.md`](../../../../docs/environment-and-preflight.md) — `environment`, `preflight`, `project/preflight.yml`, `specfuse pm preflight` and the `## Environment` section (#224).
- [`../template-coverage-check/SKILL.md`](../template-coverage-check/SKILL.md) — the sibling skill Phase B chains to after every successful structural validation; see §"Template-coverage re-chain" for the full chaining contract including escalation paths.
- [`/shared/schemas/events/template_coverage_checked.schema.json`](../../../../shared/schemas/events/template_coverage_checked.schema.json) — per-type payload schema for the `template_coverage_checked` event emitted by the re-chain.
- [`../issue-drafting/SKILL.md`](../issue-drafting/SKILL.md) — the downstream skill that consumes the approved plan (WU 2.4).
- [`../../CLAUDE.md`](../../CLAUDE.md) — the PM role config orchestrating this skill alongside its siblings.
- [`/docs/orchestrator-implementation-plan.md`](../../../../docs/orchestrator-implementation-plan.md) §"Work unit 2.3 — Plan-review UX skill" — the work unit that authored this skill.
