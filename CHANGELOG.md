# Changelog

Consumer-visible changes to this project, newest first.

<!--
How entries get here. Two collection points, because bugs have no close
ceremony:

  - a feature's close appends its "Consumer-visible contract changes"
    enumeration (close-discipline.md §3) to Unreleased, one entry per change;
  - `fix-bug` appends one line carrying the issue number before opening its PR.

Every entry carries a `FEAT-YYYY-NNNN` or `#<issue>` trace in trailing
parentheses, and sits under one of four class headings: Breaking, Added,
Changed, Fixed. An entry without a trace is a lint finding — a changelog line
nobody can trace back to the work that produced it is a line nobody can act on.

No backfill. This file starts empty on purpose. Reconstructing history from
commit subjects produces entries that read plausibly and describe the wrong
thing; the enumeration a close already wrote is the source, and work that
predates this file has none to lift.

Cutting a release stamps Unreleased with the version and freezes it. Appends
only ever go to Unreleased.
-->

## [Unreleased]

### Added

- `specfuse pm update`: one command for a PM status change. It rewrites the registry's `next_step` (summary, owner, owner repo, blocking on, `updated`) as text, leaving the rest of the frontmatter, its comments, `needs_human` and any other key untouched; appends a dated line to the plan's progress log (`## Progress log`, created when missing); copies decision files into the log and checks it; renders the decision page in place; validates the registry; and makes one commit, `chore(<INIT>): <summary>`. Nothing is written when a check fails; `--dry-run` and `--no-commit` are available. See `docs/pm-update.md` (#210)
- `specfuse pm decisions render --check` exits 1, naming the file, when the committed decision page differs from a fresh render or is missing while the log holds a decision (#210)
- `specfuse pm validate-changes`, and so the managed `specfuse-validate` workflow, checks every decision log a pull request touches: `decisions check` on the log and `render --check` on its page, so an invalid decision (such as a `decided_by` outside the enum) or a stale page fails the pull request. The workflow itself is unchanged apart from its comments (#210)
- Decisions can list the features whose brief they change, `amends: ["F03"]` (optional; `decision.schema.json` stays additive). `specfuse pm decisions check` verifies each is in the registry's `feature_graph` (#208)
- `specfuse pm decisions amending --initiative ID --feature FNN [--json]` lists the current decisions that amend a feature's brief, oldest first, with question, chosen option and rationale, to paste into a drafting or dispatch prompt; the QA dispatcher appends it to its prompt (#208)
- `specfuse pm status` marks each feature whose brief a current decision amends ("brief amended by D-012, D-013"); the JSON contract gains `initiatives[].features[].amended_by` (additive, `schema_version` stays 1). The decision page shows `amends` and lists such a decision under the amended feature too (#208)
- `specfuse pm readiness --stage pick|plan`: whether an initiative can be delivered smoothly, before it is picked and when its plan is approved. It rates toolchain (open generator issues and changelog Breaking or Known-issues entries in the areas the initiative needs, the generator pin against the latest release), concurrent work (active loop-roadmap features, open regeneration PRs, other initiatives on the same repos), upstream blockers (issues with the blocking label, the registry's `next_step.blocked_by`), resources (not assessed yet), human load (human-only steps clustered at the end of the plan) and spec readiness (open spec issues, the handoff manifest) green, amber, red or not-assessed, with evidence and links, then recommends `go`, `go-with-risks` or `wait`. Read only; offline unless `--github`, and a check it could not run is never green. `--json` is a documented contract (`docs/readiness.md`). `pm init` / `pm upgrade` seed `project/readiness.yml` when missing; it works partly filled in. The PM gains the `readiness-check` skill, run at intake (`receive-handoff`) and before plan approval (`plan-review`), which records a go-with-risks the human accepts as a decision (#213)
- `specfuse pm drift check --covered-by-open-prs` names, for each covered group, the covering PR (number, URL, head branch) and the `specsCommit` and `generatorVersion` of the PR's version of the group's stamp, read through `gh api` at the PR head, with whether that commit is at or after `--specs-ref` and whether the generator version matches (`covering_pr` in `--json`, additive). The PM's `task-decomposition` skill checks it before planning a regeneration and consumes an open PR that already covers what a feature needs, recording the choice as a decision (#207)

### Changed

- `specfuse pm decisions render` writes the page next to the log, `features/<INIT>-decisions.html`, to be committed with it, instead of a file in the temp directory; `--out PATH` and `--out -` still work. The first pull request that touches a decision log after upgrading must commit its page (`specfuse pm decisions render --initiative ID`), or `specfuse-validate` fails it (#210)
- The PM skills record status changes with `specfuse pm update` and commit the rendered decision page; `decision-log` (v1.1) also sets `supersedes` / `superseded_by` whenever a decision replaces another and `amends` when it changes a brief, and `task-decomposition` (v1.4), `issue-drafting` (v1.5) and `plan-review` (v1.3) include `decisions amending` with a feature's brief. `docs/status-json.md` says a downstream goal or status panel is derived from the registry, not hand-copied (#210, #208)

## [0.14.1] - 2026-12-22

### Fixed

- `specfuse pm handoff check` accepts a manifest whose correlation ID is a keyed feature ID (`FEAT-<KEY>-YYYY-NNNN`); it rejected every manifest from a specs repo with a project key, so `receive-handoff` could register nothing there. The contract template (version 3) and `receive-handoff` name both feature shapes (#201)
- The `deny-specs-edit` hook guards the specs repo that `project/specs-handoff-contract.md` names in its *Specs repo* row (recognised by its `origin` remote, or its directory name), whole, `product/test-plans/` excepted. It guarded only `<repo>/product/`, so a specs repo laid out by the authoring kit (`api/specs/`) was not protected at all. Until the row is filled in it keeps the `product/` rule, and `specfuse pm upgrade` warns that it does (#202)

## [0.14.0] - 2026-12-22

### Added

- `specfuse pm handoff check` honours an optional `Freshness inputs:` paragraph in the handoff contract: when filled in, only commits that touch a listed path (directory, file or glob) make a manifest stale. The contract template (template version 2) gains the paragraph; a contract without it keeps the exempt-path rule (#190)
- `specfuse pm drift check --specs-repo PATH [--specs-ref origin/main] --repo PATH [--repo PATH ...] [--input PATH ...] [--generator-version X] [--covered-by-open-prs] [--json]` reports, read only and over local clones, every generated group whose stamp (`specfuse-stamp.<Group>.json`, read from the component repo's `origin/main`, else `HEAD`) is behind the specs: the specs changed under the given generator inputs since its `specsCommit` (count and sample of the changed files), or its generator version differs from the pinned one. A `specsCommit` missing from the specs clone is `unknown`; with `--covered-by-open-prs`, a repo with an open PR changing a stamp is `covered` instead of behind. Exit 0, 1 when anything is behind or unknown, 2 on a usage error (#193)
- `specfuse pm init` and `pm upgrade` install a workflow in the orchestration repo, `.github/workflows/specfuse-validate.yml` (source `shared/ci/orchestration/`, never installed in component repos), that validates on every pull request the lines it adds to `events/<ID>.jsonl` (lines already on the base are not read, so older history never fails it) and the frontmatter of the registry files (`features/<INIT-|FEAT-ID>.md`, not `-plan.md` companions) it adds or modifies. It installs `specfuse-orchestrator` at the version in `shared/.substrate-version`, which `pm upgrade` now also stamps, falling back to the latest release. Upgrade replaces the file while it keeps its first line, `# specfuse:managed`; delete that line to keep local edits. The same check runs locally as `specfuse pm validate-changes --base <ref>` (#191)

### Changed

- The coordination-conventions template (template version 2) routes a hand-crafted task by the operation's pillar (`info.x-pillars`, or one implicit pillar), not by its `x-operation` category: the category decides only whether a task exists. A project with several backends can now say where each task goes (#189)

### Fixed

- The QA role, its skills and the plugin's `qa` agent name a test plan the same way: `/product/test-plans/` plus the plan's `feature_correlation_id` with `/` replaced by `-` (`INIT-2026-0001/F02` → `INIT-2026-0001-F02.md`, `INIT-2026-0001` → `INIT-2026-0001.md`, `FEAT-2026-0001` → `FEAT-2026-0001.md`). They had given three different names (`FEAT-YYYY-NNNN.md`, a nested `INIT-…/FNN.md`, one `<initiative-id>.md` per initiative), so `qa-execution` could not find the plan `qa-authoring` wrote (QA agent 1.6.7) (#192)
- The QA regression inbox artifact is named like a test plan, `<plan-file>-<test_id>.md` with `/` replaced by `-`, and `qa_regression_filed` accepts that name; it was a nested path for `INIT-…/FNN` features (#197)

## [0.13.1] - 2026-12-21

### Fixed

- `specfuse pm handoff check` accepts a manifest keyed by `INIT-YYYY-NNNN` (the dossier-only intake path, where the specs side mints first); 0.13.0 rejected every such manifest, at planning entry too. `receive-handoff` stops without minting on one (PM 1.7.3) (#186)
- The QA skill's cross-component example and its fixture `shared/schemas/examples/qa_execution_completed_manifest.json` no longer pair the key `api` with a random-looking 40-hex SHA, which gitleaks' `generic-api-key` rule reports as a credential in every orchestration repo that provisions `shared/skills/` (QA 1.6.6) (#186)

## [0.13.0] - 2026-12-21

### Added

- `specfuse pm handoff check --manifest PATH [--specs-repo PATH] [--branch NAME] [--json]` runs the specs handoff contract's consumer gates on a published manifest, read only: every section present, in order and not blank; a §1 `FEAT-` correlation ID matching the filename and a Source commit; no open spec-level blocker in §7; and freshness against the specs repo's default branch, using the contract's exempt paths. Exit 0, or 1 with findings. A project contract written before the template (no `Manifest heading:` lines) is completed from the packaged template, with a note. The PM (1.7.2) runs it in `receive-handoff` before minting and in `task-decomposition` at planning entry
- `specfuse pm init` seeds the two specs-seam contracts the `specfuse-authoring` kit's `/prepare-handoff` and `handoff-composer` read from the orchestration repo and stop without: `project/specs-handoff-contract.md` (the manifest's eleven sections and their headings, formats and empty markers, the live predicate, the freshness rule, HC-1 to HC-8) and `project/coordination-conventions.md` (§1 to §10, including §2 operation classification, §4 `spec_level_blocker`, §7 async classification and a definition of §10, direction of reference), plus `project/README.md`, from new templates in `shared/templates/` with `TODO(project):` markers for project decisions. `specfuse pm upgrade` creates any of the three that is missing and never overwrites one (`--dry-run` lists it as `would create:`), so an existing orchestration repo gets them by upgrading; the current templates land in `shared/templates/` to diff against. The onboarding agent (0.2.0) and `/onboard` gain the step that fills the markers in (#173)
- `specfuse runner` and `specfuse poller --interval N` show each initiative in Herdr as one line, `specfuse-pm:<INIT-ID>`, reported with OSC 7501 by the loop's rules (inside a Herdr terminal, one reporter per terminal, a view only that never fails a pass). The line is the initiative's state, not the last child's: `blocked` when a person owes something that stops work (a `level: stops` item in `next_step.needs_human`, an escalation in the inbox, `plan_review`, a decision under review, a blocked feature, or a feature whose loop stopped under the runner), `working` while a feature is in progress or the runner drives, `idle` when waiting on something external, `done` when the initiative is closed. The runner takes the terminal before it starts any loop, so the drivers it runs stay quiet and a blocked feature stays visible until the runner exits; it does not pass `SPECFUSE_HERDR_HOLD` to the drivers and holds at its own exit instead. One-shot commands report nothing. Documented in `docs/operator-pipeline-reference.md` (#175)

### Fixed

- `specfuse pm init` and `pm upgrade` no longer wire a `deny-specs-edit` hook whose script does not exist, which blocked every edit in the orchestration repo: the script now ships in the substrate as `shared/hooks/deny-specs-edit.py` (refuses writes under a sibling repo's `/product/` except `/product/test-plans/`), `pm init` provisions the substrate, the hook allows the call with a warning if the script is missing, and `pm upgrade` replaces the old hook entry, unless the repo has its own `scripts/hooks/deny-specs-edit.py`, which then keeps running beside the shipped one (#172)
- The orchestrator's role skills ship: the wheel build mirrors `agents/<role>/skills/` into the substrate, so `pm init` / `pm upgrade` provision `shared/skills/<role>/<skill>/SKILL.md` (previously an empty `shared/skills/`), and the plugin gains a `receive-handoff` skill that mints an `INIT-` from a published handoff manifest, writes `specs_source` / `specs_authored_by`, and starts the event log with `initiative_created` (#171, #174)
- The plugin's role definitions (`plugins/specfuse-orchestrator/agents/`) caught up with their roles: component, PM and QA now name the per-root event log `/events/<root>.jsonl` (the `INIT-` ID under an initiative); component knows the human closes a task whose PR merges on a repo no merge watcher watches; PM starts an initiative's log with `initiative_created` on receipt of a handoff manifest; QA keys execution idempotence on the stack manifest hash (the commit SHA without one), reports a work-unit-less QA feature under its bare feature ID, and binds harness scenarios to plan `test_id`s by exact tag. A test now fails when a role's version moves past its flattened copy (#183)

## [0.12.0] - 2026-12-20

### Added

- The PM keeps the decision log (PM agent 1.7.0, new skill `decision-log`): it starts the log at plan approval with the new `specfuse pm decisions init --initiative ID [--no-label] [--review-repo OWNER/REPO]`, which creates `features/<INIT>-decisions/` and ensures the `decision-review` label on the orchestration repo (new in `shared/schemas/labels.md`); records each qualifying decision in the same change that records it elsewhere; carries component agents' PLAN decisions over at gate review; and records every question the human asks about a decision as a review, whether asked in the session or filed as an issue. The poller holds an initiative's `in_progress → done` while one of its decisions is `under-review`, and says so; an initiative without a log is unaffected (#164)
- The decision log can be read without committing a generated file: `specfuse pm decisions render --initiative ID [--out PATH|-] [--review-repo OWNER/REPO]` writes a self-contained, offline HTML page to the temp directory (or `--out`), never into the orchestration repo. It lists the decisions no human saw first, least confident first, filters by confidence, who decided, feature and status, and leaves out (and counts) files that fail the check. **Ask about this** copies a request for the PM session or opens a prefilled `decision-review` issue in the orchestration repo, found from its `origin` remote. `specfuse pm status` gains an additive `initiatives[].decisions` block (`log`, `total`, `current`, `agent_taken`, `low_confidence`, `under_review`, `invalid`; null without a log), documented in `docs/status-json.md`, and a matching line in the text view (#164)
- An initiative can keep a decision log the human can review: every decision taken while it runs, one JSON file per decision at `features/<INIT>-decisions/D-NNN.json` next to the registry, with the question, every viable option and its pros and cons, the recommended and the chosen one, who decided (`decided_by`) and whether a human saw it (`basis`), the rationale, how reversible it is (`easy | costly | one-way`), a confidence for decisions no human saw, supersede links and the human's reviews. New schema `shared/schemas/decision.schema.json`. `specfuse pm decisions check [--initiative ID] [--json]` validates every file and the rules one file cannot express (id matches the file name, `recommended` and `chosen` name an option, supersede links point at each other, `under-review` exactly when a review is open) and exits 1 on a finding; `specfuse pm decisions next-id --initiative ID` prints the next free id. `docs/decision-log.md` defines the fields and what counts as a decision. Rendering the log and the PM's duties come next (#164)
- A registry's feature-states table can no longer drift from the labels: a registry opts in with `<!-- specfuse:feature-states:begin -->` / `<!-- specfuse:feature-states:end -->` markers, and after every pass the poller regenerates the block (Feature, Type, Repo, Issue, State, Since, Depends on) from the event log and the labels it just read from GitHub. Text outside the markers is untouched and a registry without them is left alone. `specfuse pm status --feature-table` prints the tables without writing. Documented in `docs/status-json.md` (#156)
- A coordinator can compute how long a feature spent in each state. A new event, `feature_label_changed` (`correlation_id: INIT-…/FNN`, payload `{feature, from, to, observed_via}`, `events/feature_label_changed.schema.json`), records each change of a feature issue's `state:*` label. The poller emits it for the labels it flips (`observed_via: poller_write`) and, at the start of each pass, for changes made elsewhere (the loop, the merge watcher, a person), read from the issue's GitHub timeline with GitHub's timestamp (`observed_via: github_timeline`); its first pass backfills each feature's history. A change is recorded once. Events are appended when seen, so readers sort by `timestamp`. `feature_state_changed` keeps its meaning (initiative transitions). `specfuse pm status` reads the latest one as the feature's label (#155)
- A coordinator can read where every initiative stands from one read-only, offline command: `specfuse pm status [--json] [--initiative ID] [--all] [--github]`. Per open initiative it reports the state and since when, `next_step` with `needs_human`, each feature with its dependencies, issue, last known `state:*` label (from the event log; live from GitHub only with `--github`) and where its loop runs, plus the unanswered escalations in `inbox/human-escalation/`. It writes nothing and makes no network call without `--github`. The `--json` output is a contract (`schema_version: 1`, additive changes only) documented field by field in `docs/status-json.md`, and a test fails if the doc and the output disagree (#153)
- A coordinator can find where a dispatched feature runs from the orchestration repo alone, offline and without globbing worktrees. The runner appends `feature_dispatched` to `events/<INIT>.jsonl` (`correlation_id: INIT-…/FNN`, payload `{repo, worktree, branch, feature_dir?}`, new `events/feature_dispatched.schema.json`) when it starts a feature's loop, and again only when the place changes. `specfuse.orchestrator.locate.feature_location()` resolves a feature's worktree from that event, then from `git worktree list` of the component checkout matched on `feat/INIT-…-FNN-`, which also finds hand-made worktrees and picks the copy on the feature's own branch. `docs/feature-locations.md` documents the runner's layout and states that `.runner/` is not an orchestrator layout. `event.schema.json` is re-vendored from core (specfuse/specfuse#274), which adds `feature_dispatched` and `feature_label_changed` (#154)
- A coordinator can read what a person owes an initiative without parsing prose: `next_step.needs_human` is an optional list of `{what, do, level, since}` on the registry (`feature-frontmatter.schema.json`). `what` names the action, `do` (optional) is the command or skill call, `level` is `stops` (work cannot go on) or `call` (a decision is owed, work can go on), and `since` is a quoted ISO-8601 date-time. The poller writes it on the human-owned `next_step` blocks it produces (`plan_review`: approve the plan with `/plan-approve`; `blocked`: resolve the human-escalation inbox file), and the `feature_state_changed` event's `next_step` snapshot carries it. `blocking_on` keeps its meaning. `validate-frontmatter` warns, without failing, when `owner: human` comes without `needs_human`; the warning becomes an error in a later release, once registries are backfilled (#152)

### Fixed

- The merge watcher no longer completes a feature when only one of its gates merges. Every PR from a feature's branches carries its ID, so merging gate 1 early (to let a dependent feature start) used to close the feature issue as `state:done` and record `task_completed` with gates still open. The watcher now checks out `.specfuse/features` at the merge commit and completes the feature only when the PLAN.md whose `feature_id` is the feature says `status: done`, and never when the PR is labelled `specfuse:partial`; a partial merge leaves the issue open and records nothing. A merged tree with no PLAN.md for the feature completes it on every merge, as before. Run `specfuse upgrade` in each component repo to take it (#163)
- Two merges landing within seconds no longer lose an event. Both merge-watcher runs append to the same `events/<INIT>.jsonl`; the second used to `git pull --rebase`, conflict on the file's last line and fail, leaving its `task_completed` undelivered until someone re-ran it. The log is append-only, so the watcher now resets to the fresh tip, appends its validated line again (skipping it if already there) and pushes, up to 5 times with a growing, jittered pause. Run `specfuse upgrade` in each component repo to take it (#162)
- A task with no PR for the merge watcher to see now has an owner for `in_review → done`: the human. That covers a `qa_execution` task (its deliverable is the event set), a `qa_curation` task on the empty-curation branch, and a task whose PR merges on a repo no merge watcher watches, such as a specs-repo PR tracked on a component-repo issue. Such a task used to sit in `in_review` with nobody allowed to close it, so its dependents and the initiative close waited forever. `shared/rules/state-vocabulary.md` §"Closing a task with no PR to watch" and architecture §6.3 define the closure event: `task_completed` with `source: human`, `payload.to_state: "done"`, `payload.issue`, an optional `payload.note`, and the PR's `payload.pr_url` and `payload.merge_commit_sha` when one merged on an unwatched repo. The PM agent may record it (`source: pm`) only on the human's explicit instruction. A new, open `task_completed.schema.json` types those fields; every existing `task_completed` payload still validates. The QA, PM and component agent docs, the qa-execution, qa-curation and qa-authoring skills, dependency-recomputation and the plugin agents say the same (#150)

## [0.11.1] - 2026-12-04

### Fixed

- `specfuse pm upgrade` no longer re-adds the `specfuse` marketplace or the `specfuse@specfuse` plugin to `.claude/settings.json` when the repo already has an `extraKnownMarketplaces` or `enabledPlugins` key, even an empty one: an entry the operator removed stays removed. A repo without those keys still gets them, the deny-specs-edit hook is still added if absent, and `pm init` is unchanged (#145)
- `specfuse pm upgrade` parses its options: `--help` prints usage, `--dry-run` lists every file it would create or update (substrate, `.claude/CLAUDE.md`, `.claude/settings.json`) and writes nothing, and an unknown option is an error. It used to take any first argument as the target directory, so `pm upgrade --dry-run .` created and provisioned a directory named `--dry-run`. `pm init <dir>` now rejects an unknown option instead of ignoring it and scaffolding anyway (#144)

## [0.11.0] - 2026-12-04

### Added

- **Project-defined roadmap tracks.** `feature-mint.schema.json` is re-vendored from core with its optional, kebab-case `track` (specfuse/specfuse#258), so a registry can carry one. An orchestration repo may declare its tracks, in order, in `project/tracks.yml` (`{id, title, description?}`). When it does, `specfuse validate-frontmatter` and the poller's registry check reject a `track` that is not declared and warn on a registry without one; when it declares none, nothing is checked (#132)
- **Project-defined planning themes and the scoring estimate.** `feature-mint.schema.json` is re-vendored from core with an optional, kebab-case `theme` and an optional, closed `scores` block (`ci`, `bv`, `tf`, `coi`, `r`, each 1–10, plus `criteria_revision` and a quoted `estimated` date) (specfuse/specfuse#265). An orchestration repo may declare its themes in `project/themes.yml`, the same shape as `tracks.yml`. When it does, `specfuse validate-frontmatter` and the poller's registry check reject a `theme` that is not declared and warn on a registry without one; when it declares none, nothing is checked. Themes are independent of tracks: each file is checked on its own (#141)

### Fixed

- `shared/rules/` carries core's current `correlation-ids.md`, `never-touch.md`, `security-boundaries.md` and `verification-discipline.md`. The copies had fallen behind core's, so orchestration repos, whose CLAUDE.md imports them into every agent session, were reading older rules (for example, without core's rule to land an ID reservation on the trunk before working under it). A new test fails when any file core ships differs from its copy under `shared/`, and CI installs the `specfuse` suite so the test runs (#88)

## [0.10.3] - 2026-12-03

### Fixed

- The `qa_execution_completed` and `qa_execution_failed` event schemas accept a feature-suffixed plan path (`/product/test-plans/INIT-YYYY-NNNN-FNN.md`), the same paths `test_plan_authored` accepts. A second plan for an initiative could be authored and recorded, but its execution result could not be (#138)

## [0.10.2] - 2026-12-03

### Fixed

- `merge-watcher.yml` fails on the first push when the orchestration repo's default branch refuses it under a ruleset or branch protection rule (`GH013` / `GH006`), with an error that names the fix: add the `specfuse-merge-watcher` App as a bypass actor. It used to retry a rebase five times, which no rebase can clear; plain push races still retry. The workflow header and `shared/ci/README.md` document the bypass (#130)
- `python -m specfuse.orchestrator.init --all` installs the loop scaffold through the installed suite's `specfuse init <checkout> --components loop --no-self-upgrade` instead of a sibling loop checkout's `init.sh`, so it no longer skips the loop kit when no loop clone exists, overlays the orchestrator substrate twice, or upgrades the installed suite mid-run. `--loop-root` is accepted but ignored; the ownership manifest drops its stale `.specfuse/scripts/` loop slot (#118)
- `specfuse runner --dry-run` no longer creates git worktrees: when an adopted feature's branch exists without a worktree, the dry run reports the worktree it would create (`[dry] … would create <path> on <branch>`) instead of running `git worktree add` (#121)
- The PM, QA and component agent docs and `verify-before-report.md` name the event log by the correlation-ID root, `events/<root_correlation_id>.jsonl`: an initiative feature or task (`INIT-2026-0012/F14`) logs to `events/INIT-2026-0012.jsonl`, as the orchestrator's own code already does. They used the full feature ID, which for an initiative feature named a log nothing else writes, so agents' idempotence checks read the wrong file. `FEAT-…` log paths are unchanged (#124)
- The `qa_execution_completed` and `qa_execution_failed` event schemas accept a bare initiative feature ID (`INIT-YYYY-NNNN/FNN`) as `task_correlation_id`. Under Model B a QA feature is dispatched to the QA agent whole, with no work units, so its execution result could not be recorded; every previously valid ID stays valid (#122)

## [0.10.1] - 2026-12-02

### Fixed

- `specfuse runner` and `specfuse poller` run the loop and adopt features through the packaged `specfuse.loop` modules, so repos on loop 0.35+ (no `.specfuse/scripts/`) are no longer reported `loop_missing`; repos still carrying the in-repo scripts keep working (#116)

## [0.10.0] - 2026-10-30

### Changed

- **Project-keyed feature IDs, `FEAT-<KEY>-YYYY-NNNN`, are accepted wherever an unkeyed `FEAT-YYYY-NNNN` is.** The `[FEAT-…]` issue-title lookups in `poller` and `qa_dispatcher`, the `Correlation ID:` and root parsing in `raise_spec_issue` and `reconcile_overrides`, every orchestrator-owned schema pattern (feature frontmatter `specs_authored_by`, overrides, test plans, `feature_created` and the `qa_*`, `test_plan_authored` and `regression_suite_curated` events), the QA skills' branch-name matchers and `correlation-ids.md` now use core's grammar (specfuse/specfuse#232), spelled once in `specfuse.orchestrator.ids`. Before, a keyed ID passed event-envelope validation but was then rejected by these schemas or skipped silently by the Python matchers. Every unkeyed ID stays valid; `INIT-` IDs take no key. `feature-mint.schema.json` is re-vendored from core, which widened it in specfuse/specfuse#238, so a keyed feature can be minted. (#111)
