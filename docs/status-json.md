# `specfuse pm status --json`

Where each initiative stands, for coordinators (the hub's Needs-you panel, a flow
line, a script). The command is **read only**: it writes nothing, makes no
network call unless `--github` is passed, and runs no project command unless
`--check-resources` is passed.

```
specfuse pm status [--json | --feature-table] [--initiative ID] [--all] [--github]
                   [--check-resources] [--state-root PATH] [--repos-root PATH]
```

| Flag | Effect |
|---|---|
| `--json` | Print the contract below instead of the human view. |
| `--initiative ID` | Only that initiative, whatever its state. Exit 2 if `features/ID.md` does not exist. |
| `--all` | Include `done` and `abandoned` initiatives (default: open ones only). |
| `--github` | Also read each feature's live `state:*` label and issue from GitHub, evaluate the step's external blockers (`blockers[]`), and read the checks of each regen entry's pull request (`features[].regen`, #228). |
| `--feature-table` | Print each initiative's generated feature-states table (markdown) instead; see below. |
| `--check-resources` | Also run the `check` command of each resource in `project/resources.yml`, to report holders the orchestrator did not start (`resources[].external`). Off by default: these are project shell commands, run with a short timeout each. |
| `--state-root PATH` | The orchestration repo. Default: `$SPECFUSE_ORCH_STATE`, else the nearest ancestor of the working directory holding `project/` and `features/`. |
| `--repos-root PATH` | Parent of the component checkouts, used to find worktrees. Default: the state root's parent. |

## Sources

Nothing here is kept by hand for this command. Each field is read from:

- the registry `features/INIT-YYYY-NNNN.md` (front matter and its first `# ` heading);
- the event log `events/INIT-YYYY-NNNN.jsonl`;
- the decision log `features/INIT-YYYY-NNNN-decisions/D-NNN.json`;
- the inbox `inbox/human-escalation/*.md` (answered escalations move to `processed/` and are not listed);
- `git worktree list` of each component checkout, for feature locations
  ([`feature-locations.md`](feature-locations.md));
- the loop's `FOLLOW-UPS.md` in a component checkout, only for a feature that is done without
  a met close (`close_review.gaps`);
- the live resource claims under `.specfuse-run/claims/` and `project/resources.yml`, for
  running features and the resources they hold ([`execution-resources.md`](execution-resources.md));
  the resources' check commands only with `--check-resources`;
- GitHub, only with `--github`.

## Stability

`schema_version` is `1`. Within version 1 the only changes are **additions**: a new
field may appear, and readers must ignore fields they do not know. Removing or renaming a
field, or changing its meaning or type, bumps `schema_version`. Fields marked
*informational* describe the run, not the orchestrator's state, and may change format.

## Downstream goal and status panels

A coordinator that shows where an initiative stands (a goal file in a hub repo, a status
panel, a dashboard) derives it from this command's output or from the registry it reads,
and never keeps a hand-copied version: `next_step` (summary, owner, blocking on,
`needs_human`), `state`, the features' labels and `amended_by`, and the decision counts all
come from here. A copy kept by hand needs its own pull request on every status change and
drifts from the registry; regenerate the panel from `specfuse pm status --json` instead (on
a schedule, or in the PM's status change, `specfuse pm update`, see
[`pm-update.md`](pm-update.md)). Where the two disagree, the registry wins. Link a decision
by id (`D-014`) or to the committed page `features/INIT-YYYY-NNNN-decisions.html`; never
restate it.

## Fields

`[]` marks a list element. A value that may be `null` says so.

