# shared/ci — distributable CI

Canonical CI artifacts the orchestrator owns. None runs on this repo; each is installed
elsewhere, and the folder says where:

| File | Installed in | By | At |
|---|---|---|---|
| `merge-watcher.yml` | each **component repo** | `specfuse pm init --target component <repo>` | `.github/workflows/merge-watcher.yml` |
| `orchestration/specfuse-validate.yml` | the **orchestration repo** | `specfuse pm init <dir>` / `specfuse pm upgrade <dir>` | `.github/workflows/specfuse-validate.yml` |

`orchestration/` holds only what belongs in the orchestration repo, so the component
installer (`shared/distribution/ownership-manifest.yaml`) never picks it up, and the
merge watcher never lands in the orchestration repo. (`pm init` / `pm upgrade` also copy the
whole substrate, this folder included, under the orchestration repo's `shared/`; those
copies are reference, not workflows: GitHub runs only `.github/workflows/`.)

## orchestration/specfuse-validate.yml

Checks what a pull request adds to the orchestration repo's state, which agents write and no
other check reads (#191). On every PR:

1. Each line the PR **adds** to an event log, `events/<ID>.jsonl`, is validated against
   `event.schema.json` and the per-type payload schemas, as `specfuse validate-event` does.
   Lines already on the base branch are not read: history written before the check never
   fails a PR, and a log is never re-judged line by line on every change.
2. The frontmatter of each **registry** file the PR adds or modifies, `features/<ID>.md` with
   `<ID>` an `INIT-` or `FEAT-` ID, is validated as `specfuse validate-frontmatter` does
   (schema, then the tracks and themes in `project/`). Companions such as
   `INIT-2026-0001-plan.md` and the `-decisions/` folders are skipped, as `pm status` skips
   them. Warnings (a missing `needs_human`, `track` or `theme`) are printed and never fail.
3. Each **decision log** the PR touches, a file under `features/<INIT>-decisions/` or the
   page `features/<INIT>-decisions.html` (#210): `specfuse pm decisions check` runs on the
   whole log, then the committed page is compared with a fresh render, as
   `specfuse pm decisions render --check` does. An invalid decision (a `decided_by` outside
   the enum, a broken supersede link, an unknown feature in `amends`) or a page nobody
   re-rendered fails the PR. Logs the PR does not touch are not read. Both are read from git
   at the PR's head.

The work is `specfuse pm validate-changes --base <ref>` (module
`specfuse.orchestrator.validate_changes`), which the workflow runs on GitHub's merge commit
with `--base HEAD^1`. Run it locally before pushing: `specfuse pm validate-changes --base
origin/main`. Errors are annotated on the PR's files.

**Version.** The workflow installs `specfuse-orchestrator==<v>`, `<v>` read from
`shared/.substrate-version`, the stamp `pm init` / `pm upgrade` write with the wheel version
that provisioned the repo: agents and the check read the same schemas. With no stamp, or a
version that predates the check, it installs the latest release and says so in a warning.
Commit `shared/.substrate-version` with the rest of `shared/`.

**No `paths:` filter**, on purpose: if you make the check required, a PR the filter skipped
would wait on it forever. The job takes well under a minute.

**Upgrades and local edits.** The file's first line is `# specfuse:managed`. While that line
is there the file is the orchestrator's: `pm init` and `pm upgrade` replace it with the
shipped version (`--dry-run` lists it as `would update:`). To keep local edits, delete that
line: from then on both leave the file alone and print `keep:`. Edit it in place; a renamed
copy is not recognized, and upgrade adds a fresh one under the original name. To turn the
check off, disable the workflow in the repo's Actions tab rather than deleting the file,
which upgrade would restore.

**Repo shape.** GitHub runs workflows from the repository root only. The workflow assumes the
orchestration state (`events/`, `features/`, `shared/`) is at that root, as in a dedicated
orchestration repo. When the state is a subdirectory of another repo, `init` still writes the
file under that subdirectory, where it does not run: move it to the root's
`.github/workflows/`, read the stamp from `<subdir>/shared/.substrate-version`, and pass
`--repo <subdir>`, and delete the marker line so upgrade leaves your copy alone.

## merge-watcher.yml (component repos)

The merge watcher: owns the `in_review → done` task/feature transition
(orchestrator-architecture.md §6.3, §10). It is **not** the merge gate — branch protection is.
It reacts only *after* a PR is merged, so by definition all required checks have already passed.

**What it does**, on a feature PR merge (Model B = one PR per feature):
1. Extracts the feature correlation ID from the PR head branch
   (`feat/INIT-2026-0001-F06-…` → `INIT-2026-0001/F06`). A branch with no initiative feature
   ID — including a loop-local `FEAT-YYYY-NNNN` branch — is skipped (the workflow no-ops).
2. Decides whether the merge completes the feature. A feature merged gate by gate opens
   several PRs, and every branch carries the feature's ID. The merge completes the feature
   only when the merged tree holds a `.specfuse/features/*/PLAN.md` whose `feature_id:` is the
   feature and whose `status:` is `done` (the loop's close sets it), and never when the PR
   carries the `specfuse:partial` label. If the merged tree has no PLAN.md for the feature,
   every merge completes it, as before. A partial merge stops here: the issue stays open and
   no event is recorded (#163).
3. Flips the feature issue in this repo to `state:done` and closes it (`reason: completed`).
4. Appends a validated `task_completed` event (`source: merge-watcher`) to the orchestration
   repo's `events/<INITIATIVE>.jsonl` and pushes it. When a concurrent merge pushed first, it
   re-appends the line to the fresh tip and pushes again (no merge, so no conflict).

**The loop's close verdict (#229).** The event carries
`payload.close` = `{verdict, judged, judge_disabled, source: "loop"}` when the feature's loop
folder in the merged tree (the one whose `PLAN.md` has the feature's `feature_id:`) records a
verdict. The watcher reads, in this order and stopping at the first that gives one:

1. the last `judged` event for the feature in the folder's `events.jsonl`: its `verdict` is
   the one that stands after the judge, and `judged` is true when its `judge_verdict` is set
   (a judge session returned one). It wins over a close unit edited afterwards;
2. the `verdict:` of the folder's close unit (`WU-*.md` with `type: close`), `judged: false`.
   Close units that carry different verdicts give none;
3. the `verdict:` of `RETROSPECTIVE.md`, `judged: false`.

`judge_disabled` is `PLAN.md`'s `judge_disabled: true`. With no folder for the feature, more
than one, or no verdict in any of the three places, the event has no `close`: the watcher
never guesses one, and an event without `close` says nothing either way. The merge is not
held: a feature merged over a `not_met` close is still `done`, and `specfuse pm status` marks
it (`done without a met close`, with its open gaps) so that the PM records who accepted it or
opens the follow-up (`docs/status-json.md` §"Done without a met close").

The orchestrator poller (`specfuse poller`) picks up from there: it sees the feature done
(via the `state:done` label / closed issue) and recomputes dependents `pending → ready`.

**What it does not close.** The watcher only sees PRs that merge in the repo it is installed
in, and only flips an issue in that same repo. A feature with no such PR — a `qa_execution`
feature (its deliverable is the event set), a `qa_curation` feature on the empty-curation
branch, or a feature whose PR merges on another repo (for example a specs-repo PR tracked on a
component-repo issue) with no watcher there — stays `in_review` until the human closes it. The
human records that closure as `task_completed` with `source: human` and
`payload.to_state: "done"`, plus `payload.close` with `source: "human"` when the closure
overrides the loop; see `shared/rules/state-vocabulary.md` §"Closing a task with no PR
to watch".

### Install (per component repo)
1. Copy `merge-watcher.yml` to `.github/workflows/merge-watcher.yml` in the component repo
   (`specfuse pm init --target component <repo>` does this).
2. Set the **`SPECFUSE_ORCH_REPO`** Actions variable (repo or org level) to the orchestration
   repo as `owner/name`, e.g. `gh variable set SPECFUSE_ORCH_REPO --body my-org/orchestration`.
   The workflow names no repo itself, so the file is identical in every consumer. If the
   variable is missing or malformed, the run fails with an error before the issue is closed.
3. Add two repo secrets for the **`specfuse-merge-watcher` GitHub App** (installed on the
   orchestration repo with `contents: write`):
   - **`SPECFUSE_APP_ID`** — the App's numeric ID.
   - **`SPECFUSE_APP_PRIVATE_KEY`** — the App's PEM private key.
   The workflow mints a short-lived, orchestrator-scoped installation token at runtime via
   `actions/create-github-app-token`. The built-in `GITHUB_TOKEN` already covers this repo's
   issues (the workflow requests `issues: write`). (Replaces the former long-lived `ORCH_TOKEN`
   PAT — tokens now auto-expire ~1h and carry an org audit trail.)
4. Ensure the feature issues in this repo follow the title convention `[INIT-YYYY-NNNN/FNN] …`
   and that feature branches are named `feat/INIT-YYYY-NNNN-FNN-<slug>` (the poller/loop do this).

### Upgrades and local edits
orchestrator-init records the sha256 of every file it writes in
`.specfuse/orchestrator-install.json` (commit it with the rest of `.specfuse/`). On upgrade, a
file whose content no longer matches its recorded hash is reported as `preserve: … (locally
modified)` and left alone — so a Dependabot action bump or a hand edit survives. Delete the
file and re-run to take the shipped version. Installs that predate the record are compared
against every merge-watcher version previously shipped: an unedited one is updated, anything
else is preserved.

### Assumptions / limitations (MVP)
- Correlation ID is read from the **branch name**. A non-conforming branch is skipped silently.
- **Partial merges.** To merge a gate before the feature is done (for example so a dependent
  feature can start), leave PLAN.md's `status` short of `done`, or add the `specfuse:partial`
  label to the PR (create the label in the component repo once). Keep closing keywords
  (`Closes #N`) out of a partial PR's body: GitHub closes the issue on its own, whatever the
  watcher decides.
- One feature ⇒ one issue; a feature may merge in several PRs, the last one completing it. Work-unit-level commits squashed onto the feature branch
  carry `Feature: …/FNN/TNN` trailers but the watcher operates at feature granularity.
- Concurrent merges racing on the same `events/<INITIATIVE>.jsonl` are handled without a
  merge: the log is append-only, so on a rejected push the watcher resets to the fresh tip,
  appends the same validated line again (once: a line already there counts as delivered) and
  retries, up to 5 pushes with a growing, jittered pause. `git pull --rebase` used to conflict
  on the file's last line when two merges landed within seconds (#162). If every retry is
  rejected the step fails rather than reporting success.
- The event is pushed straight to the orchestration repo's default branch. A ruleset or
  branch protection rule on that branch refuses the push. That includes an org ruleset that
  requires a workflow to pass, because a direct push can never satisfy it. **Add the
  `specfuse-merge-watcher` App as a bypass actor** on that rule: org or repo **Settings →
  Rules → Rulesets → <ruleset> → Bypass list → Add bypass → Apps**. The App only appends
  lines that `specfuse validate-event` has already accepted. Without the bypass, the run fails
  on the first push with an error naming this fix (`GH013` / `GH006`); it no longer retries a
  rejection that no rebase can clear (#130).
- Event validation requires the `specfuse` package (installed in the job). A validation
  failure aborts the append (the event is never written half-formed).
