# Operator pipeline reference

Full-lifecycle reference for driving a feature from `drafting` through `done` across all four operational agents. The specs-agent entry point is covered in depth in [`operator-runbook.md`](operator-runbook.md); this document picks up at `planning` and covers everything downstream, plus reactive flows (inbox handling, escalations) that don't fit a linear walkthrough.

This is a reference, not a tutorial — read [`operator-runbook.md`](operator-runbook.md) first for context, then come back here when you need the details for a specific agent or flow.

## Lifecycle overview

The orchestrator's feature state machine is defined in architecture §6.1 and §6.3. Owners by transition:

| Transition | Owner | Trigger |
|---|---|---|
| `(new) → drafting` | Specs agent | feature-intake skill creates registry entry |
| `drafting → validating` | Specs agent | spec-validation skill, `validation_requested` |
| `validating → planning` | Specs agent | spec-validation skill, `validation_passed` |
| `planning → plan_review` | PM agent | task-decomposition skill produces a plan |
| `plan_review → generating` | Human | approves the plan |
| `generating → in_progress` | PM agent | first task issue opened (`first_task_opened` semantics) |
| `in_progress → done` | Merge watcher | last task PR merges; branch protection green |
| `* → blocked` | Any agent | escalation written to `/inbox/human-escalation/` |
| `blocked → <prior>` | Human | resolves the escalation |

Task-level transitions (`pending → ready → in_review → done`) are owned by the PM agent (`pending → ready` via dependency-recomputation), the component agent (`ready → in_review` via PR submission), and the merge watcher (`in_review → done`). A task with no PR to watch — a `qa_execution` task, a `qa_curation` task on the empty-curation branch, or a task whose PR merges on a repo no merge watcher watches — is moved `in_review → done` by the human instead (`shared/rules/state-vocabulary.md` §"Closing a task with no PR to watch").

## Specs agent (drafting → planning)

The specs agent ships in the `specfuse-authoring` plugin, not in this repo; see [`operator-runbook.md`](operator-runbook.md). Skills: ideation-capture, ideation-shape, ideation-groom, initiative-intake, spec-drafting, spec-validation, spec-issue-triage. This section covers only the reactive skill (spec-issue-triage) since the others are session-driven and live in the runbook.

### Spec-issue triage

When a downstream agent (component or QA) files a spec issue, it lands as a markdown file under `/inbox/spec-issue/` using [`shared/templates/spec-issue.md`](../shared/templates/spec-issue.md). The specs agent's `spec-issue-triage` skill (`specfuse-authoring`) is reactive: open a session, point the agent at the inbox file, and it triages.

The triage decision tree:

1. **Spec-content fix** (issue names a `/product/` file with a content problem) — agent edits the spec, re-runs validation, emits `spec_issue_resolved`.
2. **Generator-template fix** (issue names a `_generated/` file with a template problem) — agent files an issue against the generator project via `gh`, emits `spec_issue_routed`. The orchestrator does not fix generator templates directly; that's Phase 5 work.
3. **Spec error propagated through generation** (issue names `_generated/` but the root cause is in the spec) — agent treats it as case 1, fixes the spec, regenerates. This is the subtlest case; case-(c) in the skill.
4. **Ambiguous** — agent escalates to the human via `/inbox/human-escalation/`.

Inbox files move to `/inbox/spec-issue/processed/` after triage; they're never deleted.

> **Note (Phase 5 carry).** The spec-issue-triage skill was authored in WU 4.5 but never exercised at runtime during Phase 4 — no spec issue was filed during the walkthroughs. Treat the first real-project triage as a smoke test; report any contract bugs as Phase 5 inputs.

## PM agent (planning → generating)

The PM agent ([`agents/pm/CLAUDE.md`](../agents/pm/CLAUDE.md), v1.6.3 frozen) picks up at `planning` and converts the validated spec into a task graph plus open GitHub issues. Skills:

