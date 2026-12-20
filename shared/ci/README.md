# shared/ci — distributable CI for component repos

Canonical CI artifacts the orchestrator owns and distributes into **component repos**. They
are not run on the orchestration repo itself; they are templates installed elsewhere (by the
Track C `init` scaffolding, or by hand until that lands).

## merge-watcher.yml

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

The orchestrator poller (`specfuse poller`) picks up from there: it sees the feature done
(via the `state:done` label / closed issue) and recomputes dependents `pending → ready`.

**What it does not close.** The watcher only sees PRs that merge in the repo it is installed
in, and only flips an issue in that same repo. A feature with no such PR — a `qa_execution`
feature (its deliverable is the event set), a `qa_curation` feature on the empty-curation
branch, or a feature whose PR merges on another repo (for example a specs-repo PR tracked on a
component-repo issue) with no watcher there — stays `in_review` until the human closes it. The
human records that closure as `task_completed` with `source: human` and
`payload.to_state: "done"`; see `shared/rules/state-vocabulary.md` §"Closing a task with no PR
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
