# `specfuse pm readiness`

Whether an initiative can be delivered smoothly, checked before it is picked and again when
its plan is approved (#213). Idea readiness (the dossier), template coverage and
`specfuse pm drift check` each answer a narrower question; none says what the initiative will
wait on once it starts. A breaking change the generator already announced, open generator bugs
in the area the initiative needs, another feature rewriting the same repo, issues already
marked as blocking, human-only steps piled up at the end: most of it is knowable before the
pick, and this command gathers it into one report.

The command is **read only**: it never fetches and never writes, and it makes no network call
unless `--github` is passed.

```
specfuse pm readiness --stage pick|plan [--initiative INIT] [--repo PATH ...] [--area NAME ...]
                      [--specs-repo PATH] [--state-root PATH] [--github] [--json]
```

| Flag | Effect |
|---|---|
| `--stage pick` | Before the initiative is chosen. The specs side's backlog surfaces call it. |
| `--stage plan` | At intake (`receive-handoff`) and at plan approval (`plan-review`). Needs `--initiative`; adds the human-load check and the handoff manifest check. |
| `--initiative INIT` | The initiative. Exit 2 if `features/INIT.md` does not exist. |
| `--repo PATH` | A local clone of a target component repo; repeat for each. Default: `component_repos` in `project/readiness.yml`, narrowed to the initiative's `involved_repos` when there is one. |
| `--area NAME` | An area the initiative needs, as named under `areas` in `project/readiness.yml` (an unknown name is matched by itself, with a note); repeat for each. |
| `--specs-repo PATH` | A local clone of the specs repo, to find the handoff manifest. Default: `specs.path` in `project/readiness.yml`. |
| `--state-root PATH` | The orchestration repo. Default: `$SPECFUSE_ORCH_STATE`, else the nearest ancestor of the working directory holding `project/` and `features/`. |
| `--github` | Also read GitHub through `gh`: generator issues, its latest release and changelog, open PRs, blocking issues and spec issues. |
| `--json` | Print the contract below instead of the human view. |

Exit `0` on `go`, `1` on `go-with-risks` or `wait`, `2` on a usage error.

## Configuration: `project/readiness.yml`

`specfuse pm init` seeds it from `shared/templates/readiness.yml`, and `specfuse pm upgrade`
creates it when it is missing; neither overwrites it afterwards. It holds:

- `generator.repo` (`owner/name`), `generator.changelog` (default `CHANGELOG.md`) and,
  optionally, `generator.path`, a local clone to read the changelog from without GitHub
  (§"The generator clone");
- `generator.releases_repo` (optional, `owner/name`; default `generator.repo`): the repo the
  generator publishes its releases to, when that is another one. Only the latest release is
  read there; issues and the changelog stay on `generator.repo` (#231);
- `generator.bug_labels` (optional list; default `[bug]`): the labels that mark an issue of
  the generator repo as a bug (§"Generator issues");
- `areas`: for each area an initiative can need, the `labels` the generator repo puts on its
  issues and the `keywords` that find it in issue titles and changelog entries;
- `component_repos`: each with `github` (`owner/name`) and/or `path` (a local clone);
- `concurrent.dormant_after_days` (optional positive whole number; default `14`): how old
  another initiative's `next_step.updated` may be before it is dormant (§"Dormant
  initiatives"). Another value is ignored, with a note;
- `blocking_label` (default `blocked`);
- `specs.path`: optionally, a local clone of the specs repo.

The specs repo's `owner/name` is not repeated here: it is the *Specs repo* row of
`project/specs-handoff-contract.md`. A value still marked `TODO(project)`, or empty, is unset.
The command works with the file partly filled in: what it cannot check is reported as not
assessed. Relative paths are relative to the orchestration repo.

## Dimensions

Each dimension is rated `green`, `amber`, `red` or `not-assessed`, with evidence lines (and
links where there is one) and the checks it could not run (`gaps`). **A dimension with a gap is
never green**: without `--github`, or when `gh` fails, the GitHub-backed checks are gaps.

| Key | What is checked | Amber | Red |
|---|---|---|---|
| `toolchain` | For each `--area`: open generator issues with one of its labels or a keyword in the title (§"Generator issues"); the changelog's `## [Unreleased]` Breaking entries and the newest release's Known issues and Breaking entries that mention a keyword. Each component repo's pinned generator version (its `specfuse-stamp.*.json`, read as `drift check` reads them) against the latest release (GitHub, on `generator.releases_repo`; else the changelog's newest), rated for the repos the initiative's features target (§"The pin, per repo"). | an open generator issue in the area that is not high-severity; a known issue in the area; the latest release is a newer minor than the pin of a targeted repo | an unreleased Breaking entry in the area; a known issue announcing a breaking change in the area; the newest release breaks the area and the lowest pin among the targeted repos is behind it; an open `severity:critical` or `severity:high` **bug** in the area |
| `concurrent` | Active rows (`Status` = `active`) of each component repo's `.specfuse/roadmap.md` at `origin/main` (else `HEAD`); open PRs changing a generator stamp, with the branch and the PR's stamp (`specsCommit`, `generatorVersion`), as `drift check --covered-by-open-prs` finds them; other initiatives in `generating` or `in_progress` whose `involved_repos` intersect and that are not dormant (§"Dormant initiatives"). | anything overlaps | |
| `blockers` | Open issues carrying the blocking label in the target repos; the initiative's `next_step.blocked_by`, when there is one (read defensively: strings or objects, a resolved entry skipped). | an open blocking issue | an unresolved `blocked_by` entry |
| `resources` | Plan stage only, with an initiative. The shared execution resources its features declare (`resources:` on each `feature_graph` entry, described in `project/resources.yml`; [`execution-resources.md`](execution-resources.md)), read through `resources.assess`: which features need what, and who holds it now among running features of any initiative. Check commands are not run (readiness runs no project command; the runner runs them before each start). Not assessed, and not counted, at pick stage, when no feature declares a resource, or without `project/resources.yml`. | two features need one resource, one of them exclusively, with no `depends_on` path between them (the runner will run them one after the other); a resource a feature needs is held by another running feature | |
| `human_load` | Plan stage only. Human-only steps per feature (`type: human`, or the words console, IaC, secret, live proof, manual in the feature's section of `features/INIT-plan.md` or the registry), placed in the feature graph's dependency order. | more than half of the features with human steps sit in the last third of the plan | |
| `spec` | Open `specfuse:spec-issue` issues in the specs repo (those labelled `initiative:INIT` when an initiative is given). At plan stage, whether the registry's `specs_source` exists in the specs clone. | an open spec issue; no `specs_source` recorded | the recorded manifest does not exist |

The table's roadmap parser is tolerant: it finds the columns by header name (`ID`, `Title`,
`Status`), and accepts cells with backticks, bold or links.

### Context

A dimension also lists what is worth knowing but does not move its rating, as `context`
(`context:` lines in the human view): a high-severity generator issue that is not a bug, the
pin of a repo no feature targets, a dormant initiative on the same repos. Context never adds
a risk or something to wait for (#231).

### The generator clone

With `generator.path`, the changelog is read from the clone at its origin default branch,
through git (`git show <ref>:CHANGELOG.md`): the ref `origin/HEAD` points at, else
`origin/main`, else `origin/master`. The checkout is not read, so a clone parked on an older
commit or on a branch gives the same answer. `specfuse pm learnings` reads component clones
the same way. The evidence line and `generator.changelog_source` name the ref.

- A directory with none of these refs (not a clone, or a clone without a remote) is read from
  its working tree, with a warning in `notes`; `generator.changelog_source` is
  `working-tree`.
- Nothing is fetched, so the ref is only as recent as the clone's last fetch. The command
  says the clone is behind when it can tell from what it read anyway: the latest release
  (`--github`), or a component repo's pin (offline; a release version, not a snapshot or
  pre-release build), is newer than the newest release the changelog knows. That is a gap
  (the toolchain is not green): the breaking changes and known issues of the later releases
  were not read. Fetch the clone and run again. When neither says so, a stale clone cannot be
  told without fetching.

### Generator issues

Only a bug is something to wait for. An open issue in the area is a **bug** when it carries
one of `generator.bug_labels` (default `bug`; compared without case) or its title starts with
`[BUG]` (any case).

| Issue | Effect |
|---|---|
| `severity:critical` or `severity:high`, and a bug | red; named in `wait_for` |
| `severity:critical` or `severity:high`, not a bug (a feature request, a gap) | `context`; no effect on the rating |
| any other open issue | amber (the first 10 are listed) |

High-severity bugs are listed, and so named in `wait_for`, in this order: those naming one of
the initiative's `required_templates` (the tokens of its `feature_graph` entries, found as
whole words in the issue's title or labels) first, then the most recently updated. An
evidence line says which template an issue matches. The other bugs and the context issues
follow the same order.

What moved in the output (#231): a high-severity issue that is not a bug was an `evidence`
line and a `wait_for` entry, and made the toolchain red. It is now a `context` entry and
appears in neither list.

### The pin, per repo

Each component repo with a stamp gets its own evidence line and its own comparison with the
latest release; `repos[].generator_versions` lists its pins. The initiative's features say
which repos the work lands in: the `assigned_repo` of its `feature_graph` entries
(`repos[].targeted`, `repos[].targeted_by`).

- A repo a feature targets is rated: amber when the latest release is a newer minor than its
  lowest pin.
- A repo no feature targets is reported as `context` (its pin, and that it is behind when it
  is) and does not affect the rating.
- Without a feature graph (pick stage, or an initiative not planned yet), nothing says which
  repos are targeted: every repo is rated, and `repos[].targeted` is null.

The check "the newest release breaks the area and the pin is behind" uses the lowest pin among
the rated repos.

### Dormant initiatives

Another initiative in `generating` or `in_progress` on the same repos is **dormant**, listed
as `context` and not counted as concurrent work, when either holds:

- its `next_step.updated` is more than `concurrent.dormant_after_days` days old (default 14);
- its `next_step.owner` is `human` and every item owed in `next_step.needs_human` (those
  without an `answer`) is `level: call`: decisions are owed, nothing is stopped, and no work
  is under way in the repos.

A registry without a `next_step` cannot be told dormant and counts as before.

## The recommendation

- `wait`: a dimension is red. `wait_for` names what to wait for.
- `go-with-risks`: no red, but a dimension is amber, or not assessed. `risks` lists the risks
  to accept; a not-assessed dimension is listed as one. Going ahead records "go with these
  risks accepted" as a decision in the initiative's decision log
  ([`decision-log.md`](decision-log.md)).
- `go`: everything that counts is green.

A dimension with `in_recommendation: false` does not count: `resources` and `human_load` at
pick stage, and `resources` when nothing it can assess is declared.

The PM runs it at intake and at plan approval through the `readiness-check` skill
([`agents/pm/skills/readiness-check/SKILL.md`](../agents/pm/skills/readiness-check/SKILL.md)).

## Stability

`schema_version` is `1`. Within version 1 the only changes are **additions**: a new field may
appear, and readers must ignore fields they do not know. Removing or renaming a field, or
changing its meaning or type, bumps `schema_version`. Fields marked *informational* describe
the run and may change format; evidence and summary texts are for people and may change
wording.

## Fields

`[]` marks a list element. A value that may be `null` says so.

| Field | Type | Stability | Meaning |
|---|---|---|---|
| `schema_version` | integer | stable | Contract version, `1`. |
| `generated_at` | string | informational | UTC time of the run, `YYYY-MM-DDTHH:MM:SSZ`. |
| `stage` | string | stable | `pick` or `plan`. |
| `initiative` | string or null | stable | `INIT-YYYY-NNNN`, or null when none was given. |
| `state_root` | string | informational | The orchestration repo read. |
| `config` | string or null | informational | Path of `project/readiness.yml`; null when it is missing. |
| `github` | boolean | stable | Whether `--github` was passed. |
| `generator` | object | stable | The generator as configured and as read (#231). |
| `generator.repo` | string or null | stable | `generator.repo`: issues and changelog. |
| `generator.releases_repo` | string or null | stable | Where the latest release is read: `generator.releases_repo`, else `generator.repo`. |
| `generator.changelog_source` | string or null | stable | Where the changelog was read: a git ref of the clone (`origin/main`), `working-tree`, or `github`; null when it was not read. |
| `repos` | list | stable | The target component repos checked. |
| `repos[].name` | string | stable | `owner/name` when known, else the local path. |
| `repos[].path` | string or null | stable | Local clone; null when only GitHub is known. |
| `repos[].github` | string or null | stable | `owner/name`; null when not known. |
| `repos[].generator_versions` | list of strings | stable | The generator versions the repo's stamps record, lowest first; empty when none was read (#231). |
| `repos[].targeted` | boolean or null | stable | Whether a feature of the initiative is assigned to the repo; null when no feature graph says (every repo is then rated) (#231). |
| `repos[].targeted_by` | list of strings | stable | The ids of the features assigned to the repo (#231). |
| `areas` | list of strings | stable | The areas checked (`--area`). |
| `dimensions` | list | stable | One entry per dimension, in the order `toolchain`, `concurrent`, `blockers`, `resources`, `human_load`, `spec`. |
| `dimensions[].key` | string | stable | The dimension's key (table above). |
| `dimensions[].title` | string | informational | Its display name. |
| `dimensions[].rating` | string | stable | `green`, `amber`, `red` or `not-assessed`. |
| `dimensions[].summary` | string | informational | One line for people. |
| `dimensions[].in_recommendation` | boolean | stable | Whether the rating counts towards the recommendation. |
| `dimensions[].evidence` | list | stable | What was found, in check order. |
| `dimensions[].evidence[].text` | string | informational | One evidence line. |
| `dimensions[].evidence[].url` | string or null | stable | A link to the issue, PR or release, when there is one. |
| `dimensions[].risks` | list of strings | stable | The risks its amber findings carry. |
| `dimensions[].wait_for` | list of strings | stable | What its red findings wait for. |
| `dimensions[].gaps` | list of strings | stable | The checks it could not run; non-empty means it is not green. |
| `dimensions[].context` | list | stable | What is worth knowing and does not affect the rating (#231): high-severity generator issues that are not bugs, the pin of a repo no feature targets, dormant initiatives. |
| `dimensions[].context[].text` | string | informational | One context line. |
| `dimensions[].context[].url` | string or null | stable | A link, when there is one. |
| `recommendation` | object | stable | The overall recommendation. |
| `recommendation.decision` | string | stable | `go`, `go-with-risks` or `wait`. |
| `recommendation.risks` | list of strings | stable | Risks to accept: amber findings, and dimensions not assessed. |
| `recommendation.wait_for` | list of strings | stable | What to wait for; non-empty exactly when `decision` is `wait`. |
| `notes` | list of strings | informational | About the configuration and the arguments (a missing file, an unknown area). |