- **task-decomposition** — reads the feature registry and `/product/` specs, produces a task graph with `pending`/`ready` states, types (`implementation`, `qa_authoring`, `qa_execution`, `qa_curation`, `qa_regression`), dependencies, and worked-example WU prompts. Emits `feature_state_changed(planning → plan_review)`.
  Before a candidate implementation task enters the graph it is checked against the assigned repo's default branch: the entry records what was found in `main_evidence` (paths and commit, or an explicit not-found with what was searched), and behaviour that already exists becomes one validate-and-pin task for the repo instead of a build task per surface (#223; [`default-branch-evidence.md`](default-branch-evidence.md)).
  For each `qa_execution` task, and any task whose acceptance needs a running host, it names the `environment` on the entry: host, auth (and what the assertions need from the identity provider) and data setup, whether each exists today, and how the plan resolves a piece that does not (a task of this graph builds it, the plan is scoped to what exists, or the assertions move). `preflight` names the project checks to run before the task is dispatched, and tasks that share standing test users get the same `resources` entry (#224; [`environment-and-preflight.md`](environment-and-preflight.md)).
  For each task that needs a live host, and any task whose suite runs longer than the loop's terminal-judge timeout, it proposes `close_judge` on the entry: `default`, `human-proof` (the live proof moves to a human step) or `disabled` (the terminal judge is off for the feature), with the reason (#225; [`close-judge.md`](close-judge.md)).
  It estimates each implementation task on the entry (`size`: work units and gates, from the operations it covers and its hand-written surfaces) and, when one exceeds the bound your project sets in `project/planning.yml` (12 work units and 2 gates by default), splits it along the dependency seam, so each task that depends on it waits only for the slice it needs (#226; [`feature-size.md`](feature-size.md)).
  A regeneration is planned as its own graph entry (`regen` on an `implementation` entry: groups, specs commit, acceptance "the component's gates are green on the regen branch"), pointing at the covering pull request when one is consumed; every task of the repo that needs the regenerated code names the groups in `needs_regen` and depends on it (#228; [`regeneration-gate.md`](regeneration-gate.md)).
- **plan-review** — shows that evidence in the plan's "How the graph was derived" and refuses a plan in which an implementation task has none (`specfuse pm evidence --initiative <ID> --check`); shows each QA-execution or live-host task's environment in "Environment" and refuses, with the same command, a plan whose `qa_execution` task has none or has a missing piece with no resolution; shows the judge mode of each live-host or long-suite task in "Close judge", asks you through one `needs_human` item per task to confirm a mode other than `default`, records your reply with `specfuse pm answer` and cites it on the entry (`close_judge.answer_ref`); shows each implementation task's estimated size against your project's bound in "Feature size", warns about a task above it, and asks you, one `needs_human` item per task, to have it split or to accept it with a reason (`size.accepted`); then presents the plan for human approval, once `specfuse pm evidence --initiative <ID> --check --from-plan --approval` passes. The human's `approve` answer flips state to `generating` and unblocks issue creation.
- **template-coverage-check** — sanity-checks that the plan's task types map to the available skill/template surface. Operator-directed; entry condition expects `state == planning` (Phase 3+4 finding F3.27/F4.7 — known low-severity friction).
- **issue-drafting** — creates GitHub issues in the involved component repos using [`shared/templates/work-unit-issue.md`](../shared/templates/work-unit-issue.md). Threads the correlation ID through the title (`[FEAT-YYYY-NNNN T01]`), branch name suggestion, body, and labels. Emits `task_created` events.
- **dependency-recomputation** — sole writer of task-level `pending → ready`. Re-runs whenever a task's dependencies' merge state changes (today: human-driven; Phase 5 plans a merge-watcher to automate this).

### Driving a PM session

Open a Claude Code session with `agents/pm/CLAUDE.md` as the role prompt. Tell it: *"Pick up FEAT-YYYY-NNNN."* Expect:

1. Agent reads the registry, confirms `state: planning`, reads `/product/` specs.
2. Agent proposes a task graph; review the proposed types and dependencies, and in "How the graph was derived" whether each implementation task builds something new or validates and pins behaviour the component already ships.
3. Agent invokes plan-review for your approval. If you approve, state flips to `generating`.
4. Agent invokes issue-drafting to open issues in component repos. Watch the agent's `gh issue create` output and verify each issue lands.
5. Agent recomputes dependencies; the entry tasks (no upstream deps) flip to `ready`. The first task opened triggers `generating → in_progress`.

### Waiting on another repo, and answering the PM

- **External blockers.** When an initiative's next step waits for something outside its features (a generator bug, its fix PR, a generator release, another repo's PR), the PM records each one in `next_step.blocked_by` (`{ref: owner/repo#N, kind: issue|pr, until: closed|merged}`, or `{ref: owner/repo@0.32.*, kind: release, until: published}`). `specfuse pm status --github` shows which are still open. The poller checks them on every pass; once all have cleared it hands the step to `pm-agent` and adds a `needs_human` item `blockers-cleared` asking you to open a PM session (Herdr shows the initiative `blocked`). Field rules and matching: [`status-json.md`](status-json.md) §"External blockers". External blockers hold the step, not the features: to stop the poller moving any feature, park the initiative (`specfuse pm transition --to blocked [--hold-until DATE]`, [`pm-update.md`](pm-update.md) §"Parking an initiative").
- **Answers in your own words.** When the PM asks you something through `needs_human` and you reply, it records your reply verbatim with `specfuse pm answer` before copying it into any loop field that must be in your words (a re-arm reason, a judge-disable reason, a waiver, a human step's evidence). The answered item moves to the registry's root `history.needs_human_answered`, which stays after the initiative closes; `specfuse pm answer show --initiative <INIT> --id <id>` prints what was recorded and its reference, `<INIT>#needs_human/<id>`. You can record one yourself the same way: `specfuse pm answer --initiative <INIT> --id <id> --via chat --text "<your words>"`.
- **Standing instructions, and their one scope.** A standing instruction ("accept your recommendations", "re-arm infrastructure failures without asking me") lets the PM act without asking you, but only in one case: **re-arming a work unit after a failure that is not the code's fault** (the environment, infrastructure, flaky tooling, a harness or sandbox problem). That is the only scope, `re-arm-non-code-failure`. Such a re-arm cites the standing authorization, `<INIT>#standing/<id>`, beside the failure's evidence. **Waivers, disabling the AI judge, and the evidence of a human step** (a live proof, an iac merge, a console action) are never covered, however you phrase the instruction: the PM asks you through `needs_human` each time and records your answer for that case.
  - *The judge mode is asked at plan review, not at the close (#225).* For each feature whose close the loop's terminal judge cannot judge as usual (its oracle drives a live host, or its suite outlasts the judge's timeout) the plan's "Close judge" section shows the proposed mode and the PM asks you to confirm it, one `needs_human` item per feature. Your reply is recorded verbatim and cited on the feature (`close_judge.answer_ref`), then copied into the feature's brief so the loop feature starts with it (`judge_disabled` and `judge_disabled_reason` for `disabled`). The plan cannot be put forward for approval while one of these is unanswered, and a standing instruction does not answer it. Details: [`close-judge.md`](close-judge.md).
  - *A feature above the size bound is asked the same way (#226).* The plan's "Feature size" section shows what each implementation feature is estimated at, against the bound in your `project/planning.yml` (`feature_size: {max_work_units, max_gates}`; 12 and 2 when unset). For one above it that the PM could not split along its dependencies, you say where to split it, or accept it as it is and say why; your reason is recorded and cited on the feature. The plan cannot be put forward for approval while such a feature is neither split nor accepted. Details: [`feature-size.md`](feature-size.md).
  - *Giving one.* Tell the PM in the session (or on an issue or review); it records your words verbatim with `specfuse pm answer standing --initiative <INIT> --scope re-arm-non-code-failure --via chat --text-file <file>`, which adds an entry to the registry's root `history.standing_authorizations` and commits. You can run it yourself with `--text "<your words>"`. Each initiative records its own.
  - *Withdrawing one.* Say so; the PM records it with `specfuse pm answer revoke --ref <INIT>#standing/<id> --text "<your words>"`. The entry is kept, with `revoked_at` and `revoked_text`, so what was done under it stays traceable, and nothing may cite it afterwards.
  - *Checking.* `specfuse pm answer show --ref <INIT>#standing/<id>` prints the text, scope and whether it is revoked (`--json` for tools); `specfuse pm status --json` lists them under `initiatives[].history.standing_authorizations`. A decision the PM takes under one cites it as `answer_ref` ([`decision-log.md`](decision-log.md)).

### PM gotchas

- **`task-decomposition` cardinality wording.** F3.17 / F4.6: the skill's parsing of `## Scope` cardinality clauses can miss narrative specs without `### Behavior` headings. If the agent proposes a task count that surprises you, re-check your spec's scope language (the spec-drafting skill's F3.32 absorption is the upstream defense).
- **Issue path bug F4.10.** The issue-drafting skill's worked example referenced `product/features/test-plans/` instead of `product/test-plans/` once during Phase 4. The QA agent recovered (schema-guided), but if you see a generated issue body with `product/features/test-plans/`, edit the issue manually and note it.
- **`autonomy_default: review` is the safe default.** Even with `auto`, the PM agent gates plan-review on a human; `review` extends that gate to per-task issue creation. Use `review` for the first 2–3 real-project features.

## Component agent (ready → in_review, per repo)

The component agent ([`agents/component/CLAUDE.md`](../agents/component/CLAUDE.md), v1.5.2 frozen) runs **once per component repo** — open a separate Claude Code session per repo, with that repo as the working directory. Skills:

- **verification** — pre-PR check: build passes, tests pass, lints pass, no `/business/` writes, no override-registry violations. Phase 3 WU 3.8 added a build step before tests; if you see test runs without prior builds, the skill is being skipped.
- **pr-submission** — opens a PR via `gh pr create` with the work-unit body, threads the correlation ID through the title and branch name, links the issue. Emits `task_state_changed(ready → in_review)`.
- **escalation** — files a spec issue (when the spec is ambiguous or contradicts itself) or a human escalation (when the work crosses never-touch boundaries or hits autonomy gates).

### Driving a component session

Open Claude Code with the **component repo as cwd** and `agents/component/CLAUDE.md` as the role prompt. Tell it: *"Pick up issue #N in this repo."* Expect:

1. Agent reads the issue body, the linked feature registry, and the relevant `/product/` specs.
2. Agent confirms the task is `ready` (not `pending`) and that no upstream override conflicts exist.
3. Agent writes hand-written code, **never** in `_generated/` paths or any directory listed in [`shared/rules/never-touch.md`](../shared/rules/never-touch.md).
4. Agent runs verification (build, tests, lints).
5. Agent invokes pr-submission. PR opens; task transitions to `in_review`.

The merge watcher (a GitHub Action; Phase 5 will formalize it) handles `in_review → done` once branch protection is green. When the task's PR merges on a repo no merge watcher watches, the human closes the task instead (`shared/rules/state-vocabulary.md` §"Closing a task with no PR to watch").

**Done without a met close.** The merge watcher does not hold a merge, so a feature can become `done` over a loop close that is not `met`. Its `task_completed` event says so: `payload.close` = `{verdict, judged, judge_disabled, source}`, read from the feature's loop folder at the merge commit (left out when the folder records no verdict). `specfuse pm status` prints `done without a met close (...)` under such a feature, with the entries of its `FOLLOW-UPS.md`, and also marks a feature whose judge you disabled or that you closed by hand over the loop (`close.source: human`, or `pm` when the PM recorded it for you). The PM answers each one in the change that handles the event: a decision naming who accepted the close and why, which is yours to give (it asks through `needs_human` when you have not said), or the follow-up issues and features for the gaps. Details: [`status-json.md`](status-json.md) §"Done without a met close".

### Component gotchas

- **One agent per repo, no cross-repo writes.** A component agent never reaches into another component repo; cross-repo work is decomposed at PM time.
- **Overrides are the component agent's exclusive write surface.** The agent reconciles `/overrides/` for its repo only, per [`shared/rules/override-registry.md`](../shared/rules/override-registry.md). Specs and QA agents do not touch overrides.
- **Branch protection settings can block the regression fallback** (F4.15). If you induced a regression to exercise the qa-regression loop and find the component agent can't push the fix-branch, check that branch protection allows your PR-submission flow on that repo.
- **`gh` permission scopes** can block label edits or pushes (F4.8). Verify `gh auth status` shows `repo` and `workflow` scopes before the first session.

## QA agent (per task)

The QA agent ([`agents/qa/CLAUDE.md`](../agents/qa/CLAUDE.md), v1.5.2 frozen) handles four task types, each with its own skill and its own session pattern:

- **qa-authoring** — converts a feature's acceptance criteria into a test plan at `/product/test-plans/<plan-file>.md` (the plan's `feature_correlation_id` with `/` replaced by `-`: `INIT-2026-0001/F02` → `INIT-2026-0001-F02.md`), validating against [`test-plan.schema.json`](../shared/schemas/test-plan.schema.json). Each `test_id` has `covers`, `commands`, `expected`. Authoring is *collapse-only* on cardinality (F3.32 / F3.17): the skill never expands beyond the spec's stated count; only collapses with explicit justification.
- **qa-execution** — runs the test plan against the deployed component(s). Operator-directed (the skill's Rule 1 says `qa_execution never auto`). Captures observed-vs-expected per test, emits `qa_execution_completed` (clean) or `qa_execution_failed` (with failure detail).
- **qa-regression** — on `qa_execution_failed`, files a *new* implementation task back to the PM agent's task graph (Q4 cross-attribution invariant: never write labels or state to the failed implementation task). When the regression fix lands and re-execution passes, emits `qa_regression_resolved` + `escalation_resolved`.
- **qa-curation** — promotes test cases to a long-running regression suite. Reactive; runs at human direction.

### Driving a QA session

Open a Claude Code session with `agents/qa/CLAUDE.md` as the role prompt. Tell it: *"Pick up `qa_authoring` task #N for FEAT-YYYY-NNNN."* (or `qa_execution`, etc.). Expect:

1. Agent reads the task, the feature registry, the spec, and any existing `/product/test-plans/` artifact.
2. For authoring: agent produces the test plan, validates schema, runs `specfuse pm qa plan check` on it, opens a PR.
3. For execution: agent runs each test command, captures output, compares to `expected`, reports the per-test verdict.
4. Agent emits the appropriate task lifecycle event.

### Checking a plan against the spec

`qa-authoring` runs this before it emits `test_plan_authored`, and does not emit while it reports a finding. You can run it yourself on any plan, at plan review or in the specs repo's CI:

```sh
specfuse pm qa plan check product/test-plans/<plan-file>.md --spec <OpenAPI file or specs root> [--json]
```

For every step that declares a `request` and an `expect`, it checks that the route and method exist, that each asserted status is one the operation declares, and that each asserted body path (JSONPath, jq or JSON Pointer) resolves in the response schema for that status; it also checks that each precondition names a fixture or an earlier step. Read only. Exit 0 with no findings, 1 with findings, 2 when the plan or the spec cannot be read. A test with no structured `steps` is reported as not checked, never passed. See [qa-plan-check.md](qa-plan-check.md).

### QA gotchas

- **`dotnet test --no-build` false-greens (F4.13).** If your component repo uses .NET, ensure the qa-execution skill's invocation builds first. Phase 4 caught this in Feature 2; the underlying SKILL.md fix is on the QA frozen surface (Phase 5+).
- **Runtime-port discovery.** The qa-authoring skill's port-discovery discipline (Phase 3 WU 3.9) means tests should not hard-code ports; if you see hard-coded ports in a generated test plan, that's a bug, not a feature.
- **Q4 invariant audit.** During a regression cycle, verify the QA agent files a *new* implementation task — it must not edit the original failing implementation task's labels, state, or body. The retrospective (Phase 4 §"Q4 cross-attribution audit") shows the audit pattern.
- **First-pass clean is normal.** If qa-execution passes on first pass, that's the happy path. The qa-regression skill is for the unhappy path; you do not need to manufacture a regression to exercise it on every feature.

## Generated code behind the specs

Spec changes that land outside an initiative (fixes, small follow-ups) leave generated code behind with nothing to say so. Fetch the specs clone and the component clones, then:

```sh
specfuse pm drift check --specs-repo PATH [--specs-ref origin/main] --repo PATH [--repo PATH ...] \
  [--input PATH ...] [--generator-version X] [--covered-by-open-prs] [--json]
```

It lists every generated group (`specfuse-stamp.<Group>.json`) of every repo as `current`, `behind` (with the number of changed input files and a few of them, or the generator-version mismatch), `unknown` (its `specsCommit` is not in the specs clone: fetch it) or `covered` (an open PR already changes a stamp). `--input` takes the generator inputs your handoff contract names (spec root, generator project config); without it any specs change counts. A covered group names the covering PR (number, URL, head branch) and the `specsCommit` and `generatorVersion` of the PR's version of its stamp, read at the PR head (`covering_pr` in `--json`, with `at_or_after_specs_ref`, `inputs_current` and `generator_version_matches`): the PM consumes such a PR instead of regenerating when it covers what a feature needs (#207). Read only, never fetches; only `--covered-by-open-prs` asks GitHub, through `gh`, and a `gh` failure is a warning, not cover. Exit 0 clean, 1 when anything is behind or unknown, 2 on a usage error. See [architecture §9.1](orchestrator-architecture.md#91-generated-code-rules).

## Delivery readiness

Before an initiative is picked, and again at intake and plan approval, `specfuse pm readiness` rates what it would wait on: the generator (open issues in the areas it needs, of which only a high-severity bug is something to wait for; announced breaking changes; each targeted repo's pin against the latest release), concurrent work in the same repos (dormant initiatives are listed, not counted), blocking issues, resources (not assessed yet), human-only steps clustered at the end, and open spec questions. It recommends `go`, `go-with-risks` or `wait`:

```sh
specfuse pm readiness --stage pick|plan [--initiative INIT] [--area NAME ...] [--repo PATH ...] \
  [--specs-repo PATH] [--github] [--json]
```

It reads `project/readiness.yml` (seeded by `pm init` / `pm upgrade`; fill in its `TODO(project)` values). Without `--github` the GitHub checks are not assessed, never green. Exit 0 on go, 1 on go-with-risks or wait, 2 on a usage error. See [readiness.md](readiness.md).

## Lessons that recur across component repos

Each component repo keeps its own loop `LEARNINGS.md` and nothing reads across them. When an initiative closes, the PM runs:

```sh
specfuse pm learnings --repo PATH [--repo PATH ...] [--state-root PATH] [--min-repos 2] [--json]
```

It reads `.specfuse/LEARNINGS.md` and the non-passing `attempt_outcome` events of `.specfuse/features/*/events.jsonl` of each clone at `origin/<default branch>` (the working tree, with a warning, when that ref is missing) and reports the lessons recorded in two or more repos, the failures that recurred in a repo after another had recorded the matching lesson, and a proposed destination for each: the orchestration `LEARNINGS.md`, a `shared/rules/` rule, or an upstream issue when a lint or driver change would prevent it. The match is deterministic token overlap, with no model call; the PM reads each cluster and decides. Read only, never fetches. Exit 0 when nothing is left to promote and nothing recurred, 1 otherwise, 2 on a usage error. See [learnings.md](learnings.md).

## Inbox handling

The orchestration repo's `/inbox/` has two compartments:

- `/inbox/human-escalation/` — anything an agent escalates to you. Read these promptly; the feature is in `blocked` state until you respond. Escalation file format: [`shared/templates/human-escalation.md`](../shared/templates/human-escalation.md).
- `/inbox/spec-issue/` — spec issues filed by component or QA agents. Triaged by the specs agent (see "Spec-issue triage" above). After triage, files move to `/inbox/spec-issue/processed/`.

You should not need to write to `/inbox/` directly. If an agent has missed a beat and you find yourself wanting to drop a file in `/inbox/`, that's a signal to either restart the agent's skill or escalate via the existing protocol.

## Escalations

Per [`shared/rules/escalation-protocol.md`](../shared/rules/escalation-protocol.md), every agent escalates by writing a file to `/inbox/human-escalation/` and transitioning the feature to `blocked`. Common reasons (see each agent's `## Role-specific escalation` section for the full list):

- `spec_level_blocker` — the agent can't proceed without a spec change or human adjudication.
- `override_expiry_needs_review` — an override conflicts with the work and the human must decide.
- `autonomy_requires_approval` — the feature's autonomy gate triggered.
- `spinning_detected` — the agent has retried beyond the threshold (3 cycles, wall-clock, or token budget).

To resolve an escalation: read the file, take the named action (edit a spec, retire an override, approve, etc.), then **emit an `escalation_resolved` event manually** if the agent's flow doesn't do it automatically. The feature transitions out of `blocked` to its prior state when you do.

## Working with multiple sessions

A single feature can have several concurrent sessions: one specs (during drafting), one PM (during planning/generating), N component (one per involved repo), and several QA (one per active QA task). Operator hygiene:

- **Each session has one role.** Do not switch role mid-session by reloading a different `CLAUDE.md`. Open a new session.
- **Re-read the registry between sessions.** Multi-session features accumulate state; agents do this automatically per role-switch-hygiene, but it's worth confirming.
- **One feature per session.** Multi-feature sessions confuse correlation-ID threading.
- **Logs are append-only.** `/events/FEAT-YYYY-NNNN.jsonl` is the source of truth for what happened. Do not edit historical events; if a bad event landed, write a corrective event with a clear payload, not a redaction.

## Running the runner and the poller under Herdr

[Herdr](https://herdr.dev) lists which terminals are working, blocked on you or done. `specfuse run` reports one line per feature there; `specfuse runner` and `specfuse poller --interval N` report one line per initiative, named `specfuse-pm:<INIT-ID>`, showing the initiative's state rather than the last child's:

| Herdr | When |
|---|---|
| `blocked` | the registry's `next_step.needs_human` has an unanswered `level: stops` item (including the `blockers-cleared` notice the poller adds when a step's external blockers have all cleared); an escalation for the initiative is in `inbox/human-escalation/`; the initiative is in `plan_review` or `blocked`; a decision is `under-review`; a feature is labelled `state:blocked-*`; under the runner, a feature's loop stopped for a person (exit 1 or 2, a gate awaiting review, a crash), or a preflight check stopped a feature's dispatch (`could_not_run`) |
| `working` | a feature is `state:in-progress`, the runner is driving (poller passes, worktree setup, a loop), or a `level: call` decision is owed with work going on |
| `idle` | waiting on something external (PR review, the merge watcher, `next_step.blocked_by`) with nothing owed by a person |
| `done` | the initiative is `done` or `abandoned` |

- **The runner owns the terminal.** Before it starts any loop it sets `SPECFUSE_HERDR_OWNER` to its own pid, so the drivers it runs report nothing and cannot overwrite its line. A feature that stops keeps the initiative `blocked` until the runner exits, even when the next feature completes.
- **Holding.** `SPECFUSE_HERDR_HOLD=1` is not passed to the drivers (a held driver would pause the whole runner); the runner holds at its own exit instead, showing its last state until you press Enter.
- **The poller** reports after every pass of `--interval`, from the labels the pass just read. A one-shot `specfuse poller`, `specfuse pm status` and `specfuse pm decisions` report nothing; nor does `--dry-run`.
- **Several initiatives.** Each runner or poller drives one initiative, so run each in its own Herdr terminal; the app name tells their lines apart.

The rules are the loop's (see its `running-under-herdr` guide): on when `HC_TERMINAL_ID` is set (`SPECFUSE_HERDR=1` forces it on, `0` off), written to `/dev/tty` and never stdout, nothing without a controlling terminal. Reporting is a view only: it never fails a pass and nothing reads it back. Code: `specfuse/orchestrator/herdr.py`.

## Shared resources and verification cadence

Two registry fields shape how features run once dispatched.

- **Shared execution resources** (#209). A `feature_graph` entry may list `resources: [{name, mode: exclusive|shared}]`, the bench, database pools or standing test users its loop holds; `project/resources.yml` describes each name and may give a `check` command for holders the orchestrator did not start. `specfuse runner` does not start a feature while a resource it needs is held, by a running feature of any initiative or by what the check reports: it prints who holds it, leaves the feature `waiting_resource` and retries on the next pass. A check that fails or times out is a warning, not a block. `specfuse pm status` shows the holders (`--check-resources` runs the checks). Details: [`execution-resources.md`](execution-resources.md).
- **Preflight checks** (#224). `project/preflight.yml` declares named checks (`command`, `expected_exit` default 0, `timeout_seconds`, `description`), and a `feature_graph` entry names the ones it needs (`preflight: [api-up, test-users]`). `specfuse runner` and the QA dispatcher run them, from the orchestration repo's root with your environment, before starting the feature. When one fails nothing is started: the runner prints the check's name and output, marks the feature `could_not_run` for the pass (not `blocked`: no attempt was made) and exits 3; the QA dispatcher leaves the issue `state:ready` and emits no `qa_execution_failed`. Fix what the check names, confirm with `specfuse pm preflight --initiative <INIT> --feature <FNN>`, and run the driver again. A check's output is printed, so it must not echo a secret. Features that share standing test users are serialized by giving them the same `resources` entry. Details: [`environment-and-preflight.md`](environment-and-preflight.md).
- **Regeneration gate** (#228). A `feature_graph` entry carrying `regen` is a regeneration planned as its own entry; the features that need the regenerated code (`needs_regen`) depend on it. The poller leaves them `pending` and `specfuse runner` does not start their loops (`waiting_regen`, exit 0) until the entry is done: its issue is done, or its `pr` is merged with no failed or running check. `specfuse pm status --github` shows the regen branch `green`, `pending` or `failing` (`unchecked` offline). A failure is reported against the regen entry: record the generator issue in `next_step.blocked_by` with `kind: issue` and `feature: <the regen entry>`, not on a work unit of a waiting feature. `specfuse pm evidence --check` refuses a plan not yet approved in which a feature with `needs_regen` does not depend on its regen entry. See [`regeneration-gate.md`](regeneration-gate.md).
- **Limits and the stop switch** (#249). `project/limits.yml` caps each initiative's agent spend (`max_cost_usd`) and agent time (`max_agent_hours`), with per-initiative values under `initiatives`, and the features running at once (`running.max_features`). At a limit, or while `specfuse pm stop` is in place, `specfuse runner` starts nothing more for the initiative (`over_budget` / `stopped`, exit 4) and the QA dispatcher starts no QA session for it; over the running cap a feature is left waiting. `specfuse pm limits` shows the spend; `specfuse pm resume` lifts a stop. See [`limits.md`](limits.md).
- **Autonomy dials** (#254). `project/autonomy.yml` hands a transition that is yours by default to the orchestrator, project-wide or per initiative. `qa_execution_close: auto-on-pass` lets the poller close a reviewed `qa_execution` task whose latest run passed, with no regression open (`task_completed`, `source: pm`); a failed run stays yours. `gate_arm: auto-on-plan` lets `specfuse runner` arm a gate's successor when the gate ran on plan (the loop's off-plan signal) and the loop's arm predicate passed; off-plan gates and supervised features still stop for you (#251). Seeded at `human` / `review`. See [`../shared/rules/state-vocabulary.md`](../shared/rules/state-vocabulary.md) §"Closing a task with no PR to watch".
- **The supervisor** (#250). `specfuse pm supervise` drives every initiative in `generating` or `in_progress`, pass after pass: its runner, then one QA-dispatcher pass. It reports each stop that needs you once (printed, and to `--notify-command` / `$SPECFUSE_NOTIFY_COMMAND`), and stays quiet about stops a later pass resolves. One supervisor per orchestration repo (a lock under `.specfuse-run/supervisor/`). See [`supervisor.md`](supervisor.md).
- **Merge trust** (#255). `specfuse pm trust` reports per component repo how far its closes can be trusted, from recorded events: judged closes, judge disagreements and lowerings, closes not met, human overrides, regressions. Read only; auto-merge is not built and would gate on this. See [`merge-trust.md`](merge-trust.md).
- **Verification cadence** (#211). `verification: {full_suite: last-close-per-component}` in the registry runs a component's full suite only at its last close in the initiative; the other closes run the gate's tests plus nearby areas. `specfuse pm verification --initiative <INIT>` says which close is which, the PM stamps it into each close unit, and the runner prints it before starting a loop. The default, `every-close`, is unchanged behaviour. Details: [`verification-cadence.md`](verification-cadence.md).

## Known carry items affecting operations

These are documented friction points carried into Phase 5+ that you may encounter on a real project. None block the pipeline; each has a named home.

| Carry | Symptom | Workaround |
|---|---|---|
| F4.1 | Specfuse validation simulated, not run | Install the validator CLI before Step 4 of the runbook |
| F4.2 | `/tmp` writes blocked in some sandboxes | Set `$TMPDIR` to a writable path |
| F4.7 / F3.27 | template-coverage-check expects `state == planning` | Operator-directed invocation; not a blocker |
| F4.8 | `gh` permissions blocked label/push | Verify `gh auth status` shows `repo` + `workflow` scopes |
| F4.10 | Issue body mis-references `product/features/test-plans/` | Edit issue body manually if observed |
| F4.13 | `dotnet test --no-build` false-greens | Ensure build runs before tests in qa-execution |
| F4.15 | Branch protection blocked regression-fix push | Adjust branch protection if exercising induced regressions |
| F3.11 | Long SKILL.md files exceed 25k token read limit | Read in chunks; the agent handles this internally |
| F3.33 | `tail -1 log \| json.tool` fails on blank trailing line | Use `grep -v '^$' log \| tail -1 \| json.tool` |
| Phase 5 carry | spec-issue-triage runtime path unvalidated | Treat first real triage as a smoke test |

Full carry list and dispositions: [`walkthroughs/phase-4/retrospective.md`](walkthroughs/phase-4/retrospective.md) §"Carry list for Phase 5 inputs".

## Reference

- Architecture: [`orchestrator-architecture.md`](orchestrator-architecture.md)
- Vision: [`orchestrator-vision.md`](orchestrator-vision.md)
- Implementation plan: [`orchestrator-implementation-plan.md`](orchestrator-implementation-plan.md)
- Specs runbook: [`operator-runbook.md`](operator-runbook.md)
- Per-role configs: specs in the [`specfuse-authoring`](https://github.com/specfuse/authoring) plugin; [`/agents/pm/`](../agents/pm/), [`/agents/component/`](../agents/component/), [`/agents/qa/`](../agents/qa/)
- Shared substrate: [`/shared/`](../shared/)
- Walkthrough logs (worked examples): [`walkthroughs/phase-1/`](walkthroughs/phase-1/), [`walkthroughs/phase-2/`](walkthroughs/phase-2/), [`walkthroughs/phase-3/`](walkthroughs/phase-3/), [`walkthroughs/phase-4/`](walkthroughs/phase-4/)
