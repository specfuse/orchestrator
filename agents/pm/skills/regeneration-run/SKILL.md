# PM agent — regeneration-run skill (v1.0)

<!-- Changelog: v1.0 (#271) — first version: how the PM runs a regeneration that task-decomposition Step 6c planned, from the project's own generate command in project/generation.yml. -->

## Purpose

`task-decomposition` Step 6c plans a regeneration as an entry of the feature graph, and
[`/docs/regeneration-gate.md`](../../../../docs/regeneration-gate.md) makes the features that
need the regenerated code wait for it. This skill is how the PM **runs** it, when the PM owns
the generator hand-off (`regen.owner: pm-agent`, or no owner named): preview, confirm when the
run is destructive, run, route a failure to the right repo, reconcile overrides, and deliver
the regenerated code as the entry's pull request.

It runs in three situations:

- an initiative entered `generating` after plan approval, and its graph has regen entries;
- a regen entry was added mid-initiative because a specs change merged
  ([`regeneration-gate.md`](../../../../docs/regeneration-gate.md) §"A specs change
  mid-initiative");
- a regen entry's generator issue closed, and the poller handed the step back to the PM.

When this file and [`../../CLAUDE.md`](../../CLAUDE.md) disagree, the role config wins.

## Inputs

1. The regen entry in `features/<INIT>.md`: `regen.groups`, `regen.specs_ref`,
   `regen.acceptance`, optional `regen.pr`, `regen.generator_version`, `regen.owner`, and its
   `assigned_repo`; and every entry with `needs_regen` that depends on it.
2. `project/generation.yml`: how this project runs its generator — `run_from` (the checkout
   the commands run in), `commands.list`, `commands.preview`, `commands.run` (`{targets}` is
   replaced by the run's targets), `all_target`, `writes_into`, `spec_error_patterns`.
3. `project/readiness.yml` `generator.repo`: where generator defects are filed.
4. `specfuse pm drift check`: which generated groups of a component clone are behind the specs.

**The generate command is the project's, never invented.** The PM runs only the commands
`project/generation.yml` names. It never calls the generator's jar, its bundle scripts or any
internal step directly, and never guesses a command from the specs repo's layout. When
`commands.run` or `commands.preview` is empty, stop and ask (Step 1).

## Procedure

**Eight steps.** State the intent first: "I will run the regeneration of `<INIT>/<FNN>`
(`<groups>` at `<specs_ref>`) in `<assigned_repo>`."

### Step 1 — Read the settings

Read `project/generation.yml`. If `commands.run` or `commands.preview` is empty, or
`run_from` does not exist, record a `needs_human` item on the registry and stop:

- `what`: "Say how this project runs its code generator (`project/generation.yml`)";
- `do`: "fill `run_from`, `commands.list`, `commands.preview` and `commands.run` in
  `project/generation.yml`";
- `level: stops`.

### Step 2 — Choose the targets

The targets are the regen entry's `regen.groups`, as `commands.list` names them. Run
`commands.list` and check that each group is one it lists; a group it does not list is a
plan error, not something to rename: escalate per
[`/shared/rules/escalation-protocol.md`](../../../../shared/rules/escalation-protocol.md)
with `spec_level_blocker` and stop. Prefer the groups to `all_target`: run everything only
when the entry's groups are every group.

**Taking only the slice the feature needs.** When `specfuse pm drift check` shows that the
same groups are also behind for other in-flight spec changes (another initiative's merged
specs pull request, a change not yet planned), a full regeneration of those groups would
carry those changes into this initiative's branch. Regenerate only the groups the waiting
features name in `needs_regen`, at the entry's `specs_ref`, and say in the report which
groups were left behind and why. If the groups a feature needs cannot be regenerated without
the other change (the same group carries both), stop and ask the human which way to go:
that is a scoping decision, not the PM's.

**The specs commit.** `run_from` must be at `regen.specs_ref`:
`git -C <run_from> rev-parse HEAD` must start with it, or `git -C <run_from> merge-base
--is-ancestor <specs_ref> HEAD` must succeed with no later change to the specs of these
groups. Otherwise stop and ask; do not check out a commit in a checkout you do not own.

### Step 3 — Preview

Always run `commands.preview` with the targets first, and show the resolved set (which
groups, which output directories, which checkouts). Never skip it, even for one group.

### Step 4 — Confirm a destructive run

A run writes into and cleans generated directories in the checkouts listed in
`writes_into`. **Ask the human before the real run** — a `needs_human` item with `level:
stops`, naming the targets and the checkouts — when either holds:

- the targets include `all_target` (everything is regenerated);
- a checkout in `writes_into` has uncommitted changes (`git -C <dir> status --porcelain`
  prints anything): the run could clean work that exists nowhere else. Name the checkout and
  the changed paths.

Otherwise go on. Never stash, reset or commit someone else's changes to make a checkout clean.

### Step 5 — Run

Run `commands.run` with the targets from `run_from`, and keep the full log:

```sh
cd <run_from> && <commands.run with {targets}> 2>&1 | tee <state root>/.specfuse-run/regen/<INIT>-<FNN>.log
```

Check the command's own exit status (`${PIPESTATUS[0]}` under bash), not `tee`'s. A non-zero
exit is a failure (Step 6); exit `0` goes to Step 7.

### Step 6 — Route a failure

A failure is the regen entry's, never a work unit's of a feature that waits
([`regeneration-gate.md`](../../../../docs/regeneration-gate.md) §"A failure is the regen
entry's"). Tell the two kinds apart from the log:

- **A spec validation error** — a log line matches one of `spec_error_patterns` (or, when
  none is set, the log says in so many words that a spec failed validation). The spec is
  wrong, and the specs belong to the specs agent
  ([`/shared/rules/never-touch.md`](../../../../shared/rules/never-touch.md) §6): never edit
  it, never file a generator issue for it. Fill
  [`/shared/templates/spec-issue.md`](../../../../shared/templates/spec-issue.md)
  (Observation: the failing rule and message; Location: the spec file and line the log
  names; Triggering task: `<INIT>/<FNN>`) and file it with
  `python3 -m specfuse.orchestrator.raise_spec_issue --file <filled file>`.
- **A generator or template error** — anything else: a stack trace, a template that does not
  render, malformed output. File an issue on `generator.repo` from `project/readiness.yml`
  (find an open one for the same symptom first). Give the exact command, the targets, the
  generator version when known and the relevant excerpt of the log. **Symptoms only**: the PM
  consumes the generator; it never proposes a template or pipeline fix. With no
  `generator.repo`, ask the human where to file it (`needs_human`, `level: stops`).

Then record the issue on the registry's `next_step.blocked_by` with `feature: <FNN>` (the regen
entry), `kind: issue`, `until: closed`, and a one-line `note` with the symptom, so
`specfuse pm status` shows it on the entry and the poller hands the step back once it closes.
Stop.

### Step 7 — Reconcile overrides

A regeneration overwrites generated directories, and with them every active override
([`/shared/rules/override-registry.md`](../../../../shared/rules/override-registry.md)). For
each repo the run wrote into:

```sh
python3 -m specfuse.orchestrator.reconcile_overrides --repo <owner>/<repo> --dry-run
python3 -m specfuse.orchestrator.reconcile_overrides --repo <owner>/<repo>
```

An override whose tracking issue is closed is retired (`override_expired`); one whose issue is
open is reapplied from its `patch` (`override_applied`). One it flags (no patch to reapply) is a
`blocked_spec` condition: do not deliver the regenerated code with an override left
unreconciled; record it in `next_step` and stop. With no active override this is a no-op.

### Step 8 — Deliver

In each repo the run wrote into, commit the generated output (and the reapplied overrides) on
the branch `regen/<INIT>-<FNN>` from the default branch, push it and open a pull request whose
body names the regen entry (`<INIT>/<FNN>`), the groups, the `specs_ref` and the generator
version, and `regen.acceptance` as the checks to wait for. Record the pull request on the entry
(`regen.pr: <owner>/<repo>#<n>`). From there the entry is done when that pull request merges
with no failed or running check ([`regeneration-gate.md`](../../../../docs/regeneration-gate.md)
§"Dispatch: dependents wait"); `specfuse pm status --github` shows where its checks stand.

Record the step with one `specfuse pm update --initiative <INIT> --summary "..." --owner ...
--progress "Regenerated <groups> at <specs_ref>: <pr>"`, and, when the initiative was in
`generating` and every regen entry has its pull request, move it on with
`specfuse pm transition --initiative <INIT> --to in_progress --trigger regeneration_opened`.

## Report

Which groups were regenerated and at which specs commit, which were left behind and why, the
pull request per repo, the overrides retired, reapplied or flagged, and any spec issue or
generator issue filed (number and repo).

## Anti-patterns

1. **Running a command the project did not name**, or calling the generator's internals
   directly. The commands are `project/generation.yml`'s.
2. **Inventing or renaming a target.** `commands.list` is authoritative.
3. **Skipping the preview**, or running `all_target` or into a checkout with uncommitted changes
   without the human's confirmation.
4. **Editing a spec** to get past a validation error, or filing a generator issue for one.
5. **Proposing a fix** in a generator issue. Symptoms only.
6. **Editing generated output by hand.** A wrong generated file is a spec issue or a generator
   issue ([`never-touch.md`](../../../../shared/rules/never-touch.md) §1).
7. **Blocking a waiting feature's work unit** for a regeneration failure. The failure is the
   regen entry's.
8. **Carrying another change's regeneration** into this initiative's branch without saying so.

## References

- [`/docs/regeneration-gate.md`](../../../../docs/regeneration-gate.md) — the regen entry, its
  dependents, its pull request, a failure.
- [`../task-decomposition/SKILL.md`](../task-decomposition/SKILL.md) Step 6b and 6c — which
  regeneration, and the entry.
- `python3 -m specfuse.orchestrator.reconcile_overrides`, `python3 -m
  specfuse.orchestrator.raise_spec_issue`, `specfuse pm drift check`, `specfuse pm update`,
  `specfuse pm transition`.
