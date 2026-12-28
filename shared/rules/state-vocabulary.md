# State vocabulary

Two state machines govern work in the orchestrator: one for features, one for tasks. Every agent pattern-matches on the state names and transition owners listed here, so exact wording is load-bearing.

**This is the orchestrator (execution) surface's state doc.** The shared lifecycle *spine* — the `drafting → validating → planning → … → done` state names common across surfaces — is defined canonically in the core methodology substrate (`methodology/glossary.md` §"Lifecycle states", provisioned into consumer repos as `.specfuse/methodology/glossary.md`). This file layers the orchestrator's **task state machine** and the **per-role transition ownership** (specs, pm, component, qa, merge-watcher) on top of that spine — both of which are execution-plane specifics that stay local and do not belong in core.

**Architecture §6 is normative.** This file mirrors the state machines and transition ownership in architecture §6.1–§6.3 for agents that pull `/shared/rules/` into context. If this file and the architecture document disagree, the architecture wins and this file is wrong.

## Feature states

```mermaid
stateDiagram-v2
    [*] --> drafting
    drafting --> validating
    validating --> planning
    planning --> plan_review
    plan_review --> generating
    generating --> in_progress
    in_progress --> blocked
    blocked --> in_progress
    in_progress --> done
    in_progress --> abandoned
    blocked --> abandoned
    done --> [*]
    abandoned --> [*]
```

| State | Meaning | Owner of entry transition |
|---|---|---|
| `drafting` | Human writing specs with the specs agent | Human (creates feature) |
| `validating` | Specfuse validation running | Specs agent |
| `planning` | PM agent building the task graph | Specs agent |
| `plan_review` | Human reviewing/editing the plan | PM agent |
| `generating` | Specfuse producing boilerplate across component repos | Human (approval gate) |
| `in_progress` | At least one task is active | PM agent (after generation) |
| `blocked` | Feature-level issue requires human attention | Any agent (on feature-level escalation) |
| `done` | All tasks complete | PM agent (on last task `done`) |
| `abandoned` | Explicitly killed | Human |

The enum in `shared/schemas/feature-frontmatter.schema.json` is the machine-readable source for these names. A feature whose frontmatter `state` falls outside this enum is invalid.

## Task states

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> ready
    ready --> in_progress
    in_progress --> in_review
    in_review --> done
    in_progress --> blocked_spec
    in_progress --> blocked_human
    blocked_spec --> ready
    blocked_human --> ready
    in_review --> blocked_human
    pending --> abandoned
    ready --> abandoned
    done --> [*]
    abandoned --> [*]
