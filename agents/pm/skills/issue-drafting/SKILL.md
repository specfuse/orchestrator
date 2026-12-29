# PM agent — issue-drafting skill (v2.0)

> v2.0 (#270): initiative-first. The skill drafts one **feature issue** per entry of the initiative's `feature_graph`: title `[INIT-YYYY-NNNN/FNN] <summary>`, the pick label by feature type (`specfuse:feature` for an implementation feature, `specfuse:qa-feature` for a `qa_*` feature) plus `initiative:INIT-YYYY-NNNN`, `type:*`, `autonomy:*` and `state:*`; the idempotency search uses that title prefix; the body is the brief the loop (or the QA agent) works from. Every drafting discipline is unchanged. The legacy `FEAT` / `task_graph` case is stated once, under "Legacy feature registries".

## Purpose

This skill is the PM agent's outgoing contract with every downstream component loop and the QA agent. It takes the approved feature graph materialized by [`../plan-review/SKILL.md`](../plan-review/SKILL.md) and, for each feature, drafts the feature's issue body against [`/shared/templates/work-unit-issue.md`](../../../../shared/templates/work-unit-issue.md), opens the issue on the correct component repo with the labels that let it be picked up, and emits the corresponding event. For features with no dependencies, the skill additionally flips the issue's `state:pending` label to `state:ready` and emits `task_ready` in the same pass.

**The issue is how a feature is dispatched, and its body is the brief.** An implementation feature's issue is picked up by the component repo's loop: the loop lists open issues carrying `specfuse:feature`, reads the `[INIT-YYYY-NNNN/FNN]` id from the title and the `initiative:`, `type:` and `autonomy:` labels, and, when it adopts the feature, copies the issue body under the loop feature's objective. The loop then plans the feature's gates and work units itself; the brief states the goal, the acceptance criteria, the boundaries and the verification, and never a list of work units. A `qa_*` feature's issue carries `specfuse:qa-feature` instead and is dispatched to the QA agent by the QA dispatcher (`specfuse.orchestrator.qa_dispatcher`). The poller and the QA dispatcher select issues by those two pick labels (`poller.list_feature_issues`, `qa_dispatcher.QA_LABEL`): **an issue without its pick label is never picked up, and the poller never sees its state.**

The skill's core discipline is inherited — not negotiated. Every factual claim about the target component repo's state that appears in an issue body must be re-verified against the repo at drafting time, with the verification recorded on a durable surface so a reviewer reading the issue later can reconstruct what was checked and how. This is the Phase 1 retrospective's Finding 3 response to the WU 1.5 Task B failure mode: an issue whose "Out of scope" bullet excluded controller-level tests "by symmetry with the other widget endpoints" when `WidgetsControllerTests.cs` already existed on `main`, forcing an in-flight body amendment mid-task. The contract lives in [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md) and must not be paraphrased away here.

## Scope

In scope:

- Reading the approved feature graph from the initiative registry frontmatter and the per-feature work unit prompt (the feature's brief) from the plan-review file.
- Re-reading the target component repo's state at drafting time for every claim the body is about to make — no transitive trust on earlier reads in the session, including reads performed during decomposition (WU 2.2) or plan-review re-ingest (WU 2.3).
- Drafting a `work-unit-issue.md`-compliant body for each feature and recording the verification evidence inline at the end of the `## Context` section.
- Carrying the feature's terminal judge mode, its reason and the human's recorded answer from the graph entry's `close_judge` into the body, so the loop feature is armed with it when it is adopted and not at its close (v1.6, #225).
- Performing an idempotency check against the target repo before creating any issue.
- Opening the GitHub issue with the correct title, body, and labels, including the pick label for the feature's type and the `initiative:` label.
- Emitting `task_created` for every opened issue; for features whose `depends_on` is empty, additionally flipping the state label `pending → ready` and emitting `task_ready` in the same pass. The event types keep their names (generic unit-lifecycle events); they carry the feature-level correlation ID.
- Emitting `feature_state_changed(generating → in_progress)` on the first invocation to successfully append a `task_created` event for the initiative — the skill's idempotence guard (event-log read for a prior transition) ensures at most one emission per initiative. Operationalizes the ownership documented in [`../../CLAUDE.md`](../../CLAUDE.md) §"Entry transitions owned" and §"Output artifacts and where they go" (WU 3.10 absorption of Phase 3 retrospective finding F3.4).

Out of scope (belongs to another skill, the loop, or another role):

- Producing the feature graph — [`../task-decomposition/SKILL.md`](../task-decomposition/SKILL.md) (WU 2.2).
- Drafting, re-ingesting, or approving the plan-review file — [`../plan-review/SKILL.md`](../plan-review/SKILL.md) (WU 2.3).
- Planning a feature's gates and work units — the component loop that adopts the feature. The brief does not list them.
- Flipping `pending → ready` for features with one or more dependencies — [`../dependency-recomputation/SKILL.md`](../dependency-recomputation/SKILL.md) (WU 2.5), automated by the poller. The issue-drafting skill owns the `pending → ready` flip **only** when `depends_on: []`, as a simultaneous operation with issue creation. Every other ready-flip in the initiative's lifetime is WU 2.5's.
- Verifying Specfuse template coverage for any feature — [`../template-coverage-check/SKILL.md`](../template-coverage-check/SKILL.md) (WU 2.6).
- Verifying claims about orchestrator-internal state (event log, initiative registry, labels). Those surfaces have their own disciplines ([`verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §3, the feature-frontmatter and event schemas). The `issue-drafting-spec.md` contract scopes out orchestrator-internal claims explicitly.
- Co-authoring the work unit prompt with the human. That co-authorship happens during `plan_review` in [`../plan-review/SKILL.md`](../plan-review/SKILL.md); this skill consumes the approved prompt and reshapes it into a template-compliant issue body.

## Legacy feature registries

A registry minted before initiatives existed (`/features/FEAT-YYYY-NNNN.md`) holds a `task_graph` instead of a `feature_graph`. The entry shape is the same (`$defs/task` in [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json)); ids are `TNN` and sub-unit correlation IDs `FEAT-YYYY-NNNN/TNN`. Its issues are titled `[FEAT-YYYY-NNNN/TNN] <summary>`, the idempotency search uses that prefix, and they carry the `state:*`, `type:*` and `autonomy:*` labels only, as before: no pick label and no `initiative:` label, because nothing dispatches them by label. Apply this skill to such a registry with those substitutions; every drafting discipline applies unchanged. New registries are initiatives.

## The feature issue contract

What the pickers read, and so what every feature issue must carry (the loop's `gh_features` and `adopt_feature`, the poller's `list_feature_issues`, the QA dispatcher):

| Element | Value | Who reads it |
|---|---|---|
| Title | `[INIT-YYYY-NNNN/FNN] <summary>` — the id first, then a one-line summary | the loop (feature id and title of the loop feature), the poller and QA dispatcher (matching the issue to its graph entry), this skill's idempotency search |
| Pick label | `specfuse:feature` for an `implementation` feature (a planned regeneration entry included: the poller only sees the state of an issue that carries a pick label, and the runner never starts a loop for a regen entry); `specfuse:qa-feature` for `qa_authoring`, `qa_execution` and `qa_curation` | the loop's pick list (`specfuse:feature`), the QA dispatcher (`specfuse:qa-feature`), the poller (both) |
| `initiative:INIT-YYYY-NNNN` | the initiative the feature belongs to | the loop (the loop feature's initiative) |
| `type:<slug>` | `type:implementation`, `type:qa-authoring`, `type:qa-execution`, `type:qa-curation` | the loop, the QA agent |
| `autonomy:<level>` | `autonomy:auto`, `autonomy:review` or `autonomy:supervised`: the entry's `autonomy`, else the initiative's `autonomy_default` | the loop (defaults to `review` when absent) |
| `state:<state>` | `state:pending`, or `state:ready` for a feature with no dependencies | the poller (dependency recomputation), the dispatchers |
| Body | the brief, against [`work-unit-issue.md`](../../../../shared/templates/work-unit-issue.md) | the loop copies it under the loop feature's objective when it adopts the feature; the QA agent works from it |

Exactly one pick label, one `initiative:`, one `type:*`, one `autonomy:*` and one `state:*` label per issue. Create a label that does not yet exist on the repo before opening the issue (`gh label create <name> --repo <owner>/<repo> --force` is idempotent).

## Inputs

The skill reads, in order, per feature it drafts:

1. The initiative registry at `/features/<INIT>.md` — the `feature_graph` entry for the target feature (`id`, `type`, `depends_on`, `assigned_repo`, optional per-feature `autonomy`, and `regen` when it is a regeneration entry), plus `involved_repos` and `autonomy_default` for fallback.
2. The plan-review file at `/features/<INIT>-plan.md` — the `### Work unit prompt` section for the target feature, which is the free-form prose the issue-drafting skill reshapes into the five-section `work-unit-issue.md` structure.
3. [`/shared/templates/work-unit-issue.md`](../../../../shared/templates/work-unit-issue.md) — the template whose five mandatory `##` sections the body must match. Now at v1.1 (WU 2.13); includes the optional `deliverable_repo` frontmatter field and optional `## Deliverables` section added in that WU. Its frontmatter keys are kept as they are and filled with the feature's values: `correlation_id` is the feature-level `INIT-YYYY-NNNN/FNN`, `task_type` the feature's type, `depends_on` the feature's `FNN` dependencies.
4. [`/shared/templates/work-unit-issue.example.md`](../../../../shared/templates/work-unit-issue.example.md) — the fully-worked example, used as a shape reference for tone and section fill.
5. [`/shared/schemas/labels.md`](../../../../shared/schemas/labels.md) — the label taxonomy (`state:*`, `type:*`, `autonomy:*`); the pick labels and `initiative:` are in §"The feature issue contract" above.
6. [`/shared/schemas/event.schema.json`](../../../../shared/schemas/event.schema.json) — the event contract. Both `task_created` and `task_ready` are already in the `event_type` enum; no schema extension is required.
7. [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md) — the inherited contract. Re-read per invocation; the skill implements its §Discipline clauses literally.
8. **The initiative's verification plan** (v1.5, #211), for an implementation feature of an `INIT-` initiative: `specfuse pm verification --initiative <INIT> --json`, run at drafting time (never reused from an earlier run: a feature added since moves the stamp). Its `features[]` entry for the target feature gives `close` (`full` or `area`) and the `stamp` sentence §Step 3 copies into the body.
9. **The feature's judge mode** (v1.6, #225), when its graph entry carries `close_judge`: `mode`, `reason` and `answer_ref` from the registry, and, for a mode other than `default`, the human's recorded answer the reference names, read at drafting time with `specfuse pm answer show --ref "<answer_ref>" --text-only`.
10. **The target component repo, at drafting time.** This is the load-bearing re-read. The skill uses `gh` / `git` / direct filesystem reads against the freshly-fetched `main` branch of `<assigned_repo>` to resolve every claim the draft body is about to make.
11. This skill and [`../../CLAUDE.md`](../../CLAUDE.md) — re-read on every invocation per [`/shared/rules/role-switch-hygiene.md`](../../../../shared/rules/role-switch-hygiene.md).

## Outputs

Per feature drafted:

- A GitHub issue in `<assigned_repo>`, title `[INIT-YYYY-NNNN/FNN] <summary>`, body conforming to [`/shared/templates/work-unit-issue.md`](../../../../shared/templates/work-unit-issue.md) v1, labels: the pick label for the feature's type (`specfuse:feature` for an implementation feature, `specfuse:qa-feature` for a `qa_*` feature) + `initiative:INIT-YYYY-NNNN` + the applicable `type:*` + `autonomy:*` + `state:pending` (or `state:ready` for no-dep features).
- One `task_created` event appended to `/events/<root_correlation_id>.jsonl` (the root is the initiative's ID: one log per initiative), validated by `specfuse validate-event` with exit `0`.
- For no-dep features only: one `task_ready` event appended to the same log, emitted after the label flip and after re-reading the labels back.

No writes to component-repo code paths. No writes to `/product/`, `/overrides/`, or `/business/`. **The only initiative-state transition the skill owns is `generating → in_progress`**, emitted via §Step 12 on the first invocation to successfully append a `task_created` event for the initiative. No other initiative-level transitions are performed by this skill — all others belong to different roles (human for `plan_review → generating` and `in_progress → blocked_*`; merge watcher for `in_review → done`; PM's own `in_progress → done` via its initiative-closure flow, not this skill).

## Inherited contract — the three Discipline clauses

Restated verbatim from [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md) §Discipline as operative requirements. Each is a hard constraint on this skill; paraphrasing or weakening is forbidden.

### Per-claim verification

Every assertion in the issue body about target-repo state is paired with a verification action — a command, a file read, a grep — performed at drafting time. The action's result is captured. No claim reaches the body without a corresponding evidence item in the §Context block (see §"Evidence logging" below).

### No transitive trust

The skill does **not** infer "X is still true" from an earlier observation in the same session, even if the earlier observation is documented in the initiative registry, a sibling feature's brief, or the plan-review file. A read performed during decomposition (WU 2.2) has already gone stale for drafting purposes: other features may have merged in the interim, the initiative's own earlier features may have committed to the target repo, or an unrelated PR on the target repo may have landed. Every claim is re-verified at the drafting moment, not imported from earlier context. This clause is the direct response to the Task B session-caching failure mode.

### Reformulate-or-escalate

When a claim cannot be verified, the skill has exactly two legitimate outcomes:

1. **Reformulate** — if the claim is decorative or scope-informing and the verification is inconclusive or contradicted without being load-bearing, the skill rewrites the claim to what *is* verifiable. "The other widget endpoints also only have service-level tests" becomes "Controller-level tests exist for Widget endpoints; the new DELETE action's coverage will be asserted at controller level as well." Accuracy over elegance.
2. **Escalate `spec_level_blocker`** — if the claim is load-bearing (the feature's shape depends on it; removing it changes scope) and verification contradicts it, the skill stops drafting, writes an escalation file per [`/shared/rules/escalation-protocol.md`](../../../../shared/rules/escalation-protocol.md), appends a `human_escalation` event, and returns. The initiative returns to `plan_review` at the human's initiative; the feature is not shipped as a malformed issue.

The skill **never** papers over an unverifiable claim with a hedge. "Should be", "I think", "per convention", "typically" — none of these belong in a feature issue body. A claim that cannot be stated as a verified fact is removed, reformulated to what *is* fact, or escalated.

## What counts as "a claim about target-repo state"

The categories below enumerate the scope of claims the skill must verify. They are load-bearing but not exhaustive — if the body asserts something about the target repo that does not fit one of these categories, the skill still verifies it. A useful rule of thumb: any sentence whose truth value depends on the repo's current state is a claim.

| Category | Examples | Verification verb at draft time |
|---|---|---|
| **File existence / non-existence** | "`WidgetsControllerTests.cs` already exists." "There is no existing `Rate*` module." | `ls <path>` / `gh api repos/:owner/:repo/contents/<path>` |
| **Existing conventions** | "Tests live under `tests/<module>/`." "All controllers inherit from `BaseController`." | `ls` a representative sample (multiple files, not one outlier) + `grep` for the pattern |
| **File contents** | "`OrderRequestValidator` exposes a presence-check hook." "`appsettings.Production.json` does not carry credentials." | `cat <path>` or targeted `grep` on the named symbol |
| **Build / test / tooling commands** | "Coverage threshold is 0.90." "The suite runs via `pytest -x`." | `cat .specfuse/verification.yml` or the package manifest (`*.csproj`, `package.json`, `pyproject.toml`) or the CI workflow |
| **Dependency and call relationships** | "`WidgetsController` delegates to `WidgetService`." "`OrdersHandler` does not currently read from `UserRepository`." | `grep` for the symbol, scoped to the relevant directory |
| **Prior related work** | "F03 extracted the shared `OrderRequestValidator` this feature hooks into." "INIT-2026-0001/F02 landed the quantity ceiling this feature extends." | `git log` on the relevant path, `gh pr view <number>` on the named PR, or a direct read of the resulting files |

Out of scope for this skill's verification (per [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md) §"What must be verified"): claims about the specs repo, the generator, or orchestrator-internal state (event log, initiative registry, labels). Those are governed by their own disciplines and the issue-drafting skill does not re-validate them.

## The drafting procedure

Invoked per feature, after plan approval and the initiative's flip to `generating`. The procedure is a single pass through one feature — for an initiative with `N` features, the skill runs `N` times.

### Step 1 — State intent

Per [`/shared/rules/verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §1: "I will draft and open the feature issue for `<INIT>/<FNN>` on `<assigned_repo>`, labelled `<pick label>`."

If the feature's `depends_on` is empty, extend the intent: "…and flip the issue to `state:ready` on creation." Distinguishing the no-dep path from the dep-carrying path in the stated intent makes a later audit of the event log unambiguous about which skill owns which label transition.

### Step 2 — Read inputs

Read the initiative registry's frontmatter and the target feature's `feature_graph` entry. Read the plan-review file's `### Work unit prompt` section for the target feature. Re-read [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md) and this skill.

**Decisions that amend the brief (#208).** For every feature of an initiative (`INIT-YYYY-NNNN/FNN`), run `specfuse pm decisions amending --initiative <INIT> --feature <FNN>` and read its output as part of the brief: the plan's prose was written at decomposition, and a later decision may have changed its premise. Where the two disagree, the decision holds; shape the body from the decided premise, never the superseded one. Include the output **verbatim** in the issue's `## Context`, under a line "Decisions that amend this feature's brief:", so the agent that works the issue sees them too. Do the same in every other prompt that drafts or dispatches the feature (a feature-loop draft, a dispatch session): the `amending` output goes in as written. When it prints "No current decision amends …", nothing is added.

**Plan-file fallback (F3.29).** The normal path reads `/features/<INIT>-plan.md` and uses each feature's `### Work unit prompt` section as the prose source. If the plan file does not exist on the orchestration repo's current HEAD (unusual path — e.g., plan-review was handled inline without materializing the plan-review file, or the initiative is minimal and `plan_review → generating` was signaled directly), the skill falls back to deriving the briefs from the registry's per-acceptance-criteria prose in `## Acceptance criteria` plus the `## Description` and `## Scope` sections. The fallback is honest — log the deviation from the normal flow in the drafting transcript as `plan_file_fallback: true` so a reviewer reading the transcript later can see the brief was registry-derived, not plan-file-derived.

**In production, plan-file absence is a `spec_level_blocker` escalation condition when the feature graph is non-trivial** — specifically, when the initiative has more than one feature, or when any feature has a non-empty `depends_on`. Non-trivial feature graphs depend on the plan-review file as the mechanism by which the human validates the decomposition (the structural edits to `feature_graph` + the co-authored `### Work unit prompt` sections the human wrote in plan-review are both load-bearing); proceeding without that validation is a correctness risk. For a single-feature initiative with no dependencies, the registry-derived fallback is acceptable without escalation — the feature's shape is fully determined by its one acceptance criterion.

**Do not** read the target component repo yet. Read it in step 4, per-claim, after the draft has been written and the claims identified. Reading it at this step would tempt the skill into session-caching target-repo state across the whole drafting pass — the pattern no-transitive-trust forbids.

### Step 3 — Draft the body against the template

Shape the §Context, §Acceptance criteria, §Do not touch, §Verification, and §Escalation triggers sections of the body from the plan-review work unit prompt, using [`/shared/templates/work-unit-issue.md`](../../../../shared/templates/work-unit-issue.md) as the structural contract. Fill the YAML frontmatter block (`correlation_id`: `INIT-YYYY-NNNN/FNN`, `task_type`: the feature's type, `autonomy`, `component_repo`, `depends_on`: the feature's `FNN` dependencies, `generated_surfaces`) from the feature graph entry.

**The body is the feature's brief.** The loop that adopts an implementation feature copies this body under the loop feature's objective and plans the feature's gates and work units from it; the QA agent works a `qa_*` feature from it. Write it at the feature's level: the goal, the acceptance criteria the feature as a whole must meet, what it must not touch, how it is verified, when to escalate. Do not write a list of work units or gates: they are the loop's to plan, and a brief that prescribes them is a plan the loop did not make. For a regeneration entry (`regen`), the body names the groups, the specs commit, the generator version and the `pr` when there is one, has the entry's `acceptance` as its one criterion, and says that the entry is not adopted into a loop: the owner named in `regen.owner` carries it out.

**Upstream feature narration:** for any feature whose `depends_on` is non-empty, name the upstream features in prose in the `## Context` section — both the machine-readable YAML `depends_on` field and a human-readable prose mention are required. For example: "This feature depends on F01 (persistence port implementation) and F03 (authored test plan) — see `depends_on` in the frontmatter above."

**`deliverable_repo` and `## Deliverables`:** for features whose primary deliverable lives outside `component_repo` (typically `qa_authoring` and `qa_curation` features whose test plan or curation record is committed to the product specs repo), set `deliverable_repo` in the YAML frontmatter and populate an optional `## Deliverables` section (placed between `## Context` and `## Acceptance criteria`) naming each artifact by its relative path from `deliverable_repo`'s root. For implementation features, omit both — the defaults suffice (deliverable is the edited source in `component_repo`, already covered by `§Verification`'s build/test commands). When `deliverable_repo` is set and a `## Deliverables` section is present, `§Verification` commands that read or script-check the deliverable file run from `deliverable_repo`'s root; commands that build or test the component still run from `component_repo`'s root — annotate each command block with the repo it runs against.

**Close verification stamp (v1.5, #211):** for an implementation feature of an `INIT-` initiative, the body's `## Verification` section ends with the feature's close-verification line, copied verbatim from the `stamp` of its entry in `specfuse pm verification --initiative <INIT> --json`. It is one of two sentences:

- **"Close verification: run the full suite."** for the last close of the feature's repo in the initiative (every tied one, when parallel branches leave several), and for every close when the initiative's policy for that repo is `every-close` (the default). Under `last-close-per-component` the stamp adds that a re-close at unchanged code cites the earlier full-suite result instead of running it again (loop-side evidence reuse, specfuse/loop#3840).
- **"Close verification: run the gate's tests plus the nearby functional areas, not the full suite."** for every other close, naming the feature whose close runs the full suite and the nightly full run on main.

The loop drafts the feature's close unit from this line, so do not paraphrase it, and do not work out which feature is last by hand: only the helper sees the whole graph and which features are already done. The stamp is orchestrator-internal state, not a claim about the target repo, so it carries no §Context evidence item. When a later feature of the same repo is added to the graph (re-decomposition, a regression feature), re-run the helper: for every open feature whose `close` changed, edit its issue body's line with `gh issue edit` and, when the feature is already adopted, tell the human the loop feature's close unit needs the same change. QA features carry no stamp (`close: null`).

**Close judge (v1.6, #225):** when the feature's graph entry carries `close_judge`, the body's `## Verification` section says, after the close-verification stamp when there is one, how the feature's close is judged. The mode was proposed at decomposition and confirmed by the human at plan review ([`../plan-review/SKILL.md`](../plan-review/SKILL.md) §"Close judge"); this step copies it, it does not decide it. Write the block from the entry's fields, and the answer from `specfuse pm answer show --ref "<answer_ref>" --text-only`, byte for byte:

- **`mode: disabled`**:

  ```markdown
  **Close judge: disabled.** The loop's terminal judge is off for this feature.
  - Reason: <close_judge.reason>
  - The human's answer (`<INIT>#needs_human/<id>`): "<the recorded answer, verbatim>"
  - Arm the loop feature with `judge_disabled: true` and `judge_disabled_reason` set to the human's answer above, verbatim, with its reference.
  ```

  The loop fields involved are `judge_disabled` and `judge_disabled_reason` in the loop feature's plan frontmatter; `judge_disabled_reason` is in the human's own words and cites the reference (the loop-side lint for the field is specfuse/loop#3869). The brief carries both so whoever adopts the feature copies them and writes none of it from memory.
- **`mode: human-proof`**:

  ```markdown
  **Close judge: human-proof.** The terminal judge stays on. The live proof is a human step.
  - Reason: <close_judge.reason>
  - The human's answer (`<INIT>#needs_human/<id>`): "<the recorded answer, verbatim>"
  - Plan the acceptance criteria that need the live host as a human step: the human runs them and gives the evidence. The other criteria are judged as usual.
  ```

  Name, in `## Acceptance criteria`, which criteria are the live proof, so the human step has a definite content.
- **`mode: default`** (recorded on an entry that needs a live host): one line, `**Close judge: default.** <close_judge.reason, when there is one>`. No loop field is involved.

A feature without `close_judge` gets no block. The block states orchestrator-internal state and the human's recorded words, not a claim about the target repo, so it carries no §Context evidence item. **Never draft a body for a mode other than `default` that has no `answer_ref`, or whose reference does not resolve** (`specfuse pm answer show --ref` exits non-zero): stop, ask the human through a `needs_human` item as plan-review does, and draft once the reply is recorded and the entry cites it. A reference of the form `<INIT>#standing/<id>` is not an answer for this: a standing authorization never covers the judge (#212). Do not describe in the body how the loop will behave beyond the lines above; the loop's own documentation is the authority for that.

As each sentence or bullet is written, **identify and enumerate** every factual claim about target-repo state it contains, per the category table above. Hold this list in working memory; it drives step 4.

### Step 4 — Per-claim verification (no transitive trust)

For every claim identified in step 3, perform its verification action against the target component repo **at this moment**. Fresh reads only — ignore observations made during decomposition, plan review, or a sibling feature's drafting pass, even if they are documented in the initiative registry. Capture the action (command or tool call) and the result (command output or read content) as a pair.

Concrete sequence per claim:

- Ensure the local checkout of `<assigned_repo>` is at a current `main` (or fetch fresh via `gh api` if the skill reads via API rather than a local clone).
- Issue the verification verb per category (see the table above).
- Capture the verification's `(action, result)` pair alongside the claim.

A claim whose verification fails to complete (the path is inaccessible, the command errors, the tool call times out) is not verified. Treat it as contradicted in step 5 — do not retry endlessly; three failed attempts against the same claim triggers `spinning_detected` per [`/shared/rules/escalation-protocol.md`](../../../../shared/rules/escalation-protocol.md).

### Step 5 — Reconcile every claim

For each `(claim, action, result)` triple:

- **Verified and matches the draft**: keep the claim as drafted. Record the `(action, result)` pair in the evidence list (step 6).
- **Verified and contradicts the draft, claim is decorative or scope-informing**: reformulate the claim in the draft to what the verification *does* support. Re-read the reformulated sentence to confirm it no longer asserts the contradicted content. Record the `(action, result)` pair with a `**Reformulated:**` note in the evidence list.
- **Verified and contradicts the draft, claim is load-bearing**: stop. The feature's shape rests on a fact that is not true. Do not attempt to reshape the feature inside the skill — escalate per [`/shared/rules/escalation-protocol.md`](../../../../shared/rules/escalation-protocol.md) with reason `spec_level_blocker`, file `/inbox/human-escalation/<INIT>-<FNN>-draft-claim.md`, append a `human_escalation` event, and return. The feature goes into `blocked_spec`; the initiative returns to `plan_review` at the human's initiative.

A claim is **load-bearing** when removing or inverting it changes the feature's acceptance criteria or scope boundary. A claim is **decorative or scope-informing** when removing or inverting it only changes the body's framing or a non-load-bearing "Out of scope" hint. If the distinction is genuinely unclear, treat as load-bearing and escalate — the cost of an over-cautious escalation is small; the cost of shipping a malformed body is the Task B incident.

### Step 6 — Append the evidence block to §Context

Append the verification log to the end of the `## Context` section, using the exact format declared in §"Evidence logging" below. This is the skill's designated durable surface per [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md) §"Evidence logging" — a reviewer reading the issue later reconstructs what was verified from this block alone, without access to the drafting transcript.

### Step 7 — Idempotency check

Before opening an issue, confirm no issue already exists for this feature-level correlation ID on the target repo:

```sh
gh issue list --repo <owner>/<repo> --state all \
  --search "[INIT-YYYY-NNNN/FNN] in:title" \
  --json number,title,state
```

- **Empty result** → proceed to step 8.
- **One or more matches** → an issue already exists. Skip creation. Log the matching issue number(s) and state(s) in the drafting transcript. Do **not** emit `task_created`; do **not** emit `task_ready`. This is the normal re-run case and is not an error. Return without error.

Title-prefix uniqueness is a consequence of [`/shared/rules/correlation-ids.md`](../../../../shared/rules/correlation-ids.md) — `[INIT-YYYY-NNNN/FNN]` is a deterministic per-feature identifier, so a title-based search is sufficient. The search does not filter on the pick label: an issue that has the prefix but lost or never had its label is still the feature's issue (fix its labels; never open a second one). `--state all` catches issues that were opened and then closed (abandoned, duplicate) — re-opening over a closed issue is worse than a no-op skip.

### Step 8 — Open the issue

Create the issue via `gh issue create`:

```sh
gh issue create \
  --repo <owner>/<repo> \
  --title "[INIT-YYYY-NNNN/FNN] <summary>" \
  --body-file <path-to-drafted-body.md> \
  --label <specfuse:feature|specfuse:qa-feature> \
  --label initiative:INIT-YYYY-NNNN \
  --label type:<implementation|qa-authoring|qa-execution|qa-curation> \
  --label autonomy:<auto|review|supervised> \
  --label state:pending
```

**The pick label follows the feature type:** `specfuse:feature` for `type: implementation` (a regeneration entry included), `specfuse:qa-feature` for `qa_authoring`, `qa_execution` and `qa_curation`. It is what dispatches the feature: the component loop lists `specfuse:feature` issues, the QA dispatcher `specfuse:qa-feature` issues, and the poller reads the state of both. An issue opened without it is never picked up and its state is never read. Ensure each label exists on the repo first (`gh label create <name> --repo <owner>/<repo> --force`).

For no-dep features (`depends_on: []`), pass `--label state:ready` instead of `state:pending`. The simultaneous creation with `state:ready` is the single case where the issue-drafting skill owns the flip — all other `pending → ready` transitions belong to [`../dependency-recomputation/SKILL.md`](../dependency-recomputation/SKILL.md) (WU 2.5).

Label slug mapping is fixed by [`/shared/schemas/labels.md`](../../../../shared/schemas/labels.md): `qa_authoring` → `qa-authoring`, `qa_execution` → `qa-execution`, `qa_curation` → `qa-curation`, `blocked_spec` → `blocked-spec`, etc.

### Step 9 — Re-read the issue

Immediately after creation, fetch the issue back and confirm the round-trip:

```sh
gh issue view <number> --repo <owner>/<repo> --json number,title,body,labels,state
```

Verify:

- Title matches the constructed string exactly.
- Body matches the drafted file byte-for-byte (no tool-side truncation, no encoding surprises).
- Labels include exactly one `state:*` (the intended one), exactly one `type:*`, and exactly one `autonomy:*` per [`/shared/schemas/labels.md`](../../../../shared/schemas/labels.md), the pick label for the feature's type (`specfuse:feature` or `specfuse:qa-feature`, not both), and `initiative:<INIT>`.
- State is `open`.

If any mismatch: do **not** emit `task_created`. Fix the mismatch (close and re-open with corrected content, or edit via `gh issue edit`) and retry the re-read. Three failed re-read cycles triggers `spinning_detected`.

### Step 10 — Emit `task_created`

Construct the event per §"Event payloads" below. Pipe through `specfuse validate-event`; require exit `0`. Append to `/events/<root_correlation_id>.jsonl`. Re-read the appended line to confirm JSON integrity.

`source_version` is produced by `python3 -m specfuse.orchestrator._version` at emission time per [`/shared/rules/verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §3. Never eye-cache from [`../../version.md`](../../version.md).

### Step 11 — For no-dep features only: `task_ready`

If `depends_on: []`:

1. Confirm the label on the just-created issue is already `state:ready` (it was set at step 8). Re-read via `gh issue view` if not already confirmed in step 9.
2. Construct the `task_ready` event per §"Event payloads" below, with `trigger: "no_dep_creation"` to distinguish this flip's provenance from the flips WU 2.5 will emit (which use a different trigger tag).
3. Pipe through `specfuse validate-event`; require exit `0`. Append to the event log. Re-read.

`task_created` and `task_ready` are emitted in that order; the dependency-recomputation skill's consumers rely on `task_created` as the issue-exists signal and `task_ready` as the agent-may-pick-up signal. Emitting them out of order, or emitting `task_ready` without a preceding `task_created` on the same feature, is a correctness bug.

### Step 12 — Feature-state transition check (`generating → in_progress`)

After §Step 10 (and §Step 11 for no-dep features), re-read the initiative's event log end-to-end fresh — no caching across steps — and evaluate the transition guard:

1. **Read `/events/<root_correlation_id>.jsonl` fully.** No tail-slice. A prior transition may have been emitted by an earlier invocation and could appear anywhere in the log.
2. **Guard A — progress signal.** At least one `task_created` event for a feature of this initiative exists (the `task_created` this invocation just appended counts).
3. **Guard B — idempotence.** No prior `feature_state_changed` event on the log with `payload.from_state == "generating"` and `payload.to_state == "in_progress"`. If one exists, the transition has already been emitted by an earlier invocation; §Step 12 is a no-op on this pass.

**If both guards pass**, construct and emit the transition event:

- `timestamp`: ISO-8601 at emission time via `date -u +%Y-%m-%dT%H:%M:%SZ`.
- `correlation_id`: the initiative ID (`INIT-YYYY-NNNN`, no `/FNN` suffix).
- `event_type`: `feature_state_changed`.
- `source`: `pm`.
- `source_version`: produced by `python3 -m specfuse.orchestrator._version` at emission time.
- `payload`: `{"from_state": "generating", "to_state": "in_progress", "trigger": "first_round_issues_opened"}` per [`/shared/schemas/events/feature_state_changed.schema.json`](../../../../shared/schemas/events/feature_state_changed.schema.json).

Pipe through `specfuse validate-event` (require exit `0`); append to the initiative's event log; re-read the appended line and confirm it matches what was constructed. The transition is additive to the event log — no other artifact (registry frontmatter `state` field included) is modified by this step; per `agents/pm/CLAUDE.md` §"Output artifacts" and the F2.9 resolution, the event log is the single authoritative carrier of progress signals, not the frontmatter `state` field.

**Operational semantics at v1.** "First round of feature issues opened" is operationalized as "first invocation to successfully append a `task_created` event for the initiative, conditional on no prior `generating → in_progress` transition on the log." In per-feature invocation, only the first invocation passes Guard B; subsequent invocations append their own `task_created` but skip §Step 12 because the prior transition is already on the log. In a batched invocation pattern (one session opening N features), the transition is emitted after the first feature's §Step 10; the remaining N-1 features' §Step 12 invocations all no-op. Either way, at most one `feature_state_changed(generating → in_progress)` per initiative.

**Phase 4+ note.** If walkthrough experience reveals cases where the transition should wait for all features in the first round (e.g., an initiative with a feature that escalates `spec_level_blocker` during drafting and therefore never gets a `task_created`), the semantics may tighten to "all features in `feature_graph` have a `task_created` event AND no prior transition." Until then, the v1 "first feature opened" semantics is documented as the operative rule. The retro's F3.4 disposition explicitly authorizes the v1 simplification; stricter semantics is a Phase 4+ refinement only if needed.

## Evidence logging — the §Context inline block

The skill's durable evidence surface is an inline prose block appended to the end of the `## Context` section of every issue body. Per [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md) §"Evidence logging", the skill picks one surface and uses it consistently; silent drafting is forbidden. The choice of Context inline was made for this skill because it makes the verification visible to a reviewer reading the issue cold, without access to the drafting transcript or a separate event payload.

### Format

```
**Drafted <ISO-8601 timestamp>; verified at draft time:**

1. <claim paraphrase>: `<command or action>` → <result summary>.
2. <claim paraphrase>: `<command>` → <result summary>.
3. <claim paraphrase>: `<command>` → <result summary>. **Reformulated:** <what changed in body>.
```

### Why this surface

- **Visible at review time.** A reviewer opens the issue on GitHub, reads the §Context, sees exactly what was verified and how. No separate artifact to fetch.
- **Compatible with the template contract.** The evidence block lives inside the existing `§Context` section; it does not require a new top-level `##` section. The v1.1 template adds an optional `## Deliverables` section (WU 2.13) as the only authorized top-level extension; the evidence block predates that and is unaffected by it.
- **Single surface, not mixed.** The spec requires a single designated surface. The event `task_created.payload` carries only `verification_count` (an integer metadata pointer), not the claims themselves — duplicating evidence across §Context prose and event payload would be mixed surfaces, and the spec forbids silent diffs between them.

### What does NOT belong in this block

- Claims about orchestrator-internal state. Scoped out of the spec.
- Claims the skill chose to remove entirely rather than reformulate. If a claim was cut from the body, no evidence item is needed (there is no longer a claim to evidence).
- Generic checks (schema round-trip, correlation-ID pattern). Those are universal `verify-before-report.md` checks performed by the skill and logged through the normal event emission path, not in the issue body.
- Verifications that succeeded but whose claim never made it into the body. Only claims *in the posted body* carry evidence items.

## Reformulate-or-escalate — decision tree

```
A claim about target-repo state did not verify cleanly.
│
├─ Verification contradicted the claim.
│   │
│   ├─ The claim is decorative (framing) or scope-informing
│   │   (non-load-bearing "Out of scope" hint, mention of a
│   │   related file, etc.).
│   │   → REFORMULATE. Rewrite to what the verification
│   │     supports. Record **Reformulated:** in the evidence
│   │     list. Continue.
│   │
│   └─ The claim is load-bearing. Removing or inverting it
│       changes an Acceptance criterion or a Verification command
│       or the feature's scope boundary.
│       → ESCALATE `spec_level_blocker`. Stop drafting.
│         Write inbox file. Emit `human_escalation`. Return.
│
└─ Verification was inconclusive (command errored, path
    inaccessible, ambiguous output).
    │
    ├─ Three attempts already made.
    │   → ESCALATE `spinning_detected`. Stop drafting.
    │     Write inbox file. Emit `human_escalation`. Return.
    │
    └─ Fewer than three attempts.
        → Retry the verification once with a tightened
          invocation (more specific path, narrower grep).
          Count the attempt. If still inconclusive, treat as
          contradicted and apply the upper branch of this tree.
```

### Hedging is forbidden

A claim stated with "should be", "I think", "probably", "per convention", "typically", or any semantic equivalent is a hedge. Hedges mark the skill's uncertainty about a claim; the uncertainty is the signal that the claim is either unverifiable or load-bearingly contradicted. Resolving the uncertainty is the skill's job — pass through the decision tree until the claim is either verified (plain statement, no hedge) or reformulated (different plain statement) or escalated.

Task B shipped its false claim as a plain statement, not a hedge — the hedge is not the bug it primarily prevents. The hedge rule is the secondary safeguard against the same failure mode reappearing in a softer form (a pattern where the skill correctly senses the claim's fragility but ships it anyway with "should" in front).

## Idempotency check

The check runs before issue creation, once per drafting pass. It is a title-prefix search against the target repo, covering all issue states:

```sh
gh issue list \
  --repo <owner>/<repo> \
  --state all \
  --search "[INIT-YYYY-NNNN/FNN] in:title" \
  --json number,title,state
```

### Behavior on a non-empty result

- Log the matching issue number(s) and state(s) in the drafting transcript.
- Do **not** open a new issue. Do **not** emit `task_created`. Do **not** emit `task_ready`. Do **not** touch labels on the existing issue.
- Return. This is the normal re-run outcome; the dependency-recomputation skill (WU 2.5) or a future re-planning pass will handle label drift on existing issues through its own channels.

### Behavior on an empty result

- Proceed to step 8 (open the issue).

### Why a title-based search is sufficient

Per [`/shared/rules/correlation-ids.md`](../../../../shared/rules/correlation-ids.md), `INIT-YYYY-NNNN/FNN` is a globally unique feature identifier, and the issue title carries it as its prefix (`[INIT-YYYY-NNNN/FNN]`; [`orchestrator-architecture.md`](../../../../docs/orchestrator-architecture.md) §8 fixes the bracketed-ID prefix), which is also how the loop, the poller and the QA dispatcher match an issue to its feature. Two distinct features cannot share the prefix, and one feature cannot have two compliant issues without at least one violating the uniqueness invariant. The title search relies on those invariants rather than reimplementing a separate registry.

### Why `--state all`

An issue closed as "abandoned" or "duplicate" is still an existing issue for the correlation ID. Re-opening a second issue over a closed one produces a confusing history on the repo and desynchronizes the initiative's event log. The skill treats a closed match the same as an open match — skip creation — and surfaces the closed state in the transcript so the human can decide whether to re-open or abandon.

## Event payloads

Both event types are already in the `event_type` enum of [`/shared/schemas/event.schema.json`](../../../../shared/schemas/event.schema.json). The schema itself needs no extension; only the payload shapes below are declared here.

Per-type payload schemas under `/shared/schemas/events/` are explicit Phase 2+ territory (Finding 5, scheduled for WU 2.5). Until those land, the payload shapes below are documented here and must remain stable. A future per-type schema for `task_created` or `task_ready` will retro-validate against these shapes.

### `task_created`

```json
{
  "issue_url": "https://github.com/<owner>/<repo>/issues/<number>",
  "issue": "<owner>/<repo>#<number>",
  "title": "[INIT-YYYY-NNNN/FNN] <summary>",
  "task_type": "implementation",
  "autonomy": "review",
  "component_repo": "<owner>/<repo>",
  "depends_on": [],
  "verification_count": 3
}
```

- `issue_url` — **(canonical, WU 3.11 standardization, F3.14)** full URL, `https://github.com/<owner>/<repo>/issues/<number>`. This is the primary identifier and matches the convention used by `task_started` (per its per-type schema). Consumers should key off `issue_url` when cross-referencing task lifecycle events.
- `issue` — short form `<owner>/<repo>#<number>`, retained for human scanning and for backward compatibility with pre-WU-3.11 consumers. Phase 4+ deprecation candidate once all consumers migrate to `issue_url`; for now, both fields are populated on `task_created` to avoid breaking existing consumers that key off `issue`.
- `title` — the full issue title, including the `[INIT-YYYY-NNNN/FNN]` prefix.
- `task_type` — one of `implementation`, `qa_authoring`, `qa_execution`, `qa_curation` (the feature's `type`: the canonical underscore forms from the graph schema, not the label slug forms). The field keeps its name.
- `autonomy` — one of `auto`, `review`, `supervised`.
- `component_repo` — `<owner>/<repo>`, matching the feature's `assigned_repo`.
- `depends_on` — the `depends_on` array verbatim from the feature graph (possibly empty).
- `verification_count` — integer, the number of claim-verifications performed and recorded in the §Context evidence block. **Not** the list of claims itself (that lives in the §Context block, the designated single surface).

The top-level `correlation_id` field on the event is the feature-level `INIT-YYYY-NNNN/FNN`; the schema regex admits it. The payload does not duplicate the correlation ID.

**WU 3.11 / F3.14 standardization note.** Task lifecycle events (`task_started`, `task_created`, `task_ready`) standardize on `issue_url` (full URL) as the canonical identifier. Prior to WU 3.11, `task_created` and `task_ready` used `issue` (bare `<owner>/<repo>#<N>` form) while `task_started` used `issue_url` (full URL — enforced by its per-type schema). F1 Session 13 burned one verification cycle on this asymmetry; the standardization eliminates it. `task_ready` is updated below accordingly. See [`/shared/rules/verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §3 for the construction discipline this skill implements.

### `task_ready` (no-dep case only)

```json
{
  "issue_url": "https://github.com/<owner>/<repo>/issues/<number>",
  "trigger": "no_dep_creation"
}
```

- `issue_url` — **(canonical, WU 3.11 standardization, F3.14)** full URL, same shape as on the paired `task_created` event. Consumers cross-reference events by the shared `correlation_id` + `issue_url` pair.
- `trigger` — `"no_dep_creation"` for this skill's emissions. The dependency-recomputation skill (WU 2.5, F3.14-standardized in WU 3.11) emits `task_ready` with a different `trigger` value (e.g. `"task_completed:<FNN>"`) so the provenance of every flip is unambiguous.

`task_ready` is emitted **after** `task_created` on the same feature, never before and never without. Consumers parsing the event log chronologically rely on that order.

## Verification

The skill performs the universal checks from [`/shared/rules/verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §3 on every emission, plus the skill-local checks below.

### Before returning from a drafting pass (issue creation path)

- Every claim in the posted body has a matching evidence item in the §Context inline block.
- The §Context evidence block is present, non-empty, and uses the format declared in §"Evidence logging".
- No hedge (`should be`, `I think`, `per convention`, `typically`, or semantic equivalent) appears in any claim in the body.
- The issue's title exactly matches `[INIT-YYYY-NNNN/FNN] <summary>`.
- The issue's body round-trips against [`/shared/templates/work-unit-issue.md`](../../../../shared/templates/work-unit-issue.md) v1.1 — all five mandatory `##` sections present, optional `## Deliverables` section present only when `deliverable_repo` is set, YAML frontmatter complete (`deliverable_repo` included when applicable, omitted otherwise).
- The issue carries exactly one `state:*`, one `type:*`, and one `autonomy:*` label, the pick label for its type (`specfuse:feature` for `implementation`, `specfuse:qa-feature` for `qa_*`), and `initiative:<INIT>`.
- The body is written at the feature's level: no list of work units or gates (the loop plans them).
- `task_created` passed `specfuse validate-event` (exit 0) and is the last — or second-to-last, if `task_ready` follows — line of the initiative's event log.
- `source_version` on every emitted event was produced by `python3 -m specfuse.orchestrator._version pm` at emission time.
- When the feature's graph entry carries `close_judge` (v1.6, #225): the body's `## Verification` section carries the "Close judge" block with the entry's mode and reason, and, for a mode other than `default`, the `answer_ref` and the answer text exactly as `specfuse pm answer show --ref "<answer_ref>" --text-only` prints it; for `disabled`, the block names `judge_disabled` and `judge_disabled_reason`. No body was drafted for a changed mode without a resolving `answer_ref`.
- For no-dep features: the issue's `state:*` label is `state:ready`; `task_ready` passed validation and is the last line of the event log; `trigger` in its payload is `"no_dep_creation"`.
- No path written is in [`/shared/rules/never-touch.md`](../../../../shared/rules/never-touch.md). The skill writes only to `/events/` (event log append) and indirectly to GitHub (issue creation) — neither is never-touched — but the check runs anyway per the universal discipline.
- §Step 12 ran to completion: either (a) both guards passed and a `feature_state_changed(generating → in_progress, trigger: "first_round_issues_opened")` event was validated, appended, and re-read on this invocation; or (b) one or both guards failed and the step was a deterministic no-op (idempotence guard saw a prior transition, or the task_created append failed for some reason handled at earlier steps). The registry frontmatter `state` field is never modified by this skill regardless of which branch §Step 12 took — per `agents/pm/CLAUDE.md` §"Output artifacts" and the F2.9 resolution, the event log is the authoritative carrier of progress signals.

### Before returning from a drafting pass (idempotency skip path)

- The `gh issue list` search was performed and returned a non-empty result.
- Matching issue number(s) and state(s) logged in the transcript.
- No `task_created` and no `task_ready` emitted on this pass.
- No label changes on the matching issue.

### Before returning from a drafting pass (escalation path)

- The escalation file at `/inbox/human-escalation/<INIT>-<FNN>-draft-claim.md` (or `-spinning.md` for the spinning case) was written per [`/shared/templates/human-escalation.md`](../../../../shared/templates/human-escalation.md).
- The feature's GitHub issue — if one was ever created — is labeled `state:blocked-spec` (for `spec_level_blocker`) or `state:blocked-human` (for `spinning_detected`). If no issue was ever created, the feature's `blocked_*` state lives only in the escalation file until the human creates it.
- A `human_escalation` event was appended to the initiative's event log, payload carrying the `reason`, the inbox filename, and a one-sentence summary.
- No `task_created` or `task_ready` was emitted on this pass.

Failure handling per [`/shared/rules/verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §3: locally correctable failures retry; three consecutive verification failures on the same claim → `spinning_detected`; fundamentally blocked → `spec_level_blocker`.

## Worked example — INIT-2026-0002/F01 reconstructed

This example reconstructs how the issue-drafting skill would have drafted the real Phase 1 walkthrough Task B (`INIT-2026-0002/F01 — Add DELETE /widgets/{id} endpoint` on `acme/api-sample`) with the discipline correctly applied. The original run, documented in [`/docs/walkthroughs/phase-1/task-B-log.md`](../../../../docs/walkthroughs/phase-1/task-B-log.md), shipped an "Out of scope" bullet claiming controller-level tests were excluded "by symmetry" — a claim that was false, as `WidgetsControllerTests.cs` already existed on `main`. The reconstruction below shows the skill catching that claim at step 4 (per-claim verification) and reformulating it at step 5 before posting, so the coverage-gate failure that forced the mid-task amendment never occurs. The walkthrough ran under the legacy id `FEAT-2026-0002/T01` (see "Legacy feature registries"); the reconstruction uses the initiative form, so the title, labels and events are the ones this skill produces today.

### Input state

Frontmatter entry from `/features/INIT-2026-0002.md`:

```yaml
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api-sample
```

(Single-repo initiative with one feature. `autonomy_default: review`. `depends_on: []` → the skill owns the `pending → ready` flip in the same pass and will emit `task_ready` with trigger `no_dep_creation`.)

Work unit prompt from `/features/INIT-2026-0002-plan.md` (approved and unchanged):

> Add a DELETE endpoint for widgets at `DELETE /widgets/{id}`. Policy A: idempotent, return `204 NoContent` on both existing-id and unknown-id; return `400 BadRequest` on blank id via the existing `ValidationException` pattern. The repository, service, and controller all get a new `DeleteAsync` method; service-level tests must cover the three cases and controller-level tests must cover the HTTP status mapping. Document policy A vs. B tradeoff in the PR.

### Step 1 — Intent

"I will draft and open the feature issue for INIT-2026-0002/F01 on acme/api-sample, labelled `specfuse:feature`, and flip it to `state:ready` on creation (`depends_on: []`)."

### Step 2 — Inputs read

Feature graph entry, plan-review prompt (above), this skill, `issue-drafting-spec.md`. **Target repo not yet read.**

### Step 3 — Draft with claim enumeration

The skill shapes the body against `work-unit-issue.md`. As it drafts, it enumerates the claims about target-repo state it is about to make:

1. **Convention claim** (§Context) — the repo follows a port/adapter split: repository interfaces live in `src/OrchestratorApiSample.Application/Interfaces/`, in-memory adapters in `src/OrchestratorApiSample.Api/Persistence/`. The new `DeleteAsync` goes into both.
2. **File-existence claim** (§Acceptance criteria and §Verification) — controller-level tests already exist for Widget endpoints in `tests/OrchestratorApiSample.Tests/WidgetsControllerTests.cs`, so the new DELETE action's controller tests are added there rather than creating a new test file.
3. **Tooling-command claim** (§Verification) — the repo's verification contract declares `dotnet test` as the test-gate command and `minimum_line_coverage: 0.90` as the coverage threshold in `.specfuse/verification.yml`.

### Step 4 — Per-claim verification (fresh reads against target repo)

Three actions, each against a freshly-fetched `main` on `acme/api-sample`:

```sh
# Claim 1
ls src/OrchestratorApiSample.Application/Interfaces/IWidgetRepository.cs \
   src/OrchestratorApiSample.Api/Persistence/InMemoryWidgetRepository.cs
# → both paths present

# Claim 2
ls tests/OrchestratorApiSample.Tests/WidgetsControllerTests.cs
# → present; contains WidgetsControllerTests class with Create_* and GetById_* tests

# Claim 3
cat .specfuse/verification.yml
# → emits (among other gates):
#     tests:
#       command: "dotnet test --no-build --nologo --verbosity normal"
#     coverage:
#       command: "dotnet test --no-build --nologo --collect:'XPlat Code Coverage' ..."
#       minimum_line_coverage: 0.90
```

### Step 5 — Reconcile

- **Claim 1 — verified.** Both files present. Keep as drafted.
- **Claim 2 — verified with a twist.** The file exists (verification succeeded). But the original Phase 1 Task B operator's intent had been to *exclude* controller tests "by symmetry"; the verification here supports the claim "controller tests exist" but would contradict "symmetry excludes controller tests" if the latter had been in the draft. Since the correctly-applied discipline included "controller-level tests exist" rather than the symmetry exclusion, no reformulation is required at step 5 — the draft is already aligned with the verification. For the reconstruction, this claim's evidence item nevertheless carries a `**Reformulated:**` note, because the *contrast* with the original walkthrough's malformed body is the teaching moment: the skill is explicit about having chosen controller-test-inclusion over symmetry-based exclusion.
- **Claim 3 — verified.** Exact command and threshold match. Keep as drafted.

None of the three claims is contradicted by its verification. No escalation. No load-bearing failure. Proceed.

### Step 6 — Append evidence to §Context

```
**Drafted 2026-04-21T20:29:14Z; verified at draft time:**

1. Port/adapter split (interfaces in `Application/Interfaces/`, adapters in `Api/Persistence/`): `ls src/OrchestratorApiSample.Application/Interfaces/IWidgetRepository.cs && ls src/OrchestratorApiSample.Api/Persistence/InMemoryWidgetRepository.cs` → both present.
2. Controller-level tests for Widget endpoints: `ls tests/OrchestratorApiSample.Tests/WidgetsControllerTests.cs` → present, covers `Create_*` and `GetById_*`. **Reformulated:** new DELETE action adds its controller tests into the existing file rather than being excluded by symmetry; controller-level tests are in scope for this feature.
3. Verification tooling: `cat .specfuse/verification.yml` → `tests.command: "dotnet test --no-build --nologo --verbosity normal"`; `coverage.minimum_line_coverage: 0.90`.
```

### Full drafted body

```markdown
---
correlation_id: INIT-2026-0002/F01
task_type: implementation
autonomy: review
component_repo: acme/api-sample
depends_on: []
generated_surfaces: []
---

## Context

This feature adds the `DELETE /widgets/{id}` HTTP endpoint to the sample Widget API. It is the sole feature of **INIT-2026-0002 — Widget deletion**, a single-capability initiative layered on top of the existing Widget resource. Initiative registry: `features/INIT-2026-0002.md`. The repository follows a port/adapter split: `IWidgetRepository` lives in `src/OrchestratorApiSample.Application/Interfaces/`, and `InMemoryWidgetRepository` lives in `src/OrchestratorApiSample.Api/Persistence/`. `DeleteAsync` is a new method on both, plus a new action in `WidgetsController` and a new method on `WidgetService`.

Policy A (idempotent, return `204 NoContent` on both existing-id and unknown-id) is the spec'd behavior. Policy B (strict `404` on unknown-id) is the reversible alternative; the PR description documents the tradeoff per §Escalation triggers below.

**Drafted 2026-04-21T20:29:14Z; verified at draft time:**

1. Port/adapter split (interfaces in `Application/Interfaces/`, adapters in `Api/Persistence/`): `ls src/OrchestratorApiSample.Application/Interfaces/IWidgetRepository.cs && ls src/OrchestratorApiSample.Api/Persistence/InMemoryWidgetRepository.cs` → both present.
2. Controller-level tests for Widget endpoints: `ls tests/OrchestratorApiSample.Tests/WidgetsControllerTests.cs` → present, covers `Create_*` and `GetById_*`. **Reformulated:** new DELETE action adds its controller tests into the existing file rather than being excluded by symmetry; controller-level tests are in scope for this feature.
3. Verification tooling: `cat .specfuse/verification.yml` → `tests.command: "dotnet test --no-build --nologo --verbosity normal"`; `coverage.minimum_line_coverage: 0.90`.

## Acceptance criteria

1. `DELETE /widgets/{id}` with an existing `id` returns `204 NoContent` and the widget is subsequently absent from `GET /widgets/{id}` (which returns the repository's existing missing-id response shape).
2. `DELETE /widgets/{id}` with an unknown `id` returns `204 NoContent` (policy A: idempotent). Repeated calls on the same unknown `id` return `204` indefinitely.
3. `DELETE /widgets/{id}` with a blank or whitespace `id` returns `400 BadRequest` via the existing `ValidationException` pattern, matching `GetByIdAsync`'s validation shape.
4. `IWidgetRepository` exposes a new `DeleteAsync(string id, CancellationToken ct)` method; `InMemoryWidgetRepository` implements it using `ConcurrentDictionary.TryRemove`. Both signatures match the existing port's async style.
5. `WidgetService.DeleteAsync(string id, CancellationToken ct)` mirrors `WidgetService.GetByIdAsync`'s input-validation shape and delegates to the repository.
6. `WidgetServiceTests.cs` covers the three cases (known-id delegation, unknown-id idempotence, blank-id validation) in three distinct test methods.
7. `WidgetsControllerTests.cs` covers the three HTTP status mappings (existing-id returns `NoContent`, unknown-id returns `NoContent`, blank-id returns `BadRequest`) in three distinct test methods.

## Do not touch

- Files owned by any other feature in the feature graph. INIT-2026-0002 has only F01, so this bullet is formally vacuous for this feature; kept for contract symmetry with multi-feature initiatives.
- `.specfuse/verification.yml` — the verification gates are the inherited contract. A feature that needs to change them is misscoped and requires `spec_level_blocker`.
- `.github/settings.yml` and any workflow declared as a required check — branch protection configuration is never touched.
- Secrets (`.env`, `*.pem`, `*.key`, `appsettings.Production.json` if it carries credentials). The sample repo does not currently carry credentials in `appsettings.Production.json`; leave the file's contents unchanged regardless.
- `.git/` internals.
- `/business/` in any product specs repo (not reachable from this repo, bullet retained for contract symmetry).

## Verification

Per-feature commands, run from `acme/api-sample` root. These sit on top of the six mandatory gates declared in `.specfuse/verification.yml`.

```sh
dotnet test tests/OrchestratorApiSample.Tests --filter "FullyQualifiedName~WidgetServiceTests" --no-build --verbosity normal
dotnet test tests/OrchestratorApiSample.Tests --filter "FullyQualifiedName~WidgetsControllerTests" --no-build --verbosity normal
grep -F "HttpDelete" src/OrchestratorApiSample.Api/Controllers/WidgetsController.cs
grep -F "DeleteAsync" src/OrchestratorApiSample.Application/Interfaces/IWidgetRepository.cs
grep -F "TryRemove" src/OrchestratorApiSample.Api/Persistence/InMemoryWidgetRepository.cs
```

## Escalation triggers

- If, at pickup time, `IWidgetRepository` already exposes a `DeleteAsync` method, escalate `spec_level_blocker` — the feature's shape assumes a fresh addition and its acceptance criteria are incoherent over an existing implementation.
- If the PR reviewer prefers policy B (strict `404` on unknown-id), implement B as a mechanical change: surface `TryRemove`'s bool return through the service, controller maps `false → NotFound()`. Document the decision in the PR description regardless of which policy lands.
- None beyond the four universal triggers in `shared/rules/escalation-protocol.md` apply otherwise.
```

### Step 7 — Idempotency check

```sh
gh issue list --repo acme/api-sample --state all \
  --search "[INIT-2026-0002/F01] in:title" --json number,title,state
# → [] (empty)
```

Empty — no existing issue for this feature. Proceed.

### Step 8 — Create the issue

```sh
gh issue create \
  --repo acme/api-sample \
  --title "[INIT-2026-0002/F01] Add DELETE /widgets/{id} endpoint" \
  --body-file /tmp/INIT-2026-0002-F01.md \
  --label specfuse:feature \
  --label initiative:INIT-2026-0002 \
  --label type:implementation \
  --label autonomy:review \
  --label state:ready
# → https://github.com/acme/api-sample/issues/5
```

Note: `specfuse:feature` because F01 is an implementation feature: the loop of `acme/api-sample` lists it from that label, and the poller reads its state through it. `state:ready` (not `state:pending`) because `depends_on: []`.

### Step 9 — Re-read

```sh
gh issue view 5 --repo acme/api-sample --json number,title,body,labels,state
# → title, body, labels match. State `open`. Round-trip ✓.
```

### Step 10 — Emit `task_created`

```json
{
  "timestamp": "2026-04-21T20:30:01Z",
  "correlation_id": "INIT-2026-0002/F01",
  "event_type": "task_created",
  "source": "pm",
  "source_version": "1.0.0",
  "payload": {
    "issue": "acme/api-sample#5",
    "issue_url": "https://github.com/acme/api-sample/issues/5",
    "title": "[INIT-2026-0002/F01] Add DELETE /widgets/{id} endpoint",
    "task_type": "implementation",
    "autonomy": "review",
    "component_repo": "acme/api-sample",
    "depends_on": [],
    "verification_count": 3
  }
}
```

Passes `specfuse validate-event` (exit 0). Appended to `/events/INIT-2026-0002.jsonl`. Re-read confirms the JSON line parses.

### Step 11 — Emit `task_ready` (no-dep case)

```json
{
  "timestamp": "2026-04-21T20:30:02Z",
  "correlation_id": "INIT-2026-0002/F01",
  "event_type": "task_ready",
  "source": "pm",
  "source_version": "1.0.0",
  "payload": {
    "issue_url": "https://github.com/acme/api-sample/issues/5",
    "trigger": "no_dep_creation"
  }
}
```

Passes validation, appended, re-read. (Per WU 3.11 / F3.14 standardization: `issue_url` is canonical across all task lifecycle events.)

### Contrast with the original Phase 1 Task B run

In the original run, the issue body carried this "Out of scope" bullet (paraphrasing [`/docs/walkthroughs/phase-1/task-B-log.md`](../../../../docs/walkthroughs/phase-1/task-B-log.md) §"Friction surfaced" finding 1):

> Controller-level tests. Out of scope by symmetry with the other widget endpoints, which also only have service-level tests in this repo.

That claim was false — `WidgetsControllerTests.cs` already existed and covered `Create` and `GetById`. The component agent implemented the spec'd change, hit the coverage gate at 0.8604 (below 0.90), and required an in-flight issue body amendment plus three added controller tests before closing the task.

The reconstruction above would catch the same claim at step 4:

```sh
ls tests/OrchestratorApiSample.Tests/WidgetsControllerTests.cs
# → present
```

…and apply step 5's reformulate branch (claim is scope-informing and contradicted, not load-bearing on a cancellation) to rewrite the body so controller-level tests are *included* rather than excluded. The mid-task scope correction never happens because the scope was correct at drafting time. That is the failure mode this skill prevents, and it prevents it by doing exactly what `issue-drafting-spec.md` §Discipline mandates: verify at drafting time, record the evidence on a durable surface, reformulate-or-escalate on contradiction.

## Worked example — INIT-2026-0004/F03 (Python stack + `deliverable_repo`)

> **Historical-reconstruction note (WU 3.10, 2026-04-24).** This worked example was authored during Phase 2 (WU 2.13), when product specs and test plans were committed to the orchestrator repo itself. From Phase 3 onwards, product specs live in a separate product specs repo (e.g., `acme/specs-sample` for the walkthroughs). To prevent the Phase-2-era literal target `<product-specs-owner>/<product-specs-repo>` from being copied into new deployments (F3.7 "stickiness" — confirmed as 2-feature evidence in the Phase 3 retrospective), this example now uses `<product-specs-owner>/<product-specs-repo>` as a placeholder in every `deliverable_repo` reference below. Replace the placeholder with your deployment's product specs repo coordinates when applying this example. The walkthrough path references and event shapes are otherwise unchanged from the Phase 2 reconstruction.

This second example reconstructs how the issue-drafting skill drafts a `qa_authoring` feature targeting `acme/persistence-sample` (Python stack). It was generated from the real Phase 2 WU 2.7 Feature 1 walkthrough, documented in [`/docs/walkthroughs/phase-2/feature-1-log.md`](../../../../docs/walkthroughs/phase-2/feature-1-log.md) §Step 5. The example is deliberately chosen to also showcase the `deliverable_repo` + `## Deliverables` fields added in WU 2.13: the test plan deliverable lives in the product specs repo, not in the component repo where the issue is filed. Like the first example, it is reconstructed with initiative-form ids (the walkthrough ran under legacy ones).

### Why a second example

The first worked example (INIT-2026-0002/F01, above) uses the .NET stack (`dotnet test`, `*.cs` conventions, `IWidgetRepository` Protocol shape). Python target repos require different verification mechanics: `pytest`, `mypy --strict`, `ruff`, `pyproject.toml` for coverage config, Protocol classes rather than C# interfaces. A second concrete example eliminates the mental translation tax for any invocation targeting a Python repo, and simultaneously validates that `deliverable_repo` + `## Deliverables` are used coherently by the skill.

### Input state

Frontmatter entry from `/features/INIT-2026-0004.md`:

```yaml
feature_graph:
  - id: F03
    type: qa_authoring
    depends_on: []
    assigned_repo: acme/api-sample
    required_templates: [test-plan]
```

(Note: `assigned_repo` is the API repo — the issue is filed there as the initiative's primary repo. The deliverable, however, lives in the orchestrator repo. `depends_on: []` → skill owns the `pending → ready` flip.)

Work unit prompt from `/features/INIT-2026-0004-plan.md` (approved):

> Author the test plan for INIT-2026-0004, covering both behaviors: (1) the persistence port's `list_by_quantity_above_async` method on `orchestrator-persistence-sample` (Python), and (2) the API endpoint `GET /widgets?min_quantity=N` on `orchestrator-api-sample` (.NET). The test plan is filed under `docs/walkthroughs/phase-2/test-plans/INIT-2026-0004.md` in the orchestrator repo. The qa_execution feature (F04) will execute these cases; the test plan is the only deliverable of F03.

### Step 1 — Intent

"I will draft and open the feature issue for INIT-2026-0004/F03 on acme/api-sample, labelled `specfuse:qa-feature`, and flip it to `state:ready` on creation (`depends_on: []`). Because the deliverable lives in the orchestrator repo, I will set `deliverable_repo: <product-specs-owner>/<product-specs-repo>` and include a `## Deliverables` section."

### Step 2 — Inputs read

Feature graph entry, plan-review prompt (above), this skill, `issue-drafting-spec.md`. **Target repos not yet read.**

### Step 3 — Draft with claim enumeration

The skill shapes the body against `work-unit-issue.md` v1.1. Because the deliverable is a file committed to the orchestrator repo, it sets `deliverable_repo: <product-specs-owner>/<product-specs-repo>` in the frontmatter and populates a `## Deliverables` section naming the test plan path.

Claims enumerated:

1. **File-existence claim (component repo)** — no test plan for INIT-2026-0004 currently exists on `orchestrator-api-sample`.
2. **File-existence claim (component repo)** — no `docs/` directory exists on `orchestrator-api-sample`.
3. **Convention claim (component repo)** — the existing regression suite lives at `tests/OrchestratorApiSample.Tests/`.
4. **Tooling-command claim (component repo)** — verification contract declares `dotnet test` and coverage threshold 0.90.

### Step 4 — Per-claim verification

Four actions, each against a freshly-fetched `main` on the respective repos:

```sh
# Claim 1 — no test plan file exists
find . -name "INIT-2026-0004*"
# → no matches found (on orchestrator-api-sample main)

# Claim 2 — no docs/ directory
ls docs/
# → directory does not exist on orchestrator-api-sample main

# Claim 3 — regression suite location
ls tests/OrchestratorApiSample.Tests/
# → present; contains WidgetServiceTests.cs, WidgetsControllerTests.cs

# Claim 4 — verification tooling
cat .specfuse/verification.yml
# → tests.command: "dotnet test --no-build --nologo --verbosity normal"
#   coverage.minimum_line_coverage: 0.90
```

### Step 5 — Reconcile

All four claims verified and match the draft. No reformulation, no escalation. Proceed.

### Step 6 — Append evidence to §Context

```
**Drafted 2026-04-22T00:00:00Z; verified at draft time:**

1. No INIT-2026-0004 test plan file on api-sample: `find . -name "INIT-2026-0004*"` on main → no matches found.
2. Regression suite location: `ls tests/OrchestratorApiSample.Tests/` → present, contains `WidgetServiceTests.cs` and `WidgetsControllerTests.cs`; no test plan file there.
3. No `docs/` directory on api-sample: `ls docs/` → directory does not exist on main.
4. Verification tooling: `cat .specfuse/verification.yml` → `tests.command: "dotnet test --no-build --nologo --verbosity normal"`; `coverage.minimum_line_coverage: 0.90`.
```

### Full drafted body

```markdown
---
correlation_id: INIT-2026-0004/F03
task_type: qa_authoring
autonomy: review
component_repo: acme/api-sample
deliverable_repo: <product-specs-owner>/<product-specs-repo>
depends_on: []
generated_surfaces: []
---

## Context

This feature authors the test plan covering both behaviors of **INIT-2026-0004**: (1) the persistence port's quantity-filtered widget listing (F01, on `acme/persistence-sample`) and (2) the API endpoint for quantity-filtered listing (F02, on `acme/api-sample`). Initiative registry: `features/INIT-2026-0004.md`.

The test plan is a product-level artifact committed to the orchestrator repo under `docs/walkthroughs/phase-2/test-plans/INIT-2026-0004.md`. This issue is filed on `acme/api-sample` (the initiative's primary API repo); the deliverable, however, is written to the orchestrator repo (`deliverable_repo: <product-specs-owner>/<product-specs-repo>`). The QA agent performing this feature writes to the orchestrator repo, not to this repo's code paths.

No test plan file for INIT-2026-0004 currently exists on this repo. No `docs/` directory exists on this repo. The existing regression suite lives at `tests/OrchestratorApiSample.Tests/` and must not be modified by this feature.

**Drafted 2026-04-22T00:00:00Z; verified at draft time:**

1. No INIT-2026-0004 test plan file on api-sample: `find . -name "INIT-2026-0004*"` on main → no matches found.
2. Regression suite location: `ls tests/OrchestratorApiSample.Tests/` → present, contains `WidgetServiceTests.cs` and `WidgetsControllerTests.cs`; no test plan file there.
3. No `docs/` directory on api-sample: `ls docs/` → directory does not exist on main.
4. Verification tooling: `cat .specfuse/verification.yml` → `tests.command: "dotnet test --no-build --nologo --verbosity normal"`; `coverage.minimum_line_coverage: 0.90`.

## Deliverables

- `docs/walkthroughs/phase-2/test-plans/INIT-2026-0004.md` — authored test plan covering widget quantity-filtered listing acceptance criteria for both the persistence port behavior (F01) and the API endpoint behavior (F02). Committed to the orchestrator repo (`deliverable_repo: <product-specs-owner>/<product-specs-repo>`), not to this component repo.

## Acceptance criteria

1. File `docs/walkthroughs/phase-2/test-plans/INIT-2026-0004.md` exists in the **orchestrator repo** (not in this repo).
2. The plan covers the persistence-port behavior (F01): at minimum, happy path (widgets returned strictly above threshold), boundary (threshold=0 filters zero-quantity widgets), and empty-repo case (`[]` returned).
3. The plan covers the API endpoint behavior (F02): at minimum, happy path (`200 OK` with JSON array), boundary (missing `min_quantity` defaults to `0`), and invalid-input case (`400 BadRequest` on negative or non-integer `min_quantity`).
4. Each plan case includes: brief setup, the action taken, and the expected observable outcome.
5. The plan file contains a `## Cases` section with at least 6 case entries (3 per behavior).
6. No source files in this repo (`acme/api-sample`) are modified.

## Do not touch

- `tests/OrchestratorApiSample.Tests/WidgetsControllerTests.cs` — implementing test cases in code is F04's job, not this feature's.
- `tests/OrchestratorApiSample.Tests/WidgetServiceTests.cs` — same reason.
- Any source file under `src/` in this repo.
- `.specfuse/verification.yml` — the verification gates are the inherited contract.
- `.github/settings.yml` and any workflow declared as a required check — branch protection configuration is never touched.
- Secrets (`.env`, `*.pem`, `*.key`).
- `.git/` internals.
- Generated directories (`_generated/`, `gen-src/`, or the repo's equivalent) in either component repo.

## Verification

The deliverable lives in the orchestrator repo (`deliverable_repo: <product-specs-owner>/<product-specs-repo>`), not this repo. Verification commands that read the deliverable file run from the orchestrator repo root; no build or test commands run against this component repo (no source changes are made here).

```sh
# Run from orchestrator repo root (deliverable_repo)
ls docs/walkthroughs/phase-2/test-plans/INIT-2026-0004.md
grep -c "##\|###" docs/walkthroughs/phase-2/test-plans/INIT-2026-0004.md
grep "## Cases" docs/walkthroughs/phase-2/test-plans/INIT-2026-0004.md
```

The `grep -c` is informational; confirm a `## Cases` section exists and contains at least 6 case entries (each distinguishable setup/action/outcome block counts as one entry).

## Escalation triggers

- If the behaviors described in the feature spec (quantity-filtered listing semantics) are ambiguous or contradict the implementations delivered by F01/F02, escalate `spec_level_blocker` to return the initiative to plan review.
- If the orchestrator repo path `docs/walkthroughs/phase-2/test-plans/` cannot be created or written (e.g. permission issue), escalate `spec_level_blocker` — the routing assumption needs human review.
- None beyond the four universal triggers in `shared/rules/escalation-protocol.md` otherwise apply.
```

### Step 7 — Idempotency check

```sh
gh issue list --repo acme/api-sample --state all \
  --search "[INIT-2026-0004/F03] in:title" --json number,title,state
# → [] (empty)
```

Empty — no existing issue. Proceed.

### Step 8 — Create the issue

```sh
gh issue create \
  --repo acme/api-sample \
  --title "[INIT-2026-0004/F03] Author test plan for quantity-filtered widget listing" \
  --body-file /tmp/INIT-2026-0004-F03.md \
  --label specfuse:qa-feature \
  --label initiative:INIT-2026-0004 \
  --label type:qa-authoring \
  --label autonomy:review \
  --label state:ready
# → https://github.com/acme/api-sample/issues/10
```

`specfuse:qa-feature` because F03 is a QA feature: the QA dispatcher, not a loop, picks it up from that label. `state:ready` because `depends_on: []`.

### Step 9 — Re-read

```sh
gh issue view 10 --repo acme/api-sample --json number,title,body,labels,state
# → title, body, labels match. State `open`. Round-trip ✓.
```

### Step 10 — Emit `task_created`

```json
{
  "timestamp": "2026-04-22T00:00:00Z",
  "correlation_id": "INIT-2026-0004/F03",
  "event_type": "task_created",
  "source": "pm",
  "source_version": "1.0.0",
  "payload": {
    "issue": "acme/api-sample#10",
    "issue_url": "https://github.com/acme/api-sample/issues/10",
    "title": "[INIT-2026-0004/F03] Author test plan for quantity-filtered widget listing",
    "task_type": "qa_authoring",
    "autonomy": "review",
    "component_repo": "acme/api-sample",
    "depends_on": [],
    "verification_count": 4
  }
}
```

Passes `specfuse validate-event` (exit 0). Appended. Re-read confirms JSON integrity.

### Step 11 — Emit `task_ready` (no-dep case)

```json
{
  "timestamp": "2026-04-22T00:00:01Z",
  "correlation_id": "INIT-2026-0004/F03",
  "event_type": "task_ready",
  "source": "pm",
  "source_version": "1.0.0",
  "payload": {
    "issue_url": "https://github.com/acme/api-sample/issues/10",
    "trigger": "no_dep_creation"
  }
}
```

Passes validation, appended, re-read. (Per WU 3.11 / F3.14 standardization: `issue_url` is canonical across all task lifecycle events.)

### Key differences from the .NET example

| Dimension | .NET example (F01, INIT-2026-0002) | Python/QA example (F03, INIT-2026-0004) |
|---|---|---|
| Stack | .NET — `dotnet test`, `*.cs`, `IWidgetRepository` C# interface | Python — `pytest`, `*.py`, `WidgetRepository` Protocol |
| Feature type | `implementation` | `qa_authoring` |
| Pick label | `specfuse:feature` (the component loop) | `specfuse:qa-feature` (the QA dispatcher) |
| `deliverable_repo` | omitted (deliverable = edited source in `component_repo`) | `<product-specs-owner>/<product-specs-repo>` (test plan lives in orchestrator repo) |
| `## Deliverables` | omitted | present — names the test plan path |
| `§Verification` root | `component_repo` root | `deliverable_repo` root (orchestrator repo) — annotated per-command |
| Claim surface | 3 implementation-state claims (convention, file, tooling) | 4 absence claims (no test plan, no docs dir, regression suite location, tooling) |
| `pending → ready` | simultaneous on creation (`depends_on: []`) | simultaneous on creation (`depends_on: []`) |

## What this skill does not do

- It does **not** construct the feature graph. [`../task-decomposition/SKILL.md`](../task-decomposition/SKILL.md) owns that.
- It does **not** plan a feature's gates or work units, or list them in the brief. The component loop that adopts the feature plans them.
- It does **not** re-ingest plan-file edits. [`../plan-review/SKILL.md`](../plan-review/SKILL.md) owns that.
- It does **not** verify Specfuse template coverage. [`../template-coverage-check/SKILL.md`](../template-coverage-check/SKILL.md) owns that.
- It does **not** flip `pending → ready` for features with non-empty `depends_on`. [`../dependency-recomputation/SKILL.md`](../dependency-recomputation/SKILL.md) owns every such flip. The no-dep case handled here is the single exception where issue creation and ready-flipping are the same operation.
- It does **not** modify [`/shared/templates/work-unit-issue.md`](../../../../shared/templates/work-unit-issue.md). Template modifications require a dedicated WU with explicit backwards-compat justification (WU 2.13 updated the template to v1.1 via that process); this skill consumes the template as-is.
- It does **not** modify [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md). The spec is the inherited contract; revising it requires the level of justification of a shared-rule amendment.
- It does **not** verify orchestrator-internal claims (event log, initiative registry, labels). The spec scopes those out.
- It does **not** author the work unit prompt. The plan-review skill (WU 2.3) co-authors the prompt with the human during `plan_review`; the issue-drafting skill reshapes the approved prompt into a template-compliant body.
- It does **not** choose or change a feature's judge mode, and does not write `judge_disabled` or `judge_disabled_reason` into a component repo. It copies the mode the human confirmed at plan review, with its reason and reference, into the brief (#225); the loop feature is armed from the brief when it is adopted.
- It does **not** flip initiative state, apart from the `generating → in_progress` event of §Step 12. The registry's `state` is unchanged across any drafting pass; the invoking actor (typically the `plan_approved → generating` flow) sets it before this skill runs.
- It does **not** close issues, comment on issues, or re-open closed issues on idempotency skip. The idempotency skip is silent and non-destructive.
- It does **not** open a feature issue without its pick label. An issue without `specfuse:feature` or `specfuse:qa-feature` is never picked up by a loop or the QA dispatcher, and the poller never reads its state.

## References

- [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md) — the inherited contract this skill implements. Authored in WU 1.9; re-read per invocation.
- [`/docs/walkthroughs/phase-1/task-B-log.md`](../../../../docs/walkthroughs/phase-1/task-B-log.md) §"Friction surfaced" finding 1 — the originating incident (symmetry assertion proved false mid-task).
- [`/docs/walkthroughs/phase-1/retrospective.md`](../../../../docs/walkthroughs/phase-1/retrospective.md) §"Finding 3" — the retrospective decision to fix in Phase 1 via a forward spec, then implement in Phase 2.
- [`/shared/templates/work-unit-issue.md`](../../../../shared/templates/work-unit-issue.md) — the frozen v1 template this skill produces bodies against.
- [`/shared/templates/work-unit-issue.example.md`](../../../../shared/templates/work-unit-issue.example.md) — fully-worked template example, referenced for shape and tone.
- [`/shared/schemas/labels.md`](../../../../shared/schemas/labels.md) — the label taxonomy (`state:*`, `type:*`, `autonomy:*`) this skill applies, with the pick labels and `initiative:` of §"The feature issue contract".
- `specfuse/orchestrator/poller.py` (`list_feature_issues`) and `specfuse/orchestrator/qa_dispatcher.py` (`QA_LABEL`) — how the orchestrator selects feature issues by pick label and `[INIT-YYYY-NNNN/FNN]` title prefix; the component loop's feature pick reads the same title, labels and body.
- [`/shared/schemas/event.schema.json`](../../../../shared/schemas/event.schema.json) — event contract; `task_created` and `task_ready` already in the enum.
- [`/shared/rules/verify-before-report.md`](../../../../shared/rules/verify-before-report.md) — universal four-step discipline; §3 carries the per-emission event and version-read checks this skill inherits.
- [`/shared/rules/role-switch-hygiene.md`](../../../../shared/rules/role-switch-hygiene.md) — re-read unconditionally at the start of every invocation.
- [`/shared/rules/escalation-protocol.md`](../../../../shared/rules/escalation-protocol.md) — the escalation surface used on step 5's escalate branch.
- [`/shared/rules/correlation-ids.md`](../../../../shared/rules/correlation-ids.md) — the `INIT-YYYY-NNNN/FNN` format the title-prefix search relies on.
- [`../task-decomposition/SKILL.md`](../task-decomposition/SKILL.md) — upstream skill whose feature graph this one consumes.
- [`../plan-review/SKILL.md`](../plan-review/SKILL.md) — upstream skill whose approved work unit prompts this one reshapes.
- [`/docs/close-judge.md`](../../../../docs/close-judge.md) — `close_judge` on the graph entry, the human's confirmation at plan review and what the brief carries (#225; loop-side lint: specfuse/loop#3869).
- [`../dependency-recomputation/SKILL.md`](../dependency-recomputation/SKILL.md) — downstream skill that owns every non-creation `pending → ready` flip.
- [`../template-coverage-check/SKILL.md`](../template-coverage-check/SKILL.md) — sibling skill that runs before plan approval and is therefore not in the issue-drafting pass.
- [`../../CLAUDE.md`](../../CLAUDE.md) — PM role config that orchestrates this skill alongside its siblings; the "Role-specific verification" clause names this skill as the place the inherited contract is implemented.
- [`/docs/orchestrator-implementation-plan.md`](../../../../docs/orchestrator-implementation-plan.md) §"Work unit 2.4 — Issue-drafting skill" — the work unit that authored this skill.
