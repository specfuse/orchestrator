# PM agent — plan-review UX skill (v1.10)

> v1.9 (#270): initiative-first wording. The plan materializes the initiative's `feature_graph` (features `FNN`, each dispatched to one component repo's loop, which owns its gates and work units, or, for a `qa_*` feature, to the QA agent); the plan file's graph heading is `## Feature graph` and its per-entry sections `## Feature FNN — <type>, <repo>`. The legacy `FEAT` / `task_graph` case is stated once, under "Legacy feature registries".

## Purpose

This skill is the PM agent's surface for the `plan_review` stage of an initiative's lifecycle. It takes the feature graph that [`../task-decomposition/SKILL.md`](../task-decomposition/SKILL.md) wrote into the initiative registry's frontmatter (`/features/INIT-YYYY-NNNN.md`), materializes it as a **human-editable markdown document** at a predictable path, and provides the re-ingest procedure that writes human edits back into the registry frontmatter.

The plan-review document is the human's primary decision point on an initiative. Its quality is a UX-quality decision that compounds across every initiative: a format that is difficult to diff, edit, or parse forces friction into every planning session.

## Scope

In scope:

- **Phase A — Plan-file emission.** Once, after [`task-decomposition`](../task-decomposition/SKILL.md) completes. Writes the plan-review file, flips the initiative state `planning → plan_review`, and emits `plan_ready`.
- **Phase B — Re-ingest.** Each time the plan file is edited by the human (typically many times during `plan_review`). Re-reads the plan file, re-validates, re-writes the updated feature graph into the registry frontmatter, and re-invokes template-coverage-check against the post-edit graph (§"Template-coverage re-chain"). Emits one `template_coverage_checked` event on success; escalates `spec_level_blocker` on coverage or pre-flight failure.

Out of scope (and therefore not touched by this skill):

- The `plan_review → generating` transition. The human owns it per [`/shared/rules/state-vocabulary.md`](../../../../shared/rules/state-vocabulary.md) and architecture §6.3.
- The `plan_approved` event emission. The human emits it through whatever signaling mechanism the deployment uses (see §"Approval signaling" below). This skill does not emit `plan_approved`.
- The **trigger-detection loop** that invokes Phase B on plan-file edits. That is a polling-loop / commit-hook / CLI concern, outside the skill. The skill provides the re-ingest subroutine; something else decides when to call it.
- Drafting GitHub issue bodies. That is [`../issue-drafting/SKILL.md`](../issue-drafting/SKILL.md) (WU 2.4), triggered by `plan_approved` and the transition to `generating`.
- Modifying the task-decomposition skill's output shape. The feature graph's schema is the upstream contract and this skill consumes it unchanged.

## Legacy feature registries

A registry minted before initiatives existed (`/features/FEAT-YYYY-NNNN.md`) holds a `task_graph` instead of a `feature_graph`. The entry shape is the same (`$defs/task` in [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json)); ids are `TNN`, sub-unit correlation IDs `FEAT-YYYY-NNNN/TNN`, issue titles `[FEAT-YYYY-NNNN/TNN] <summary>`, and the decomposition event is `task_graph_drafted`. Its plan file uses `## Task graph` and `## Task TNN — <type>, <repo>` headings; `specfuse pm evidence` and the readiness check read either form. The poller still reads either array. Apply this skill to such a registry with those substitutions; everything else applies unchanged. New registries are initiatives.

## Inputs

- The initiative registry file at `/features/<correlation_id>.md` — its frontmatter is the canonical source for Phase A emission, and the canonical sink for Phase B re-ingest.
- The plan-review file at `/features/<correlation_id>-plan.md` — the human-edited surface this skill reads during Phase B.
- [`/shared/schemas/feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json) — the validation contract both phases enforce.
- [`/shared/schemas/event.schema.json`](../../../../shared/schemas/event.schema.json) — the contract for the `plan_ready` event emitted in Phase A.
- This skill and [`../../CLAUDE.md`](../../CLAUDE.md) — re-read on every invocation per [`/shared/rules/role-switch-hygiene.md`](../../../../shared/rules/role-switch-hygiene.md).

## Outputs

**Phase A:**

- `/features/<correlation_id>-plan.md` — the plan-review file, newly written.
- Update to `/features/<correlation_id>.md` frontmatter: `state` flipped from `planning` to `plan_review`. The `feature_graph` is unchanged on emission — it is what 2.2 wrote.
- One `plan_ready` event appended to `/events/<root_correlation_id>.jsonl`.

**Phase B (success):**

- Update to `/features/<correlation_id>.md` frontmatter: `feature_graph`, `involved_repos`, and `autonomy_default` synchronized with the plan file. `state` remains `plan_review`. `correlation_id` never changes.
- One `template_coverage_checked` event appended to `/events/<root_correlation_id>.jsonl` (emitted by the template-coverage re-chain after structural validation; validated through `specfuse validate-event` before append).

**Phase B (escalation — structural validation):**

- No write to registry frontmatter. One `human_escalation` event appended.

**Phase B (escalation — re-chain coverage failure):**

- Registry frontmatter written (structural validation passed). No `template_coverage_checked` event. One `human_escalation` event appended. Escalation file written at `/inbox/human-escalation/<correlation_id>-template-coverage.md`.

## Plan-file format

The plan-review file has seven parts, in order: a YAML frontmatter header, a `## How the graph was derived` section showing the default-branch evidence of each implementation feature (v1.4, #223; see §"How the graph was derived"), a `## Environment` section showing what each QA-execution or live-host feature needs running and whether it exists today (v1.5, #224; see §"Environment"), a `## Close judge` section showing how the close of each live-host or long-suite feature is judged (v1.6, #225; see §"Close judge"), a `## Feature size` section showing the estimated size of each implementation feature against the project's bound (v1.7, #226; see §"Feature size"), one canonical `## Feature graph` fenced YAML block (the source of truth for structural fields), and one `## Feature FNN` prose section per feature (the source of truth for work unit prompt drafts: the feature's brief, which issue-drafting turns into the feature issue the loop or the QA agent receives). The frontmatter field keeps its name, `feature_correlation_id`; it holds the initiative's ID.

```markdown
---
feature_correlation_id: INIT-YYYY-NNNN
plan_pass: 1
---

# Plan review — INIT-YYYY-NNNN

<one-paragraph reminder of what this file is, generated by the skill>

## How the graph was derived

<the output of `specfuse pm evidence --markdown`: one line per implementation feature>

- **F01** (`owner/repo-a`, build): not found on main at `4d7f0c3`; searched: git grep -i 'WidgetExport' 4d7f0c3 -- src.

## Environment

<the second section `specfuse pm evidence --markdown` prints: one entry per QA-execution or live-host feature>

- **F03** (`owner/repo-a`, qa_execution; preflight: api-up):
  - host: the API on the local HTTPS host — exists today.
  - auth: not needed.
  - data: three widgets with tags (the functional-test seed script) — exists today.

## Close judge

<the third section `specfuse pm evidence --markdown` prints: one entry per feature that needs a live host or names a judge mode>

- **F03** (`owner/repo-a`, qa_execution): default: the terminal judge runs as usual — the test fixture starts the API inside the sandbox that runs the oracle.

## Feature size

<the fourth section `specfuse pm evidence --markdown` prints: one entry per implementation feature, with its estimate against the project's bound>

- **F01** (`owner/repo-a`, implementation): 4 work units over 1 gate.

## Feature graph

```yaml
involved_repos:
  - owner/repo-a
  - owner/repo-b
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: owner/repo-a
    main_evidence:
      status: not-found
      commit: 4d7f0c3
      searched: "git grep -i 'WidgetExport' 4d7f0c3 -- src"
      approach: build
    size: {work_units: 4, gates: 1}
  - id: F02
    type: qa_authoring
    depends_on: []
    assigned_repo: owner/repo-a
  - id: F03
    type: qa_execution
    depends_on: [F01, F02]
    assigned_repo: owner/repo-a
    autonomy: review
    preflight: [api-up]
    environment:
      host: {needs: "the API on the local HTTPS host", exists: true}
      auth: {needs: none}
      data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
    close_judge: {mode: default, reason: "the test fixture starts the API inside the sandbox that runs the oracle"}
```

## Feature F01 — implementation, owner/repo-a

### Work unit prompt

<free-form prose that the human and the PM agent co-author. This becomes the
working draft that the issue-drafting skill (WU 2.4) will consume into a
work-unit-issue.md-compliant body.>

## Feature F02 — qa_authoring, owner/repo-a

### Work unit prompt

<prose>

## Feature F03 — qa_execution, owner/repo-a

### Work unit prompt

<prose>
```

### Two edit surfaces

The file has two kinds of editable content, with a clear split:

- **Structural edits** — changes inside the single fenced YAML block under `## Feature graph`: feature additions, feature removals, `assigned_repo` changes, `depends_on` changes, `required_templates` changes, `resources` changes, `environment` and `preflight` changes, `close_judge` changes, `size` changes, `involved_repos` changes, `autonomy_default` changes, `verification` changes. These are the fields the feature-frontmatter schema governs. **Structural edits trigger Phase B re-ingest.**
- **Prose edits** — drafting or revising the text of `### Work unit prompt` sections. Free-form; the schema does not constrain them. They live in the plan file only and are consumed by [`../issue-drafting/SKILL.md`](../issue-drafting/SKILL.md) (WU 2.4) at drafting time. **Prose edits are the primary human authoring feature during `plan_review` and do not trigger Phase B re-ingest in a structural-validation sense.** (A Phase B re-invocation on an unchanged YAML block — prose-only edit — still runs the full read-parse-validate cycle and the template-coverage re-chain per §"Template-coverage re-chain"; this is acceptable and by design.)

When WU 2.7's acceptance criterion says "no edits during plan review", it means **no structural edits** — no YAML-block changes — during that particular happy-path walkthrough. It does not mean prompt prose must remain empty; drafting work unit prompts is expected at this stage.

The `## Feature FNN — <type>, <repo>` heading line is a human-readable rendering of the feature's structural fields. **Heading lines are regenerated on Phase A emission only.** Phase B leaves the plan file untouched — this preserves Phase B's stateless-by-design invariant and the "don't write to the plan file during re-ingest" rule. Consequently, **heading lines can become stale** between Phase A emissions: if Phase B re-ingest accepts a YAML-block change that retargets a feature to a different repo or changes its type, the corresponding heading line keeps the pre-edit text until the next Phase A emission. Example: after a structural edit that changes T03's `assigned_repo` from `owner/repo-a` to `owner/repo-b`, the heading `## Feature T03 — implementation, owner/repo-a` stays as-is; the YAML block now says `owner/repo-b`. **The YAML block is canonical.** Heading lines are informational — useful for human scanning but not machine-read. Consumers of the plan file (the human, the issue-drafting skill, etc.) read from the YAML block; they do not parse the heading lines. If staleness becomes a readability concern, the human can trigger a fresh Phase A emission (which regenerates all heading lines from the current YAML), but this is not required. If the human wants to change a feature's type or repo, they edit the YAML block; the heading reflows on the next Phase A round-trip.

### Why this format

- **Diffable.** Edits to structural fields show as small YAML diffs (e.g. one `depends_on:` line changes). Edits to prompts show as small prose diffs inside the relevant `## Feature FNN` section. A git diff of a realistic edit is readable line-by-line, not a wholesale replacement.
- **Parseable.** The YAML block is a single fenced region with a known header; extracting it for re-ingest is a small deterministic operation. No table parsing, no prose-to-structure inference.
- **Two-surface split.** Structural edits and prompt edits do not collide. The YAML is the machine contract; the prose is the human-to-agent contract for drafting.
- **No duplicate source of truth.** The registry frontmatter's `feature_graph` is always the canonical live state during `plan_review`; the plan file's YAML block is overwritten back into the frontmatter on every re-ingest, keeping them in sync. When the next phase (`generating`) begins, the plan file is historical and the frontmatter alone governs.

### How the graph was derived (v1.4; #223)

[`task-decomposition`](../task-decomposition/SKILL.md) Step 3a checks every candidate implementation feature against the default branch of its assigned repo and records what it found in the entry's `main_evidence`: the paths and the commit where the behaviour already is (`status: exists` or `partial`), or the explicit statement that nothing was found, with what was searched (`status: not-found`), and the `approach` that follows (`validate-and-pin` where the behaviour exists, `build` where it does not).

The plan shows that record in its `## How the graph was derived` section, before the graph, so the human approving the plan sees for each implementation feature whether it builds something new or proves and pins something the component already ships:

- **The section is written from the fields**, by `specfuse pm evidence --initiative <correlation_id> --markdown`; do not write the lines by hand. Prose the PM adds about how the graph was derived (what exists to build on, overlaps with other work) goes under the generated lines, in the same section.
- **The fields are canonical, the section is their rendering.** A human who adds or changes an implementation feature during `plan_review` edits `main_evidence` in the YAML block (a structural edit) and names the feature in the section; the PM fills the evidence in by running Step 3a for that feature when the human asks.
- **A plan with an implementation feature that has no evidence is refused**: Phase A does not emit it and Phase B does not re-ingest it (see each procedure). The check is `specfuse pm evidence --check`; it names the feature and its repo.
- **Plans approved before v1.4 are not refused.** The check is enforced while the registry state is `planning` or `plan_review`; on a later state it reports the entries without evidence and exits `0`. When such an initiative is re-decomposed, the new pass records evidence for every implementation feature as usual. `--strict` enforces whatever the state.

A legacy plan may carry the section as a bold paragraph lead (`**How the graph was derived.**`) instead of a heading; the check reads both.

### Environment (v1.5; #224)

[`task-decomposition`](../task-decomposition/SKILL.md) Step 4a names, on every `qa_execution` entry and on any other entry whose acceptance needs a running host, the `environment` the feature needs: the `host`, the `auth` (with `identity_provider`: what the assertions need from the identity provider, such as the grant type or a consent grant) and the `data` setup, each with whether it exists today and, when it does not, a `resolution` (a feature of this graph builds it, the plan is scoped to what exists, or the assertions that need it were moved). The entry's `preflight` names the checks of `project/preflight.yml` that `specfuse runner` and the QA dispatcher run before starting it.

The plan shows that record in its `## Environment` section, after `## How the graph was derived` and before the graph, so the human approving the plan sees, before any implementation feature is dispatched, whether the QA run at the end of the graph has something to run against:

- **The section is written from the fields**, by the same `specfuse pm evidence --initiative <correlation_id> --markdown` call that writes "How the graph was derived" (it prints both sections, in this order); do not write the lines by hand. Prose the PM adds (a check the project should declare, a piece the human should confirm) goes under the generated lines, in the same section.
- **The fields are canonical, the section is their rendering.** A human who adds a `qa_execution` feature, or changes what one needs, edits `environment` and `preflight` in the YAML block (a structural edit) and names the feature in the section.
- **A plan whose `qa_execution` feature has no environment is refused, and so is one with a piece that does not exist and has no resolution**: Phase A does not emit it and Phase B does not re-ingest it. The check is the same `specfuse pm evidence --check`; it names the feature, its repo and the piece. It also refuses an environment without all three pieces, an `auth` piece that does not say what is needed from the identity provider, a `feature` resolution naming a feature that is not in the graph or that the entry does not depend on, and a `preflight` name `project/preflight.yml` does not declare.
- **A feature that needs a host and names no preflight check is a warning**, shown to the human: nothing would confirm the host before the feature is dispatched.
- **Plans approved before v1.5 are not refused**, as for default-branch evidence: the check is enforced while the registry state is `planning` or `plan_review`.
- **Features that share standing users are serialized by `resources`** (#209): when two entries' `auth` names the same standing test users, both carry the same `resources` entry, `exclusive`. A plan where they do not is corrected in the YAML block before approval; point it out to the human.

A plan with no QA-execution or live-host feature still carries the section; it says that no feature needs a running host.

### Close judge (v1.6; #225)

The loop's terminal judge re-runs a feature's oracle from its own sandbox. It cannot reach a live local host and it times out on a suite longer than its timeout; the human then turns the judge off for that feature, in their own words. Asked at close time, that question costs failed closes and re-arms. It is asked here instead, while the plan is under review.

[`task-decomposition`](../task-decomposition/SKILL.md) Step 4b proposes, on every entry whose `environment.host` is needed and on any entry whose suite outlasts the judge's timeout, a `close_judge`: `mode: default` (the judge runs as usual), `human-proof` (the judge runs and the live proof moves to a human step) or `disabled` (the loop's terminal judge is off for the feature), with a `reason`. An entry without the field is `default`.

The plan shows the mode of each such feature in its `## Close judge` section, after `## Environment` and before the graph:

- **The section is written from the fields**, by the same `specfuse pm evidence --initiative <correlation_id> --markdown` call (it prints the three sections, in this order); do not write the lines by hand. Prose the PM adds goes under the generated lines.
- **The fields are canonical, the section is their rendering.** A human who changes a mode edits `close_judge` in the YAML block (a structural edit) and the feature stays named in the section.
- **A mode other than `default` is the human's decision, asked through `needs_human`.** For **every** entry whose proposed mode is `human-proof` or `disabled`, Phase A adds one item to the registry's `next_step.needs_human`, in the change that flips the state to `plan_review`:

  ```yaml
  needs_human:
    - id: close-judge-f05            # stable: close-judge-<feature id, lower case>
      what: "Confirm the terminal judge mode for F05: disabled (the oracle drives the local HTTPS host, which the judge's sandbox cannot reach)"
      do: "Answer yes, or name the mode you want (default, human-proof, disabled) and why."
      level: stops
      since: "<ISO-8601 now>"
  ```

  One item per feature, never one for the whole plan: the answer is cited per feature. `level: stops`, because the plan is not approved while one is owed.
- **The answer is recorded verbatim, then cited.** When the human replies (in chat, on an issue, in a review), record the reply first with `specfuse pm answer --initiative <INIT> --id close-judge-f05 --via chat|issue-comment|pr-review|pr-comment --text-file <file>` (or `--text "…"`). Then, in the plan file's YAML block, set the entry's `close_judge.answer_ref` to the reference the command printed, `<INIT>#needs_human/close-judge-f05` (a structural edit; Phase B re-ingests it), and regenerate the section's line. When the human chose another mode, write that mode and their reason on the entry first; when they chose `default`, write `mode: default` and keep the `answer_ref`, so the record shows the proposal was put to them. Never write an `answer_ref` for an item that is still owed, and never write the answer's text from memory: it is read with `specfuse pm answer show`.
- **A standing authorization never stands in for that answer** (#212). Its one scope is re-arming a unit after a failure that is not the code's fault; however broad the human's standing instruction reads ("accept your recommendations"), the judge mode of each feature needs their answer for that feature. An `answer_ref` of the form `<INIT>#standing/<id>` is refused by the check, and the message says so.
- **The check is the same command.** `specfuse pm evidence --check` refuses, naming the feature and its repo: a feature whose `environment.host` is needed and that has no `close_judge`; a mode other than `default` without a `reason`; and an `answer_ref` that is a standing authorization, names another initiative, or does not resolve to an answered `needs_human` item of this one. Phase A does not emit such a plan and Phase B does not re-ingest it. A mode other than `default` with no `answer_ref` yet is a **warning** at these two points (the human has just been asked), and a **refusal at approval**: `specfuse pm evidence --check --from-plan --approval`, run with the readiness check just before the human approves (step 5 of §"Human-authoring steps during `plan_review`").
- **Plans approved before v1.6 are not refused**, as for the two sections above: the check is enforced while the registry state is `planning` or `plan_review`.

[`issue-drafting`](../issue-drafting/SKILL.md) copies the mode, the reason and the `answer_ref` into the feature's brief, so the loop feature is armed with the mode from its first gate.

A plan with no such feature still carries the section; it says that no feature needs a live host or changes the terminal judge.

### Feature size (v1.7; #226)

Nothing bounded how large one implementation feature could be, and the first API feature of an initiative tended to take the whole API surface: 21 and 33 work units over 3 to 4 gates in two initiatives of one project, 18 of 33 loop escalations between them, and every dependent feature waiting for the whole of it to merge. [`task-decomposition`](../task-decomposition/SKILL.md) Step 5a now estimates every implementation feature on its graph entry (`size`: `work_units`, `gates`, and the `operations` and hand-written `surfaces` they come from) and splits one above the project's bound along the dependency seam. The bound is the project's, in `project/planning.yml` (`feature_size: {max_work_units, max_gates}`); unset, it is 12 work units and 2 gates.

The plan shows the estimate of each implementation feature in its `## Feature size` section, after `## Close judge` and before the graph:

- **The section is written from the fields**, by the same `specfuse pm evidence --initiative <correlation_id> --markdown` call (it prints the four sections, in this order); do not write the lines by hand. It names the bound and where it comes from, and for a feature above it says by how much, which features depend on it and so wait for the whole of it, and whether the human accepted it. Prose the PM adds goes under the generated lines.
- **The fields are canonical, the section is their rendering.** A human who corrects an estimate edits `size` in the YAML block (a structural edit) and the feature stays named in the section.
- **Above the bound is a warning with an explicit acceptance, not a refusal of the plan under review.** `specfuse pm evidence --check` prints `warning:` lines, and exits `0` on them, for: a feature above the bound that is not accepted; a feature above the bound that other features depend on (each of them waits for the whole feature); an implementation feature with no `size`; an accepted feature that cites no `answer_ref`. Present every such warning to the human with the plan. It refuses only a malformed `size` and an `accepted.answer_ref` that is a standing authorization, names another initiative or does not resolve.
- **The first answer to a warning is the split.** Return to [`task-decomposition`](../task-decomposition/SKILL.md) Step 5a: one slice per consumer set, shared foundations first, each dependent's `depends_on` pointing at the slice it needs. A human who prefers the split makes it in the YAML block, or asks the PM to.
- **The human may accept the larger feature, with a reason.** For **every** feature that stays above the bound, Phase A adds one item to the registry's `next_step.needs_human`, in the change that flips the state to `plan_review`:

  ```yaml
  needs_human:
    - id: feature-size-f01           # stable: feature-size-<feature id, lower case>
      what: "F01 is estimated at 21 work units over 3 gates, above the bound of 12 work units and 2 gates; F02 and F03 depend on it and wait for the whole of it. No dependency seam was found: the surface is one state machine."
      do: "Say to split it (and where), or accept it as it is and say why."
      level: stops
      since: "<ISO-8601 now>"
  ```

  One item per feature. The `what` gives the estimate, the bound, the features that wait and why decomposition did not split it.
- **The answer is recorded verbatim, then cited.** Record the reply first with `specfuse pm answer --initiative <INIT> --id feature-size-f01 --via chat|issue-comment|pr-review|pr-comment --text-file <file>` (or `--text "…"`). When the human accepts, write in the plan file's YAML block `size.accepted: {reason: "<their reason>", answer_ref: "<INIT>#needs_human/feature-size-f01"}` (a structural edit; Phase B re-ingests it) and regenerate the section's line. The `reason` is theirs: take it from `specfuse pm answer show`, never from memory, and never write `accepted` for an item that is still owed. When the human asks for the split instead, make it and write no `accepted`. A human who writes `accepted.reason` in the plan file themselves has given the reason the issue asks for: the missing `answer_ref` stays a warning, and the PM records their words with `specfuse pm answer` and adds the reference.
- **A standing authorization never stands in for that answer** (#212): an `answer_ref` of the form `<INIT>#standing/<id>` is refused by the check.
- **At approval the warning becomes a refusal.** `specfuse pm evidence --check --from-plan --approval`, run just before the human approves (step 5 of §"Human-authoring steps during `plan_review`"), exits `1` for a feature above the bound that is neither split nor accepted, and for a plan whose "Feature size" section is missing or does not name an implementation feature. A missing estimate stays a warning there: say so to the human, who approves knowing which features were not sized.
- **Plans approved before v1.7 are not refused**, as for the sections above: the check is enforced while the registry state is `planning` or `plan_review`, and a plan approved earlier is not warned about missing estimates.

A plan with no implementation feature still carries the section; it says so.
### Assurance (v1.10; #274)

When the registry records an assurance tier, the plan carries an `## Assurance` section (`specfuse pm evidence --markdown` prints it): the tier, and for each owed item whether it is met, planned (and by which feature), missing, or waived (and by whom). `specfuse pm evidence --check --from-plan` warns about a missing item and, with `--approval`, refuses the plan until each one is planned, recorded as delivered, or waived. A waiver is written from the human's own words (`by`, `at`, `reason`, and `answer_ref` when they answered a `needs_human` item); the PM never words one. See [`/docs/assurance.md`](../../../../docs/assurance.md).

### Regeneration (v1.8; #228)

[`task-decomposition`](../task-decomposition/SKILL.md) Step 6c plans a regeneration as its own graph entry: an `implementation` entry carrying `regen` (`groups`, `specs_ref`, `generator_version`, `pr`, `owner`, `acceptance`), on which every feature of the same repo that needs the regenerated code depends, naming the groups in `needs_regen`. The entry's acceptance is that the component's gates are green on the regen branch; its dependents are not dispatched before it is done.

A plan with such entries shows them in a `## Regeneration` section, after `## Environment` and before `## Close judge`:

- **The section is written from the fields**, by the same `specfuse pm evidence --initiative <correlation_id> --markdown` call (it prints the section between "Environment" and "Close judge", and only when the graph has a `regen` entry or a feature with `needs_regen`). A plan that regenerates nothing has no such section.
- **A feature that needs regenerated groups and does not depend on a regen entry of its repo for them is refused**: Phase A does not emit the plan and Phase B does not re-ingest it. The check is the same `specfuse pm evidence --check`; it names the feature, its repo, the groups and the regen entry to depend on (or says the graph has none). It also refuses a `regen` entry that is not an `implementation` entry or lacks `groups`, `specs_ref` or `acceptance`.
- **A regen entry nothing depends on is a warning**, shown to the human.
- **A regen entry needs no default-branch evidence and no size estimate** (#226): it is not listed in "How the graph was derived" or in "Feature size", because it has no loop, so no work units or gates to count. It carries a `close_judge` only if someone gives it an `environment` whose host is needed, which a regeneration does not have.
- **Plans approved before v1.8 are not refused**: the check is enforced while the registry state is `planning` or `plan_review`.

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

Invoked once, after [`task-decomposition`](../task-decomposition/SKILL.md) has written a `feature_graph` into the initiative registry's frontmatter and emitted `feature_graph_drafted`.

### Pre-conditions

The skill confirms, by direct read:

1. `/features/<correlation_id>.md` exists and its frontmatter has `state: planning`.
2. The frontmatter's `feature_graph` is non-empty (decomposition has run).
3. No plan file currently exists at `/features/<correlation_id>-plan.md`. If it does, the skill is running an **emission pass ≥ 2** (re-decomposition has occurred and this is a fresh emission); the existing plan file is overwritten, the `plan_pass` counter is incremented, and the overwrite is the expected behavior.

### Procedure

1. State intent per [`verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §1: "I will emit the plan-review file for `<correlation_id>`."
2. **Refuse a plan without default-branch evidence (v1.4; #223), without a named environment (v1.5; #224), or with a live-host feature whose judge mode is not settled (v1.6; #225).** Run `specfuse pm evidence --initiative <correlation_id> --check`, with `--clone <owner/repo>=<path>` for every component clone at hand. On a non-zero exit, **stop: write no plan file, flip no state, emit no `plan_ready`.** Each error names an implementation feature and its repo (no `main_evidence`, evidence without a path or a searched statement, a commit or path the clone does not have, behaviour that exists planned as `build`), or a QA-execution or live-host feature and its repo (no `environment`, a piece not named, a piece that does not exist with no resolution, a preflight check `project/preflight.yml` does not declare), or a live-host feature with no `close_judge` or a mode other than `default` with no `reason`. The command's `warning:` lines about size (a feature above the project's bound, a feature above it that others depend on, a feature with no estimate; v1.7, #226) do not stop Phase A: answer them with the split of Step 5a where a seam exists, and carry the rest to the human through step 8. Return to [`task-decomposition`](../task-decomposition/SKILL.md) Step 3a for the named implementation features Step 4a for the named QA-execution and live-host features and Step 4b for the judge mode, then run Phase A again. Never write a `close_judge` reason of your own here to get past the check, and never an `answer_ref`: the warning that a mode other than `default` has no `answer_ref` is expected at this point and is answered by step 8. Never write `exists: true` or a resolution here to get past the check. Never fill in `main_evidence` here to get past the check: evidence is what a search of the default branch returned, and Phase A runs none.
3. Construct the plan-file content:
   - Frontmatter `feature_correlation_id: <id>`, `plan_pass: <n>` (1 for initial emission, else the previous pass + 1).
   - The `## How the graph was derived` section: the output of `specfuse pm evidence --initiative <correlation_id> --markdown`, placed before `## Feature graph` (§"How the graph was derived"). On emission pass ≥ 2, regenerate the generated lines and keep the prose the previous plan file had under them.
   - The `## Environment` section: the second section the same `--markdown` call prints, placed after "How the graph was derived" and before `## Feature graph` (§"Environment"). Same rule on emission pass ≥ 2.
   - The `## Close judge` section: the third section the same `--markdown` call prints, placed after "Environment" and before `## Feature graph` (§"Close judge"). Same rule on emission pass ≥ 2.
   - The `## Feature size` section: the fourth section the same `--markdown` call prints, placed after "Close judge" and before `## Feature graph` (§"Feature size"). Same rule on emission pass ≥ 2.
   - The `## Regeneration` section (v1.8; #228), when the graph has a `regen` entry or a feature with `needs_regen`: the section the same `--markdown` call prints between "Environment" and "Close judge", placed there in the plan (§"Regeneration"). The same `--check` in step 2 refuses a plan in which a feature that needs regenerated groups does not depend on its regen entry.
   - Copy `involved_repos`, `autonomy_default`, `verification` (when the registry sets it), and `feature_graph` verbatim into the `## Feature graph` YAML block. Per-entry `resources`, `main_evidence`, `environment`, `preflight`, `close_judge`, `size`, `regen` and `needs_regen` ride inside the graph entries.
   - Generate a `## Feature FNN — <type>, <assigned_repo>` section per feature, in `feature_graph` order. The `### Work unit prompt` subsection starts with a placeholder line (`<draft the work unit prompt for this feature>`) on initial emission. On emission pass ≥ 2, preserve any existing prose from the previous plan file for features whose `id` is unchanged — re-emission is about structural refresh, not prose reset.
   - On emission pass ≥ 2, carry an existing progress log (§"Progress log and amended briefs") over verbatim as the file's last section.
   - **Close verification and resources (v1.3; #211, #209).** Under each implementation entry's heading, before `### Work unit prompt`, add two informational lines: `**Close verification:**` with the entry's `close` and `reason` from `specfuse pm verification --initiative <correlation_id> --json` (`full`: its close runs the full suite; `area`: the gate's tests plus the nearby functional areas), and `**Resources:**` with the entry's `resources` (or `none`). When the graph has `contenders` in `specfuse.orchestrator.resources.assess` (two entries needing one resource, one side exclusive, with no `depends_on` path between them), say so in the plan's opening paragraph: the runner will serialize them at run time; a `depends_on` edge makes the order explicit. Like heading lines, these are regenerated on Phase A emission only and are not machine-read.
4. Write the plan file to `/features/<correlation_id>-plan.md`. Re-read it back; confirm the YAML block parses and the feature ordering matches the source frontmatter, and that `specfuse pm evidence --initiative <correlation_id> --check --from-plan` exits `0` (the file's graph carries the evidence and its "How the graph was derived" names every implementation feature).
5. Update the registry frontmatter: flip `state` from `planning` to `plan_review`. Touch no other field, except the `next_step.needs_human` items of step 8.
6. Construct the `plan_ready` event:
   - `timestamp`: ISO-8601 now.
   - `correlation_id`: the initiative-level ID.
   - `event_type`: `plan_ready`.
   - `source`: `pm`.
   - `source_version`: from `python3 -m specfuse.orchestrator._version pm` at emission time.
   - `payload`: `{"plan_file_path": "features/<id>-plan.md", "task_count": <n>, "plan_pass": <pass>}`, where `task_count` (the field keeps its name) is the number of features in the graph.
7. Pipe the event through `specfuse validate-event`; require exit 0; append to `/events/<root_correlation_id>.jsonl`. Re-read the appended line.
8. **Ask the human to confirm each proposed judge mode (v1.6; #225).** For every entry whose `close_judge.mode` is `human-proof` or `disabled` and that has no `answer_ref`, add one `needs_human` item to the registry's `next_step` (id `close-judge-<feature id, lower case>`, `level: stops`, the mode and the reason in `what`; §"Close judge"), in the same change as step 5, and put the questions to the human with the plan. On emission pass ≥ 2, do not ask again for an entry whose `answer_ref` resolves and whose mode is unchanged; ask again, under a new id (`close-judge-f05-2`), when the mode changed since the answer. **Ask the same way about each feature above the size bound (v1.7; #226):** for every entry whose `size` exceeds the project's bound and that has no `size.accepted`, add one `needs_human` item (id `feature-size-<feature id, lower case>`, `level: stops`, the estimate, the bound and the features that wait in `what`; §"Feature size"). On emission pass ≥ 2, do not ask again for an entry whose acceptance cites a resolving `answer_ref` and whose estimate has not grown; ask again, under a new id (`feature-size-f01-2`), when it has.

### Phase A exit criteria

`plan_ready` is in the event log. Initiative state is `plan_review`. Plan file exists on disk. The skill **does not loop**: control returns to whatever invoked it, and Phase B waits for a separate external trigger. The skill is not a daemon.

### Human-authoring steps during `plan_review`

After Phase A exits, the human authors the plan interactively. The expected sequence is:

1. **Phase A emits the plan file** with the feature graph mirrored from the registry frontmatter. At this point, `required_templates` on the feature objects is **typically absent** — task-decomposition v1 does not populate it (see [`../task-decomposition/SKILL.md`](../task-decomposition/SKILL.md) §Out-of-scope).
2. **The human populates `required_templates` on each feature** — either with a list of needed generator tokens (e.g. `[api-controller, test-plan]`), or with an explicit empty array `[]` if the feature genuinely needs no generator output (conventional for `qa_execution` and `qa_curation` features). This is a **structural edit** that triggers Phase B re-ingest.
3. **Phase B re-ingest's template-coverage re-chain** (§"Template-coverage re-chain") runs the pre-flight check that gates on the `required_templates` field being present on every feature. The re-chain escalates `spec_level_blocker` if any feature is missing the field entirely (absent is different from `[]`).
4. **The human drafts the `### Work unit prompt` prose bodies** — the primary authoring feature during `plan_review`. These are **prose edits** and do NOT trigger re-ingest structurally (see §"Two edit surfaces").
5. **The human answers each size question** (v1.7, #226; §"Feature size"): for a feature above the bound, the split or the acceptance with its reason; the PM records the reply with `specfuse pm answer` and writes the split, or `size.accepted` with the `answer_ref`, in the YAML block. **The human answers each judge-mode question** (v1.6, #225; §"Close judge"): the PM records each reply with `specfuse pm answer` and writes the entry's `close_judge.answer_ref` (and the mode the human chose, when it differs from the proposal) in the YAML block, a structural edit Phase B re-ingests. Then **the PM re-runs the readiness check on the plan as it stands** — [`../readiness-check/SKILL.md`](../readiness-check/SKILL.md), `--stage plan`: the plan now has a feature graph, so the human-load dimension can say whether the human-only steps cluster at the end, and anything that moved since intake (a generator release, a regeneration PR, a new blocking issue) shows up. The PM presents the report; when the human goes ahead with risks, the decision is recorded before approval. With it the PM runs `specfuse pm evidence --initiative <correlation_id> --check --from-plan --approval`; a non-zero exit names each feature whose changed judge mode the human has not answered for, each feature above the size bound that is neither split nor accepted, and a "Feature size" section that does not name an implementation feature; the plan is not put forward for approval until it exits `0`. Its remaining `warning:` lines (a feature with no estimate, an acceptance with no `answer_ref`) are read out to the human with the report.
6. **The human signals approval** per §"Approval signaling", transitioning the initiative to `generating`.

Steps 2 and 4 may be interleaved or repeated in any order; step 5 runs last, just before approval, so the report reflects the plan the human approves; Phase B re-ingest is idempotent and may be called any number of times. The sequence above is the canonical path for a first-time author of an initiative plan.

## Phase B — Re-ingest

Invoked each time the human edits the plan file. The trigger-detection mechanism is outside this skill's scope (see §"Approval signaling" and §"The trigger-detection loop is external"). When invoked, the skill performs the following procedure **from scratch** — no caching of prior reads, no incremental diff, no assumption about which fields changed.

### Procedure

1. State intent: "I will re-ingest the plan-review file for `<correlation_id>`."
2. Read `/features/<correlation_id>-plan.md` in full.
3. Parse the top-level frontmatter. Confirm `feature_correlation_id` matches the target registry file. If it does not, escalate `spec_level_blocker` with reason "plan file's `feature_correlation_id` does not match initiative registry".
4. Extract the `## Feature graph` fenced YAML block. It must be the only fenced YAML block under that heading. Parse it.
5. Build the candidate feature-frontmatter object by merging:
   - `correlation_id`: from the existing registry frontmatter (never taken from the plan file body — the plan file's frontmatter is metadata about the plan file, not about the initiative).
   - `state`: forced to `plan_review` (re-ingest does not change the initiative state).
   - `involved_repos`, `autonomy_default`, `feature_graph`, and `verification`: from the plan file's YAML block. A `verification` key absent from the block removes it from the registry (the default, `every-close`, applies).
6. Validate the candidate against [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json). Any schema failure → escalate `spec_level_blocker` with reason "re-ingest schema validation failed: <error path and message>".
7. Structural validation beyond the schema:
   - **Cycle check** on `feature_graph.depends_on` edges (topological sort must sort all features).
   - **Orphan check**: every `FNN` in any `depends_on` array must match a feature `id`.
   - **Assigned-repo sanity**: every feature's `assigned_repo` ∈ `involved_repos`.
   - **Feature-ID uniqueness**: no duplicate `id`.
   - **Default-branch evidence (v1.4; #223)**: `specfuse pm evidence --initiative <correlation_id> --check --from-plan` exits `0`. It reads the graph from the plan file's YAML block, so an implementation feature the human added or retargeted without `main_evidence`, or one the plan's "How the graph was derived" does not name, fails here and is named in the error. Not applied retroactively: once the plan is approved (a state after `plan_review`), the command reports and exits `0`.
   - **Environment (v1.5; #224)**: the same `--check --from-plan` run. A `qa_execution` feature the human added without `environment`, a piece changed to `exists: false` with no resolution, or a QA-execution or live-host feature the plan's "Environment" section does not name, fails here and is named in the error.
   - **Close judge (v1.6; #225)**: the same `--check --from-plan` run. A live-host feature the human added without `close_judge`, a mode changed to `human-proof` or `disabled` without a `reason`, an `answer_ref` that is a standing authorization or does not resolve to an answered `needs_human` item of this initiative, or such a feature the plan's "Close judge" section does not name, fails here and is named in the error. A changed mode still waiting for the human's answer is a warning here; `--approval` refuses it (§"Human-authoring steps during `plan_review`" step 5).
   - **Feature size (v1.7; #226)**: the same `--check --from-plan` run. A malformed `size`, or a `size.accepted.answer_ref` that is a standing authorization or does not resolve to an answered `needs_human` item of this initiative, fails here and is named in the error. A feature the human enlarged above the bound, one added without an estimate, and a "Feature size" section that does not name an implementation feature are warnings here: re-ingest goes on, the PM regenerates the section and raises the `needs_human` item for a feature newly above the bound; `--approval` refuses the first and the last.
   - **Regeneration gate (v1.8; #228)**: the same `--check --from-plan` run. A feature the human gave `needs_regen` without a `depends_on` path to a regen entry of its repo for those groups, a malformed `regen` entry, or a regen entry or dependent the plan's "Regeneration" section does not name, fails here and is named in the error.
   - **Correlation-ID immutability**: the plan file's YAML block must not attempt to change the initiative correlation ID (step 5 already enforces this, but check explicitly for the case where someone adds a `correlation_id` field inside the YAML block).
   Any failure → escalate `spec_level_blocker`.
8. Write the validated object to `/features/<correlation_id>.md` frontmatter. Preserve the prose body unchanged.
9. Re-read the registry file back. Confirm the frontmatter round-trips.
10. Do **not** emit a `plan_reingested` event. The plan file's git history and the registry file's git history are the audit trail; adding a `plan_reingested` event per edit would add noise without new information.
11. **Run the template-coverage re-chain** (see §"Template-coverage re-chain" below). This is the final step of every successful Phase B pass; it runs unconditionally after structural validation succeeds.

### Template-coverage re-chain

After every successful Phase B structural validation (steps 1–10), Phase B re-invokes the template-coverage-check procedure against the post-edit feature graph. This is **unconditional** — the re-chain runs whether or not `required_templates` or `assigned_repo` changed during the human's edit. Unconditional chaining is preferred over conditional chaining (e.g., "re-run only if `assigned_repo` or `required_templates` changed") for two reasons: (a) it is deterministic and auditable — every Phase B pass leaves a `template_coverage_checked` event in the log, making the coverage status at each re-ingest observable; (b) it avoids change-detection logic that would itself need to be correct and tested.

The re-chain procedure follows the full coverage-check discipline defined in [`../template-coverage-check/SKILL.md`](../template-coverage-check/SKILL.md), applied to the post-edit feature graph now stored in the registry frontmatter. Specifically:

1. **Re-run the pre-flight check (Step 2.5 of template-coverage-check).** If any feature in the post-edit graph is missing the `required_templates` field entirely (the human added a new feature during their edit but did not populate the field), escalate `spec_level_blocker` exactly as the direct coverage-check invocation would:
   - Write the escalation file at `/inbox/human-escalation/<feature_correlation_id>-template-coverage.md` naming the features with the absent field.
   - Append a `human_escalation` event with `reason: spec_level_blocker`, validated through `specfuse validate-event` (exit 0) before append.
   - Return escalation to the caller. Do **not** proceed to emit `template_coverage_checked`. Phase B exits in escalation state; the registry frontmatter has already been written in step 8 — this is acceptable because the frontmatter write was structurally valid; the escalation is about the coverage contract, not structural integrity.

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
       "task_count": <post-edit feature count>
     }
   }
   ```

   Pipe through `specfuse validate-event` (top-level + per-type payload schema per [`/shared/schemas/events/template_coverage_checked.schema.json`](../../../../shared/schemas/events/template_coverage_checked.schema.json)); require exit 0 before appending. Append to `/events/<root_correlation_id>.jsonl`. Re-read the appended line.

**Idempotency:** A Phase B pass on an unchanged plan file (e.g., prose-only edit, or identical structural re-submit) still emits a fresh `template_coverage_checked` event. This is correct — the event asserts "coverage held at `<timestamp>` for this graph shape"; multiple assertions are not harmful and make the audit trail dense rather than sparse.

**Escalation file naming:** Because the re-chain runs after Phase B's structural validation has already succeeded, the escalation file for a coverage failure from the re-chain uses the same path as a primary coverage escalation: `/inbox/human-escalation/<feature_correlation_id>-template-coverage.md`. If an earlier primary coverage escalation file already exists at that path, overwrite it — the new escalation describes the current (post-edit) state of the feature graph, which supersedes the prior escalation.

### What re-ingest does NOT enforce

Re-ingest enforces **structural integrity and schema conformance**, not the full set of heuristics the task-decomposition skill applied at decomposition time. In particular, re-ingest does not check:

- QA feature pairing (every `qa_execution` has a matching `qa_authoring` on the same repo). The human may deliberately decouple them or drop a QA feature entirely; the skill does not second-guess.
- Target-repo inference rules. If the human retargets a feature to a repo whose inference-rule mapping would have assigned a different repo at decomposition time, the human's choice wins. They have context the skill does not.
- Autonomy override heuristics (qa_execution never auto, sensitive-path → supervised). The human can weaken or strengthen autonomy on any feature.

The human is the authority during `plan_review`; the skill validates that their edits are **structurally coherent**, not that they match the agent's original policy. This is by design — the `plan_review` stage exists precisely so the human can override heuristic decisions.

### Phase B exit criteria

Three possible outcomes:

1. **Structural validation failed (steps 1–7):** The skill has escalated `spec_level_blocker` with a specific reason. The initiative state remains `plan_review`. The plan file is untouched. The registry frontmatter is untouched. No `template_coverage_checked` event emitted.

2. **Structural validation passed; template-coverage re-chain failed:** The registry frontmatter has been updated (step 8). The coverage re-chain found either (a) a feature missing `required_templates` or (b) a coverage gap. The skill has escalated `spec_level_blocker` and appended a `human_escalation` event. No `template_coverage_checked` event emitted.

3. **Full success:** The registry frontmatter has been updated and the coverage re-chain passed. One `template_coverage_checked` event is appended to the event log. Control returns to the caller.

Re-ingest is idempotent. Running it twice in a row on an unchanged plan file produces no-op writes (same content) plus a duplicate `template_coverage_checked` emission — both are acceptable. The skill still performs the full read-parse-validate cycle each time; there is no "skip because nothing changed" shortcut.

## Approval signaling

The `plan_review → generating` transition belongs to the human. The human signals approval; the skill does not detect approval by reading the plan file.

The recommended convention for the initial deployment is a **human-escalation-style inbox file** at `/inbox/plan-approved/<correlation_id>.md`, written by the human (or a helper script acting on the human's explicit request). A polling loop detects the file, emits a `plan_approved` event (with `source: human`), and moves the file to an `archive/` subdirectory. This mechanism is consistent with [`escalation-protocol.md`](../../../../shared/rules/escalation-protocol.md) and does not require GitHub labels (which would require an initiative-level tracking issue that does not otherwise exist during `plan_review`).

Alternative signaling mechanisms (GitHub label, commit-message convention, manual event append) are acceptable; the skill is agnostic to the specific mechanism and does not read any signal file. The skill's responsibility ends at writing the registry frontmatter correctly; what the human does next is the polling loop's concern.

### The trigger-detection loop is external

The Phase B re-ingest runs in response to plan-file edits. Detecting that edits have occurred is not this skill's responsibility. Candidate mechanisms (any of which are acceptable, depending on deployment):

- A polling loop that `git diff`s the plan file against its last-ingested revision.
- A git post-commit hook that invokes the skill.
- A manual CLI (`scripts/reingest-plan.sh INIT-YYYY-NNNN`) the human runs after each edit.
- A file-watcher (inotify / FSEvents) during local development.

The skill is a function the loop calls; it is not a daemon. Choosing a trigger mechanism is a deployment decision and lives in the orchestrator's runtime scripts, not in this skill.

## Verification

Before the human signals approval (step 5 of §"Human-authoring steps during `plan_review`"):

- `specfuse pm readiness --stage plan --initiative <INIT> --github` ran on the current plan and its report was presented to the human; a `go-with-risks` or `wait` the human chose to go ahead on is recorded in the decision log (`specfuse pm decisions check` exits 0).
- `specfuse pm evidence --initiative <correlation_id> --check --from-plan --approval` exits `0` (v1.6, #225): every feature whose judge mode is `human-proof` or `disabled` cites, in `close_judge.answer_ref`, the human's recorded answer to its `needs_human` item, and none cites a standing authorization. The same exit `0` says (v1.7, #226) that no implementation feature is above the project's size bound without `size.accepted.reason`, and that "Feature size" names each implementation feature; the warnings it still prints were shown to the human.

Before returning from Phase A:

- `specfuse pm evidence --initiative <correlation_id> --check` exited `0` before anything was written, and `--check --from-plan` exits `0` on the written file (v1.4, #223): this covers the default-branch evidence of every implementation feature and the environment of every QA-execution and live-host feature (v1.5, #224), and that every live-host feature names its judge mode (v1.6, #225).
- One `needs_human` item (`level: stops`, a stable id) is in the registry's `next_step` for every entry whose proposed judge mode is `human-proof` or `disabled` and has no `answer_ref` (v1.6, #225).
- The written file's `## Feature size` names every implementation feature, and one `needs_human` item (`feature-size-<id>`, `level: stops`) is in the registry's `next_step` for every entry above the project's size bound that has no `size.accepted` (v1.7, #226).
- The same two runs cover the regeneration gate (v1.8, #228): every feature with `needs_regen` depends on a regen entry of its repo for those groups, and the plan's "Regeneration" section names each regen entry and each such feature.
- The plan file exists at the declared path.
- The YAML block inside the plan file parses and matches the source frontmatter.
- The registry frontmatter's `state` is `plan_review`.
- The `plan_ready` event passed `specfuse validate-event` (exit 0) and is the last line of the initiative's event log.
- `source_version` on the event was produced by `python3 -m specfuse.orchestrator._version pm` at emission.
- No path written is in [`never-touch.md`](../../../../shared/rules/never-touch.md).

Before returning from Phase B (success — full pass):

- The registry frontmatter re-validates against [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json).
- Topological sort of `depends_on` succeeds; no cycles.
- No orphan `FNN` references.
- Every `assigned_repo` ∈ `involved_repos`.
- No duplicate feature IDs.
- `specfuse pm evidence --check --from-plan` exits `0`: every implementation feature has default-branch evidence and is named in "How the graph was derived", and every QA-execution and live-host feature has its environment, with no unresolved missing piece, and is named in "Environment", and every live-host feature has its `close_judge`, with a reason for a mode other than `default` and no `answer_ref` that fails to resolve, and is named in "Close judge".
- The registry file's prose body is byte-identical to its pre-ingest content. The skill touches the frontmatter only.
- The template-coverage re-chain (§"Template-coverage re-chain") ran against the post-edit graph and passed.
- A `template_coverage_checked` event passed `specfuse validate-event` (top-level + per-type payload schema) with exit 0, was appended to the event log, and was re-read.
- `source_version` on the `template_coverage_checked` event was produced by `python3 -m specfuse.orchestrator._version pm` at emission time.

Before returning from Phase B (escalation — structural validation failed):

- No write was made to the registry frontmatter. Plan file untouched. No `template_coverage_checked` event emitted.
- A `human_escalation` event was appended and validated (exit 0).

Before returning from Phase B (escalation — re-chain failed):

- The registry frontmatter was updated (structural validation passed).
- No `template_coverage_checked` event was emitted.
- A `human_escalation` event was appended and validated (exit 0).
- The escalation file at `/inbox/human-escalation/<feature_correlation_id>-template-coverage.md` names the specific cause (absent `required_templates` field on one or more features, or a missing token gap).

Failure handling per [`verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §3: locally-correctable failures retry; three consecutive failures → `spinning_detected`; fundamentally-blocked → `spec_level_blocker`.

## Worked example

Initiative `INIT-2026-0051 — Widget search by tag`. The task-decomposition skill (2.2) ran first and produced a three-feature graph on a single repo.

### Initial registry frontmatter (after 2.2, before 2.3 Phase A)

```yaml
---
correlation_id: INIT-2026-0051
state: planning
involved_repos:
  - acme/api-sample
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api-sample
    main_evidence:
      status: not-found
      commit: 4d7f0c3
      searched: "git grep -n -i 'SearchByTag' 4d7f0c3 -- src"
      approach: build
    size: {work_units: 4, gates: 1}
  - id: F02
    type: qa_authoring
    depends_on: []
    assigned_repo: acme/api-sample
  - id: F03
    type: qa_execution
    depends_on: [F01, F02]
    assigned_repo: acme/api-sample
    preflight: [api-up]
    environment:
      host: {needs: "the API on the local HTTPS host", exists: true}
      auth: {needs: none}
      data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
    close_judge: {mode: default, reason: "the test fixture starts the API inside the sandbox that runs the oracle"}
---
```

### Phase A — emission

`specfuse pm evidence --initiative INIT-2026-0051 --check` exits `0`: F01, the only implementation feature, carries `main_evidence`, and F03, the `qa_execution` feature, carries its `environment` (a host and seeded data that exist today, no auth) and names the `api-up` check `project/preflight.yml` declares; because it needs a host it also carries `close_judge`, here `mode: default` (the fixture starts the API inside the sandbox that runs the oracle, so the judge can re-run it) and no `needs_human` item is raised. F01's `size` (4 work units, 1 gate) is within the default bound of 12 work units and 2 gates, so the command prints no size warning; had it been estimated at 21 work units over 3 gates, the command would still exit `0`, with a `warning:` naming F01 and a second one naming F03, which depends on it, and Phase A would add the `needs_human` item `feature-size-f01`. Had task-decomposition proposed `disabled`, Phase A would add the `needs_human` item `close-judge-f03` and the plan could not be approved before the human's answer is recorded and cited. Had F03 carried no `environment`, the command would exit `1` with `error: F03 (acme/api-sample): no `environment` on the entry …`. Had it carried none, the command would exit `1` with `error: F01 (acme/api-sample): implementation feature has no evidence from the default branch of acme/api-sample. …` and Phase A would stop here, with no plan file, no state flip and no `plan_ready`.

The skill writes `/features/INIT-2026-0051-plan.md`:

````markdown
---
feature_correlation_id: INIT-2026-0051
plan_pass: 1
---

# Plan review — INIT-2026-0051

Edit the YAML block under "## Feature graph" to adjust structural fields
(dependencies, autonomy, repo assignments, involved repos). Edit the prose
under each "### Work unit prompt" section to co-author the prompt draft
that the issue-drafting skill will consume. The `## Feature FNN …` heading
line is regenerated on every round-trip; edits to it are ignored.

## How the graph was derived

Each implementation feature was checked against its repo's default branch before it was planned (#223). Where the behaviour is already there, the feature validates and pins it instead of building it.

- **F01** (`acme/api-sample`, build): not found on main at `4d7f0c3`; searched: git grep -n -i 'SearchByTag' 4d7f0c3 -- src.

## Environment

What each QA-execution or live-host feature needs running, and whether it exists today (#224). A piece that does not exist names the feature that builds it, or how the plan was scoped or the assertions moved.

- **F03** (`acme/api-sample`, qa_execution; preflight: api-up):
  - host: the API on the local HTTPS host — exists today.
  - auth: not needed.
  - data: three widgets with tags (the functional-test seed script) — exists today.

## Close judge

How the close of each feature that needs a live host, or whose suite outlasts the judge's timeout, is judged (#225). A mode other than default is the human's decision: it is proposed here and cites the recorded answer once given.

- **F03** (`acme/api-sample`, qa_execution): default: the terminal judge runs as usual — the test fixture starts the API inside the sandbox that runs the oracle.

## Feature size

The estimated size of each implementation feature (#226), against the project's bound of 12 work units and 2 gates per feature (the default; set it in `project/planning.yml`). A feature above the bound is split along the dependency seam, so each dependent waits only for the slice it needs, or the human accepts it as it is, with a reason.

- **F01** (`acme/api-sample`, implementation): 4 work units over 1 gate.

## Feature graph

```yaml
involved_repos:
  - acme/api-sample
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api-sample
    main_evidence:
      status: not-found
      commit: 4d7f0c3
      searched: "git grep -n -i 'SearchByTag' 4d7f0c3 -- src"
      approach: build
    size: {work_units: 4, gates: 1}
  - id: F02
    type: qa_authoring
    depends_on: []
    assigned_repo: acme/api-sample
  - id: F03
    type: qa_execution
    depends_on: [F01, F02]
    assigned_repo: acme/api-sample
    preflight: [api-up]
    environment:
      host: {needs: "the API on the local HTTPS host", exists: true}
      auth: {needs: none}
      data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
    close_judge: {mode: default, reason: "the test fixture starts the API inside the sandbox that runs the oracle"}
```

## Feature F01 — implementation, acme/api-sample

### Work unit prompt

<draft the work unit prompt for this feature>

## Feature F02 — qa_authoring, acme/api-sample

### Work unit prompt

<draft the work unit prompt for this feature>

## Feature F03 — qa_execution, acme/api-sample

### Work unit prompt

<draft the work unit prompt for this feature>
````

The registry frontmatter's `state` flips to `plan_review`. A `plan_ready` event is appended:

```json
{
  "timestamp": "2026-04-22T19:00:00Z",
  "correlation_id": "INIT-2026-0051",
  "event_type": "plan_ready",
  "source": "pm",
  "source_version": "1.0.0",
  "payload": {
    "plan_file_path": "features/INIT-2026-0051-plan.md",
    "task_count": 3,
    "plan_pass": 1
  }
}
```

### Human edit (non-trivial)

The human, reviewing the plan, decides three things:

1. The search logic belongs in the persistence repo, not the API repo. F01 is retargeted to `acme/persistence-sample`, and `involved_repos` gains that repo. The evidence recorded for F01 was read on `acme/api-sample`, so the human asks the PM to run task-decomposition Step 3a for F01 on the new repo; the PM searches `acme/persistence-sample` at `9c1e2ab`, finds nothing, and the plan's `main_evidence` for F01 and its line in "How the graph was derived" are replaced with that result.
2. The test plan (F02) should be authored after the implementation exists (the human wants to test against the real impl shape). F02's `depends_on` becomes `[F01]`.
3. F02's work unit prompt is tightened from a placeholder to a specific directive.

The human edits the plan file:

````markdown
## How the graph was derived

- **F01** (`acme/persistence-sample`, build): not found on main at `9c1e2ab`; searched: git grep -n -i 'SearchByTag' 9c1e2ab -- src.

## Environment

- **F03** (`acme/api-sample`, qa_execution; preflight: api-up):
  - host: the API on the local HTTPS host — exists today.
  - auth: not needed.
  - data: three widgets with tags (the functional-test seed script) — exists today.

## Close judge

- **F03** (`acme/api-sample`, qa_execution): default: the terminal judge runs as usual — the test fixture starts the API inside the sandbox that runs the oracle.

## Feature size

- **F01** (`acme/persistence-sample`, implementation): 4 work units over 1 gate.

## Feature graph

```yaml
involved_repos:
  - acme/api-sample
  - acme/persistence-sample
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/persistence-sample
    main_evidence:
      status: not-found
      commit: 9c1e2ab
      searched: "git grep -n -i 'SearchByTag' 9c1e2ab -- src"
      approach: build
    size: {work_units: 4, gates: 1}
  - id: F02
    type: qa_authoring
    depends_on: [F01]
    assigned_repo: acme/api-sample
  - id: F03
    type: qa_execution
    depends_on: [F01, F02]
    assigned_repo: acme/api-sample
    preflight: [api-up]
    environment:
      host: {needs: "the API on the local HTTPS host", exists: true}
      auth: {needs: none}
      data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
    close_judge: {mode: default, reason: "the test fixture starts the API inside the sandbox that runs the oracle"}
```

## Feature F01 — implementation, acme/api-sample

### Work unit prompt

<draft the work unit prompt for this feature>

## Feature F02 — qa_authoring, acme/api-sample

### Work unit prompt

Author a test plan for the tag-search widget endpoint. Cover: (a) happy-path
lookup by single tag, (b) multi-tag intersection semantics, (c) empty-result
behavior, (d) tag normalization (case, whitespace). Read the implementation
in acme/persistence-sample's search port before finalizing assertions;
the behavior the tests assert must match what F01 delivers, not a
speculative contract.

## Feature F03 — qa_execution, acme/api-sample

### Work unit prompt

<draft the work unit prompt for this feature>
````

Note: the `## Feature F01 — implementation, acme/api-sample` heading still says `api-sample`, unchanged by the human. That heading is a rendering artifact from Phase A; **Phase B does not regenerate heading lines** (see §"Two edit surfaces" — headings are regenerated on Phase A emission only, YAML is canonical). The heading will stay stale until the next Phase A emission. The human does not need to re-write heading lines, and the machine reads F01's target repo from the YAML block, not the heading.

### Phase B — re-ingest

The skill, invoked by whatever external trigger detected the edit:

1. Reads the plan file. Frontmatter `feature_correlation_id` matches. ✓
2. Extracts the `## Feature graph` YAML block.
3. Builds the candidate frontmatter:
   ```yaml
   correlation_id: INIT-2026-0051  # from existing frontmatter
   state: plan_review              # forced
   involved_repos:
     - acme/api-sample
     - acme/persistence-sample
   autonomy_default: review
   feature_graph:
     - id: F01
       type: implementation
       depends_on: []
       assigned_repo: acme/persistence-sample
       main_evidence:
         status: not-found
         commit: 9c1e2ab
         searched: "git grep -n -i 'SearchByTag' 9c1e2ab -- src"
         approach: build
       size: {work_units: 4, gates: 1}
     - id: F02
       type: qa_authoring
       depends_on: [F01]
       assigned_repo: acme/api-sample
     - id: F03
       type: qa_execution
       depends_on: [F01, F02]
       assigned_repo: acme/api-sample
       preflight: [api-up]
       environment:
         host: {needs: "the API on the local HTTPS host", exists: true}
         auth: {needs: none}
         data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
       close_judge: {mode: default, reason: "the test fixture starts the API inside the sandbox that runs the oracle"}
   ```
4. Schema validation: passes. ✓
5. Cycle check: `F01 → F02 → F03`, topologically sorted. ✓
6. Orphan check: `{F01, F02}` ⊆ `{F01, F02, F03}`. ✓
7. Assigned-repo sanity: `{persistence-sample, api-sample, api-sample}` ⊆ `{api-sample, persistence-sample}`. ✓
8. Feature-ID uniqueness: `{F01, F02, F03}` all distinct. ✓
9. Default-branch evidence: `specfuse pm evidence --initiative INIT-2026-0051 --check --from-plan` exits `0`; F01 has `main_evidence` and is named in "How the graph was derived"; F03 has its `environment` and is named in "Environment", and its `close_judge` and is named in "Close judge". ✓ (Had the human retargeted F01 and deleted its evidence, this is where re-ingest would stop, naming F01.)
10. Writes the frontmatter.
11. Re-reads; confirms.
12. **No event emitted.** Re-ingest is silent.

The registry frontmatter is now:

```yaml
---
correlation_id: INIT-2026-0051
state: plan_review
involved_repos:
  - acme/api-sample
  - acme/persistence-sample
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/persistence-sample
    main_evidence:
      status: not-found
      commit: 9c1e2ab
      searched: "git grep -n -i 'SearchByTag' 9c1e2ab -- src"
      approach: build
    size: {work_units: 4, gates: 1}
  - id: F02
    type: qa_authoring
    depends_on: [F01]
    assigned_repo: acme/api-sample
  - id: F03
    type: qa_execution
    depends_on: [F01, F02]
    assigned_repo: acme/api-sample
    preflight: [api-up]
    environment:
      host: {needs: "the API on the local HTTPS host", exists: true}
      auth: {needs: none}
      data: {needs: "three widgets with tags (the functional-test seed script)", exists: true}
    close_judge: {mode: default, reason: "the test fixture starts the API inside the sandbox that runs the oracle"}
---
```

The prose body of the registry file is unchanged. A `git diff` on the registry file shows the added `involved_repos` entry, the retargeted `assigned_repo` on F01 with its replaced `main_evidence` (commit and `searched`), and the `depends_on: [F01]` on F02 — and nothing else. The plan file's `git diff` shows the corresponding YAML edits plus the prose edit under F02's prompt section. Both diffs are readable line-by-line.

### Next steps (outside this skill)

The human, satisfied, signals approval — e.g. by writing `/inbox/plan-approved/INIT-2026-0051.md`. A polling loop detects the file, emits `plan_approved` with `source: human`, and begins the `plan_review → generating` flip. None of that is the plan-review skill's concern.

## What this skill does not do

- It does **not** flip `plan_review → generating`. That transition is the human's, per architecture §6.3.
- It does **not** emit `plan_approved`. The human emits it (directly or via a helper).
- It does **not** detect plan-file edits. The trigger-detection loop is external; this skill is a function, not a daemon.
- It does **not** modify the registry file's prose body. It writes the frontmatter only.
- It does **not** emit a `plan_reingested` event on re-ingest. Git history is the primary audit surface for per-edit changes; the `template_coverage_checked` event emitted by the re-chain (§"Template-coverage re-chain") provides the machine-readable signal that re-ingest succeeded and coverage held.
- It does **not** re-apply task-decomposition heuristics (QA pairing, target-repo inference rules, autonomy override rules) on re-ingest. The human is the authority during `plan_review`; the skill validates structural integrity only.
- It does **not** search a component repo, and does not write `main_evidence`. It shows the evidence task-decomposition recorded and refuses a plan that lacks it (#223).
- It does **not** decide whether a host, a token or a data set exists, and does not run a preflight check. It shows the environment task-decomposition recorded and refuses a plan that lacks it (#224); the checks run at dispatch.
- It does **not** choose a feature's judge mode, and does not accept one on the human's behalf: it shows the proposal, asks through `needs_human`, records the reply with `specfuse pm answer` and cites it. A standing authorization is never that reply (#225, #212).
- It does **not** estimate a feature, and does not accept a feature above the size bound on the human's behalf: it shows the estimates against the project's bound, asks through `needs_human`, and records the split or the human's acceptance with its reason (#226).
- It does **not** draft GitHub issue bodies. That is [`../issue-drafting/SKILL.md`](../issue-drafting/SKILL.md) (WU 2.4), invoked after `plan_approved` and the state flip to `generating`.

## References

- [`/docs/orchestrator-architecture.md`](../../../../docs/orchestrator-architecture.md) §6.1 (feature state machine, which the initiative follows — `planning`, `plan_review`, `generating`), §6.3 (transition ownership — PM owns `planning → plan_review`, human owns `plan_review → generating`).
- [`/shared/schemas/feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json) — the canonical schema Phase B re-ingest validates against.
- [`/shared/schemas/event.schema.json`](../../../../shared/schemas/event.schema.json) — includes `plan_ready` (this skill), `plan_approved` (human-emitted), `plan_generated` (Specfuse, after approval).
- [`/shared/rules/state-vocabulary.md`](../../../../shared/rules/state-vocabulary.md) — single-owner invariants on state transitions.
- [`/shared/rules/verify-before-report.md`](../../../../shared/rules/verify-before-report.md) — the four-step discipline every action here sits under.
- [`/shared/rules/role-switch-hygiene.md`](../../../../shared/rules/role-switch-hygiene.md) — re-read before this skill runs.
- [`/shared/rules/escalation-protocol.md`](../../../../shared/rules/escalation-protocol.md) — inbox conventions for human signaling, relied on by the suggested `plan_approved` mechanism.
- [`../task-decomposition/SKILL.md`](../task-decomposition/SKILL.md) — the upstream skill whose output this one materializes for review.
- [`/docs/default-branch-evidence.md`](../../../../docs/default-branch-evidence.md) — `main_evidence`, `specfuse pm evidence` and the "How the graph was derived" section (#223).
- [`/docs/environment-and-preflight.md`](../../../../docs/environment-and-preflight.md) — `environment`, `preflight`, `project/preflight.yml`, `specfuse pm preflight` and the `## Environment` section (#224).
- [`/docs/close-judge.md`](../../../../docs/close-judge.md) — `close_judge`, the `needs_human` confirmation, `--approval` and the `## Close judge` section (#225).
- [`/docs/feature-size.md`](../../../../docs/feature-size.md) — `size`, the bound in `project/planning.yml`, the acceptance of a larger feature and the `## Feature size` section (#226).
- [`../template-coverage-check/SKILL.md`](../template-coverage-check/SKILL.md) — the sibling skill Phase B chains to after every successful structural validation; see §"Template-coverage re-chain" for the full chaining contract including escalation paths.
- [`/shared/schemas/events/template_coverage_checked.schema.json`](../../../../shared/schemas/events/template_coverage_checked.schema.json) — per-type payload schema for the `template_coverage_checked` event emitted by the re-chain.
- [`../issue-drafting/SKILL.md`](../issue-drafting/SKILL.md) — the downstream skill that consumes the approved plan (WU 2.4).
- [`../../CLAUDE.md`](../../CLAUDE.md) — the PM role config orchestrating this skill alongside its siblings.
- [`/docs/orchestrator-implementation-plan.md`](../../../../docs/orchestrator-implementation-plan.md) §"Work unit 2.3 — Plan-review UX skill" — the work unit that authored this skill.