| Field | Type | Stability | Meaning |
|---|---|---|---|
| `schema_version` | integer | stable | Contract version, `1`. |
| `generated_at` | string | informational | UTC time of the run, `YYYY-MM-DDTHH:MM:SSZ`. |
| `state_root` | string | informational | Absolute path of the orchestration repo read. |
| `github` | boolean | stable | Whether `--github` was passed (whether labels may come from GitHub). |
| `initiatives` | list | stable | One entry per initiative shown, ordered by id. |
| `initiatives[].id` | string | stable | `INIT-YYYY-NNNN`. |
| `initiatives[].title` | string or null | stable | The registry's first `# ` heading. |
| `initiatives[].registry` | string | stable | Registry path relative to the state root. |
| `initiatives[].state` | string | stable | Registry `state` (`drafting` … `abandoned`, see `feature-frontmatter.schema.json`). |
| `initiatives[].state_since` | string or null | stable | Timestamp of the latest `feature_state_changed` event into `state`; null when the log has none. |
| `initiatives[].next_step` | object or null | stable | The registry's `next_step` verbatim (fields below); null when the state has none. |
| `initiatives[].next_step.summary` | string | stable | The next concrete action, prose. |
| `initiatives[].next_step.owner` | string | stable | Who acts: `human`, `pm-agent`, `component-loop`, `runner`, … |
| `initiatives[].next_step.owner_repo` | string | stable | `owner/repo`, when the owner is repo-scoped. Absent otherwise. |
| `initiatives[].next_step.blocking_on` | string | stable | Prose trigger that would change the step. Absent when nothing external. |
| `initiatives[].next_step.updated` | string | stable | `YYYY-MM-DD` the step was last written. |
| `initiatives[].next_step.blocked_by` | list | stable | What outside the initiative graph the step waits for, typed (#206). Absent when nothing. `blocking_on` is its prose summary. Evaluated in `blockers` below. |
| `initiatives[].next_step.blocked_by[].ref` | string | stable | `owner/repo#N` for an issue or pull request; `owner/repo@<version or glob>` for a release. |
| `initiatives[].next_step.blocked_by[].kind` | string | stable | `issue`, `pr` or `release`. |
| `initiatives[].next_step.blocked_by[].until` | string | stable | When it clears: `closed` (issue; or pr, merged or not), `merged` (pr), `published` (release). |
| `initiatives[].next_step.blocked_by[].note` | string | stable | Why the step waits for it. Absent when none. |
| `initiatives[].next_step.blocked_by[].feature` | string | stable | The graph entry the blocker is reported against (`FNN`), such as the regen entry a generator issue holds (#228). Absent when none. |
| `initiatives[].next_step.needs_human` | list | stable | What a person owes, structured. Absent when nothing. **Read this, not the prose.** An item that carries an `answer` (same shape as in `needs_human_answered`) is answered and no longer owed; `specfuse pm answer` moves such items out of this list. |
| `initiatives[].next_step.needs_human[].id` | string | stable | Stable kebab-case id of the item, when it has one. Absent otherwise (`specfuse pm answer` assigns one when it records the answer). |
| `initiatives[].next_step.needs_human[].what` | string | stable | The action or decision owed. |
| `initiatives[].next_step.needs_human[].do` | string | stable | Command or skill call to do it. Absent when there is no single command. |
| `initiatives[].next_step.needs_human[].level` | string | stable | `stops`: work cannot go on. `call`: a decision is owed, work can go on. |
| `initiatives[].next_step.needs_human[].since` | string | stable | ISO-8601 date-time the item has been owed since. |
| `initiatives[].history` | object | stable | The registry's root `history` block: what already happened that outlives `next_step`, which is removed at `done` and `abandoned`. `null` when the registry has none. Registries written by 0.15.0 may still hold these two lists under `next_step`; the next write by the poller or `specfuse pm answer` moves them here. |
| `initiatives[].history.blocked_by_cleared` | list | stable | History: `blocked_by` entries that have cleared (#206). Absent when none. Same fields as `blocked_by[]`, plus the two below. |
| `initiatives[].history.blocked_by_cleared[].ref` | string | stable | As `blocked_by[].ref`. |
| `initiatives[].history.blocked_by_cleared[].kind` | string | stable | As `blocked_by[].kind`. |
| `initiatives[].history.blocked_by_cleared[].until` | string | stable | As `blocked_by[].until`. |
| `initiatives[].history.blocked_by_cleared[].note` | string | stable | As `blocked_by[].note`. Absent when none. |
| `initiatives[].history.blocked_by_cleared[].cleared_at` | string | stable | ISO-8601 date-time the poller saw it cleared. |
| `initiatives[].history.blocked_by_cleared[].evidence` | string | stable | What showed it cleared (`closed …`, `merged …`, `release v0.32.0 published …`, `tag v0.32.0`). Absent when not recorded. |
| `initiatives[].history.needs_human_answered` | list | stable | History: answered `needs_human` items, with the person's reply verbatim (#212). Absent when none. Nothing here is owed. |
| `initiatives[].history.needs_human_answered[].id` | string | stable | Stable id; the answer's reference is `<initiative id>#needs_human/<id>`. |
| `initiatives[].history.needs_human_answered[].what` | string | stable | As `needs_human[].what`. |
| `initiatives[].history.needs_human_answered[].do` | string | stable | As `needs_human[].do`. Absent when there was no single command. |
| `initiatives[].history.needs_human_answered[].level` | string | stable | As `needs_human[].level`. |
| `initiatives[].history.needs_human_answered[].since` | string | stable | As `needs_human[].since`. |
| `initiatives[].history.needs_human_answered[].answer` | object | stable | The reply. |
| `initiatives[].history.needs_human_answered[].answer.text` | string | stable | Exactly what the person wrote, byte for byte. Copy it; never paraphrase it. |
| `initiatives[].history.needs_human_answered[].answer.at` | string | stable | ISO-8601 date-time the person gave it. |
| `initiatives[].history.needs_human_answered[].answer.via` | string | stable | Where: `chat`, `issue-comment`, `pr-review` or `pr-comment`. |
| `initiatives[].history.standing_authorizations` | list | stable | The human's standing instructions, recorded verbatim by `specfuse pm answer standing` (#212). Absent when none. Revoked ones stay listed. |
| `initiatives[].history.standing_authorizations[].id` | string | stable | Stable id; the reference is `<initiative id>#standing/<id>`. |
| `initiatives[].history.standing_authorizations[].text` | string | stable | The instruction exactly as the person gave it, byte for byte. |
| `initiatives[].history.standing_authorizations[].at` | string | stable | ISO-8601 date-time the person gave it. |
| `initiatives[].history.standing_authorizations[].via` | string | stable | Where: `chat`, `issue-comment`, `pr-review` or `pr-comment`. |
| `initiatives[].history.standing_authorizations[].scope` | list | stable | What it covers. One value exists, `re-arm-non-code-failure`: re-arming a work unit after a failure that is not the code's fault. Waivers, judge-disable and human-step evidence are never a scope. |
| `initiatives[].history.standing_authorizations[].revoked_at` | string | stable | ISO-8601 date-time the person withdrew it (`specfuse pm answer revoke`). Absent while it is active. |
| `initiatives[].history.standing_authorizations[].revoked_text` | string | stable | The withdrawal, verbatim. Absent while it is active. |
| `initiatives[].blockers` | list | stable | The step's `blocked_by` entries, in order, with their state (#206). Empty when none. |
| `initiatives[].blockers[].ref` | string | stable | As `next_step.blocked_by[].ref`. |
| `initiatives[].blockers[].kind` | string | stable | As `next_step.blocked_by[].kind`. |
| `initiatives[].blockers[].until` | string | stable | As `next_step.blocked_by[].until`. |
| `initiatives[].blockers[].note` | string or null | stable | As `next_step.blocked_by[].note`; null when none. |
| `initiatives[].blockers[].feature` | string or null | stable | As `next_step.blocked_by[].feature`: the graph entry the blocker is reported against, such as the regen entry a generator issue holds (#228); null when none. |
| `initiatives[].blockers[].status` | string | stable | `unchecked` (no `--github`), `open`, `cleared`, or `error` (GitHub could not tell; see `detail`). |
| `initiatives[].blockers[].detail` | string or null | stable | What GitHub showed (`closed …`, `pull request open`, `no published release or tag matches …`) or the error; null when unchecked. |
| `initiatives[].features` | list | stable | One entry per `feature_graph` entry, in registry order. |
| `initiatives[].features[].id` | string | stable | `FNN`. The feature's correlation id is `<initiative id>/<id>`. |
| `initiatives[].features[].type` | string | stable | `implementation`, `qa_authoring`, `qa_execution`, … |
| `initiatives[].features[].assigned_repo` | string | stable | Component repo, `owner/repo`. |
| `initiatives[].features[].depends_on` | list of strings | stable | Feature ids this one waits for. |
| `initiatives[].features[].issue` | string or null | stable | The feature issue, `owner/repo#N`, from the latest event naming it (or GitHub with `--github`). |
| `initiatives[].features[].label` | object or null | stable | The feature's last known `state:*` label; null when nothing records one. |
| `initiatives[].features[].label.state` | string | stable | `state:pending`, `state:ready`, `state:in-progress`, `state:in-review`, `state:blocked-spec`, `state:blocked-human`, `state:done`, `state:abandoned`. |
| `initiatives[].features[].label.since` | string or null | stable | Timestamp of the event that recorded it; null when only GitHub knows it and no event agrees. |
| `initiatives[].features[].label.source` | string | stable | `events` (the event log: `feature_label_changed`, else the label implied by `task_*` events) or `github` (live, `--github`). |
| `initiatives[].features[].blocked` | object or null | stable | While the label is `state:blocked-*`: the feature's last `task_blocked`, `{reason, at, detail}`, unless a later labelled event moved it on. `reason: environment` is a QA run the environment stopped (#303): tried, not never tried. Null otherwise. |
| `initiatives[].features[].close` | object or null | stable | The loop's close verdict behind the feature's completion (#229): `payload.close` of its latest `task_completed` that means done (the merge watcher's, or a closure recorded by hand). Null when that event carries none, which says nothing either way. See [Done without a met close](#done-without-a-met-close). |
| `initiatives[].features[].close.verdict` | string or null | stable | The verdict that stands on the terminal close: `met` or `not_met` (an older loop's hedged value, such as `met_locally`, is carried as written and read as not met). Null when the event gives none. |
| `initiatives[].features[].close.judged` | boolean or null | stable | Whether a separate judge session returned a verdict on that close. Null when the event does not say. |
| `initiatives[].features[].close.judge_disabled` | boolean or null | stable | Whether the feature's `PLAN.md` sets `judge_disabled: true`. Null when the event does not say. |
| `initiatives[].features[].close.source` | string | stable | `loop` (read by the merge watcher from the feature folder at the merge commit), `human` or `pm` (stated on a closure recorded by hand: a human override). |
| `initiatives[].features[].close_review` | object or null | stable | Set when the feature is `state:done` and its close is not a clean one: someone has to have accepted it, or a follow-up has to exist. Null otherwise, including when `close` is null. |
| `initiatives[].features[].close_review.reasons` | list of strings | stable | Why, one or more of: `verdict_not_met` (`close.verdict` is not `met`), `judge_disabled` (`close.judge_disabled` is true), `human_override` (`close.source` is `human` or `pm`). |
| `initiatives[].features[].close_review.gaps` | list or null | stable | The entries of the feature's `FOLLOW-UPS.md` (what its close left open), read from its own worktree when that exists, else from the component repo's main checkout. Empty when the folder has no such file; null when no checkout on this machine holds the feature folder. As current as that checkout: whether a tracked issue has since closed is not checked. |
| `initiatives[].features[].close_review.gaps[].title` | string | stable | The entry's `### ` heading. |
| `initiatives[].features[].close_review.gaps[].tracked_as` | string or null | stable | The issue the loop filed for it (`**Tracked as #N.**`), `owner/repo#N`; null when it was never filed. |
| `initiatives[].features[].location` | object or null | stable | Where the feature's loop runs; null when it has not been dispatched. |
| `initiatives[].features[].location.repo` | string | stable | Component repo, `owner/repo`. |
| `initiatives[].features[].location.worktree` | string | stable | Absolute path of the git worktree. |
| `initiatives[].features[].location.branch` | string | stable | The feature branch, `feat/INIT-YYYY-NNNN-FNN-<slug>`. |
| `initiatives[].features[].location.source` | string | stable | `event` (`feature_dispatched`) or `git_worktree` (found in `git worktree list`). |
| `initiatives[].features[].location.exists` | boolean | stable | Whether the worktree exists on this machine now. |
| `initiatives[].features[].amended_by` | list of strings | stable | Ids of the current decisions (valid, not superseded) whose `amends` names this feature, oldest first: the feature's brief in the plan no longer says all that was decided. Empty when none. Their text: `specfuse pm decisions amending --initiative ID --feature FNN` ([`decision-log.md`](decision-log.md)). |
| `initiatives[].features[].resources` | list | stable | The shared execution resources the registry entry declares (`resources:`); empty when none. A running feature holds them. |
| `initiatives[].features[].resources[].name` | string | stable | Resource name, as in `project/resources.yml`. |
| `initiatives[].features[].resources[].mode` | string | stable | `exclusive` or `shared`. |
| `initiatives[].features[].running` | object or null | stable | The driver running the feature's loop (or QA session) now, from its live resource claim; null when none runs it. |
| `initiatives[].features[].running.pid` | integer | stable | Process id of the driver (`specfuse runner`, the QA dispatcher). |
| `initiatives[].features[].running.host` | string | stable | Host the driver runs on. |
| `initiatives[].features[].running.since` | string | stable | When the run started, `YYYY-MM-DDTHH:MM:SSZ`. |
| `initiatives[].features[].regen` | object or null | stable | Set when the entry is a regeneration planned as its own graph entry (`regen:` on the registry entry, #228); null for any other feature. See [`regeneration-gate.md`](regeneration-gate.md). |
| `initiatives[].features[].regen.groups` | list of strings | stable | The generated groups it regenerates. |
| `initiatives[].features[].regen.specs_ref` | string or null | stable | The specs commit they are generated from. |
| `initiatives[].features[].regen.generator_version` | string or null | stable | The generator pin; null when the entry names none. |
| `initiatives[].features[].regen.pr` | string or null | stable | The regeneration pull request, `owner/repo#N`; null when the entry names none yet. |
| `initiatives[].features[].regen.owner` | string or null | stable | Who owns the generator hand-off; null when the entry does not say. |
| `initiatives[].features[].regen.acceptance` | string or null | stable | Which gates must be green on the regen branch. |
| `initiatives[].features[].regen.status` | string | stable | `unchecked` (no `--github`, or the entry names no pull request), `green` (no check failed or is running), `pending` (a check is running, or none has reported), `failing` (a check failed, or the pull request was closed without merging), or `error` (GitHub could not tell; see `detail`). |
| `initiatives[].features[].regen.merged` | boolean or null | stable | Whether the pull request is merged; null when unchecked or unknown. The entry is done when its issue is, or when this is true and `status` is `green`. |
| `initiatives[].features[].regen.detail` | string or null | stable | What GitHub showed (the failed or running checks, the head branch, when it merged) or the error; null when unchecked offline. |
| `initiatives[].features[].regen.blocked_by` | list of strings | stable | The `ref` of each `next_step.blocked_by` entry whose `feature` is this entry: the generator issue a failed regeneration is reported against. Empty when none. |
| `initiatives[].features[].needs_regen` | list of strings | stable | The regenerated groups the feature's code needs (`needs_regen:` on the registry entry, #228); it waits for the regen entry of its repo that regenerates them. Empty when none. |
| `initiatives[].decisions` | object or null | stable | The initiative's decision log in counts ([`decision-log.md`](decision-log.md)); null when it has none. The page is committed next to the log, `features/INIT-YYYY-NNNN-decisions.html` (`specfuse pm decisions render`). |
| `initiatives[].decisions.log` | string | stable | The log folder, relative to the state root (`features/INIT-YYYY-NNNN-decisions`). |
| `initiatives[].decisions.total` | integer | stable | Decision files in the log, superseded and invalid ones included. |
| `initiatives[].decisions.current` | integer | stable | Valid decisions not superseded. |
| `initiatives[].decisions.agent_taken` | integer | stable | Current decisions no human saw (`basis` other than `human-answer`): the ones to review. |
| `initiatives[].decisions.low_confidence` | integer | stable | Current agent-taken decisions with `confidence: low`. |
| `initiatives[].decisions.under_review` | integer | stable | Current decisions with an open review. |
| `initiatives[].decisions.invalid` | integer | stable | Files that fail `specfuse pm decisions check`; not counted above. |
| `initiatives[].limits` | object | stable | The initiative's agent spend against `project/limits.yml`, and any stop ([`limits.md`](limits.md), #249). |
| `initiatives[].limits.cost_usd` | number | stable | Agent spend recorded in the loop folders of its implementation features (attempts and terminal judge), in USD. QA sessions are not counted. |
| `initiatives[].limits.agent_hours` | number | stable | Agent time summed over those attempts, in hours (not time since approval). |
| `initiatives[].limits.max_cost_usd` | number or null | stable | The limit that applies to this initiative; null when none. |
| `initiatives[].limits.max_agent_hours` | number or null | stable | Same, for agent time. |
| `initiatives[].limits.over` | list | stable | One line per limit reached, naming the limit and the measured value; empty when none. While it is not empty the runner and the QA dispatcher start nothing more for the initiative. |
| `initiatives[].limits.stopped` | object or null | stable | The `specfuse pm stop` record that covers the initiative (its own, else the one for every initiative): `{initiative, reason, by, at}`, `initiative` null for a stop on every initiative. Null when none. |
| `initiatives[].escalations` | list | stable | The unanswered escalations of this initiative (same shape as `escalations[]`). |
| `escalations` | list | stable | Every unanswered escalation in `inbox/human-escalation/`, whatever its initiative. |
| `escalations[].file` | string | stable | Inbox file, relative to the state root. |
| `escalations[].correlation_id` | string or null | stable | From the file's `## Correlation ID` section. |
| `escalations[].reason` | string or null | stable | From the file's `## Reason` section (`spec_level_blocker`, …). |
| `escalations[].since` | string or null | stable | Timestamp of the `human_escalation` event naming the file; null when none does. |
| `resources_checked` | boolean | stable | Whether `--check-resources` was passed (whether `resources[].external` was read). |
| `resources` | list | stable | Every resource declared in `project/resources.yml`, held by a running feature of any initiative, or needed by a feature shown; ordered by name. |
| `resources[].name` | string | stable | Resource name. |
| `resources[].description` | string or null | stable | Its description in `project/resources.yml`; null when it is not declared there. |
| `resources[].declared` | boolean | stable | Whether `project/resources.yml` declares it. |
| `resources[].held_by` | list | stable | The running features holding it now, from any initiative of this orchestration repo. |
| `resources[].held_by[].feature` | string | stable | The holder's correlation id, `INIT-YYYY-NNNN/FNN`. |
| `resources[].held_by[].mode` | string | stable | `exclusive` or `shared`. |
| `resources[].external` | object or null | stable | What the resource's check command reported; null without `--check-resources` or when it has no check command. |
| `resources[].external.holder` | string or null | stable | The holder it printed; null when the resource is free or the check failed. |
| `resources[].external.error` | string or null | stable | Why the check failed (non-zero exit, timeout); null when it ran. A failed check is unknown, not held. |

## Done without a met close

A feature can reach `state:done` without the loop having closed it `met`: its pull request
merged over a `not_met` close, its judge was disabled, or a person closed it by hand over the
loop. The event log tells these from clean closes (#229). The `task_completed` that makes a
feature done may carry `payload.close` = `{verdict, judged, judge_disabled, source}`
(`shared/schemas/events/task_completed.schema.json`):

- the merge watcher fills it from the feature's loop folder at the merge commit
  (`source: loop`), and leaves it out when the folder records no verdict
  ([`shared/ci/README.md`](../shared/ci/README.md));
- a person, or the PM on the person's instruction, sets it on a closure recorded by hand that
  overrides the loop (`source: human` or `pm`).

`features[].close` repeats it. `features[].close_review` is set when the feature is done and
any of these holds: the verdict is not `met`, the judge was disabled, the source is `human` or
`pm`. A close no judge ran on is not marked for that alone: under `review` and `supervised`
autonomy the person arming the gates is the reviewer. The mark is a fact about how the feature
closed and stays; it is not cleared by the decision or follow-up that answers it.

The human view prints, under the feature's line:

```
  F03 implementation   state:done           deps=F01
      done without a met close (verdict not_met): record who accepted it and why, or open the follow-up
      gap: A request with no IBAN is accepted (tracked as acme/Backend#2018)
      gap: T02#1 (not filed)
```

and the generated feature-states table shows `done (close: not_met)` in `State`. The PM answers
each such feature with a decision or a follow-up in the same change (`agents/pm/CLAUDE.md`).
A completion recorded before the watcher carried the verdict, or by a watcher that found none, has no `close` and
is not marked.

## External blockers

`next_step.blocked_by` (#206) names what the step waits for outside the initiative's own
features. Offline, `blockers[]` lists the entries with `status: unchecked`. With `--github`
each one is evaluated through `gh`:

- `issue`: `gh issue view` — cleared once the issue is closed;
- `pr`: `gh pr view` — cleared once merged (`until: merged`), or once closed either way
  (`until: closed`);
- `release`: `gh api repos/{owner}/{repo}/releases`, then the repo's git tags — cleared once a
  published release (not a draft, not a prerelease) or a tag matches the pattern. The pattern
  is a shell glob (`0.32.*`, `1.4.[0-9]`, or an exact version) matched against the tag with or
  without a leading `v`; a tag with a prerelease suffix (`0.32.0-rc1`) matches only a pattern
  that has a `-` itself.

The poller runs the same evaluation on every pass. Once **every** entry has cleared, it
rewrites the step: `owner: pm-agent` (`owner_repo` and `blocking_on` dropped), a summary
starting `Blockers cleared (…); PM to pick up:`, the entries moved to the registry's root `history.blocked_by_cleared`
with `cleared_at` and `evidence`, and a `needs_human` item `{id: blockers-cleared, level: stops}`
asking for a PM session. That item is the notice: it shows here as "needs you", in the hub's
Needs-you panel, and turns the initiative `blocked` in Herdr. The PM removes it when it
picks the step up. When any entry cannot be evaluated, or the rewrite would not validate,
the registry is left unchanged and the next pass tries again.

## Feature-states table in the registry

A registry's table of feature issues and their states is generated, never kept by
hand. To opt in, put the markers where the table belongs in `features/INIT-*.md`:

```markdown
<!-- specfuse:feature-states:begin -->
<!-- specfuse:feature-states:end -->
```

After every pass, the poller (`specfuse poller`, and so `specfuse runner`)
regenerates everything between the markers from the same data as this command,
with the labels it just read from GitHub:

| Feature | Type | Repo | Issue | State | Since | Depends on |
|---|---|---|---|---|---|---|
| F01 | implementation | acme/api | acme/api#12 | in-progress | 2026-12-12 | - |

`State` is the `state:*` label without its prefix, followed by `(close: …)` for a feature done
without a met close (above); `Since` is the date of the event
that recorded it (`-` when only GitHub knows it). Edits inside the markers are
overwritten; text outside them is never touched; a registry without markers is left
alone. `specfuse pm status --feature-table` prints the tables without writing,
for `/roadmap-sync` or a reader.

## Exit codes

`0` printed; `2` no orchestration repo found, or `--initiative` names no registry.