```

| State | Meaning | Owner of entry transition |
|---|---|---|
| `pending` | Exists, dependencies unmet | PM agent (creates issue) |
| `ready` | Dependencies met, boilerplate confirmed, prompt attached | PM agent (dependency recomputation) |
| `in_progress` | Component/QA agent actively working | Component agent or QA agent |
| `in_review` | PR open, awaiting review (for a task with no PR to watch: deliverable recorded, awaiting human review) | Component agent or QA agent |
| `blocked_spec` | Spec-level issue raised; escalated to specs/generator | Component agent or QA agent |
| `blocked_human` | Spinning detected or autonomy requires intervention | Component agent, QA agent, or polling loop |
| `done` | PR merged, or the human accepted a task with no PR to watch | Merge watcher (GitHub Action); the human for a task with no PR to watch (see below) |
| `abandoned` | Task killed | Human or PM agent |

Task state is encoded as the GitHub issue's open/closed flag plus one `state:*` label from `shared/schemas/labels.md`. Slug mapping: `blocked_spec` → `state:blocked-spec`, `blocked_human` → `state:blocked-human` (GitHub labels do not allow underscores).

## Transition ownership, explicitly

Per architecture §6.3, the following are the only agents authorized to move a feature or task into the listed state. "Owner of entry transition" means the role that writes the new state; no other role may do so.

- **Specs agent:** `drafting → validating`, `validating → planning`.
- **PM agent:** `planning → plan_review`, `generating → in_progress`, every `pending → ready` (via dependency recomputation), and `in_progress → done` on the feature when the last task reaches `done`.
- **Component agent:** `ready → in_progress`, `in_progress → in_review`, `in_progress → blocked_spec`, `in_progress → blocked_human`, `in_review → blocked_human`.
- **QA agent:** same transitions as the component agent, scoped to its own task types (`qa_authoring`, `qa_execution`, `qa_curation`).
- **Merge watcher** (GitHub Action, not an agent): `in_review → done`, gated on all branch-protection checks passing, for a task whose deliverable PR merges on a repo the watcher watches.
- **Polling loop** (also not an agent): may transition a task to `blocked_human` when spinning-detection thresholds trip (see architecture §6.4).
- **Human:** `plan_review → generating` (approval gate), every task-level `blocked_* → ready` unblock, every feature-level `blocked → in_progress` unblock, every `* → abandoned` on a live feature or task, and `in_review → done` on a task with no PR to watch (see "Closing a task with no PR to watch" below).
- **Any agent:** may transition a feature from `in_progress → blocked` on a feature-level escalation (architecture §6.1 table). Task-level `blocked_*` transitions are scoped to the role table above.

### Closing a task with no PR to watch

The merge watcher closes a task when a PR naming the task merges on a repo it watches. Some tasks never produce such a merge, so the merge watcher never moves them to `done`:

- **`qa_execution`.** The deliverable is the event set in the orchestration repo (`qa_execution_completed` or `qa_execution_failed`, plus any regression inbox files). There is no PR.
- **`qa_curation` on the empty-curation branch** (qa-curation skill §Step 7). No branch, no PR.
- **A task whose deliverable PR lands on a repo no merge watcher watches.** For example, a specs-repo PR for a `qa_authoring` task, a non-empty `qa_curation` task or a documentation close-out, tracked on a component-repo task issue. The PR merges, but nothing records it against the task.

For these tasks the **human** owns `in_review → done`. The human reviews the deliverable, rotates the task issue's label `state:in-review → state:done`, closes the issue as completed, and appends one event on the task's correlation ID to `events/<root_correlation_id>.jsonl`:

```json
{"timestamp": "2026-12-06T18:30:00Z", "correlation_id": "INIT-2026-0007/F03", "event_type": "task_completed", "source": "human", "source_version": "n/a", "payload": {"to_state": "done", "issue": "acme/api-sample#211", "note": "qa_execution passed every test in the plan; accepted."}}
```

- `payload.to_state` — required, `"done"`. It marks the event as the `in_review → done` closure, as distinct from the `task_completed` the component or QA agent emits when it moves the task to `in_review`.
- `payload.issue` — required. The task issue as `<owner>/<repo>#<N>`, the form the merge watcher records.
- `payload.note` — optional prose: what was reviewed and accepted.
- `payload.pr_url` and `payload.merge_commit_sha` — required when the deliverable is a PR merged on a repo no merge watcher watches: the PR's URL and its 40-character merge commit SHA, as the merge watcher would have recorded them.
- `payload.close` — set when the closure overrides the loop: the task's loop closed `not_met`, never closed, or the task is closed with known failures. `{"source": "human"}` (`"pm"` when the PM agent records it), plus `verdict`, `judged` and `judge_disabled` as the feature folder records them, each left out when the folder does not say. `payload.note` then says who accepted it and why. A closure that overrides nothing carries no `close`. The merge watcher sets the same field with `source: "loop"` on a merge, from the feature folder at the merge commit. `specfuse pm status` marks a task that is `done` with a `verdict` other than `met`, with `judge_disabled: true`, or with `source` `human` or `pm`, and the PM agent records the accepting decision or opens the follow-up in the same change.

**One exception, opted into by the operator (#254).** With `qa_execution_close: auto-on-pass` in `project/autonomy.yml` (project-wide or for one initiative), the poller, acting as the PM agent, closes a `qa_execution` task in `in_review` when its latest run recorded in the event log is a `qa_execution_completed` and no regression is open (`qa_regression_filed` without its `qa_regression_resolved`). It writes the same label, issue close and event, with `source: pm` and a `payload.note` naming the event it relied on and the dial. This is a predicate over recorded events, not an agent's judgment: a failed run, or a pass while a regression is open, stays the human's. With the dial at its default, `human`, nothing changes.

The PM agent may perform this closure (label, issue close, event) **only on the human's explicit instruction for that task**. It then emits the same event with `source: pm` and states the instruction in `payload.note`. The transition stays the human's: no agent decides on its own that such a task is done, and the component and QA agents never close their own tasks. Once the task is `done`, dependency recomputation proceeds exactly as after a merge. `shared/schemas/events/task_completed.schema.json` validates these fields.

### Centralized dependency recomputation

Dependency recomputation is centralized in the PM agent. When any task enters `done`, the PM agent re-evaluates every `pending` task in that feature and flips the newly-unblocked ones to `ready`. Component and QA agents emit a structured `task_completed` event; they do not decide what to unblock. Distributed unblock logic would race, produce duplicate issue creation, and make the dependency graph unauditable (architecture §6.3).

### Spinning detection

The polling loop may auto-transition a task to `blocked_human` on any of:

- Three consecutive failed verification cycles.
- Wall-clock time exceeded (threshold TBD; start conservative).
- Token budget exceeded (threshold TBD; tied to rate-limit protection).

QA-execution failures follow the same rule scoped per implementation task: a first failure opens a structured regression issue and flips the implementation task back to a regression state; a repeat failure after an attempted fix escalates to human. See architecture §6.4.

## Using this vocabulary

Emit state names exactly as spelled above. `in_progress` has an underscore; the GitHub label slug `state:in-progress` uses a hyphen because GitHub labels require it — the mapping is mechanical and one-to-one, and agents should not invent alternate spellings.

Before writing a state transition, check that your role owns the entry transition for the target state. If it does not, you are about to violate the ownership rule; stop and raise an escalation rather than transitioning anyway.
