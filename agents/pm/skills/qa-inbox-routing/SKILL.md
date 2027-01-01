# PM agent — qa-inbox-routing skill (v1.1)

<!-- Changelog: v1.1 (#313) — a regression already resolved in the event log is listed `resolved` and needs no routing; a failure after its resolution opens it again. v1.0 (#302) — first version: how the PM routes the QA agent's inbox artifacts (a regression from a failed run, a finding from authoring) into the initiative's graph, or records the person's decision to defer or reject one. -->

## Purpose

The QA agent never files work on a component repo. What it finds goes into the orchestration repo's inbox, one file per item:

- `inbox/qa-regression/<plan-file>-<test_id>.md` — a test of an authored plan failed when run ([`qa-regression`](../../../qa/skills/qa-regression/SKILL.md), template [`qa-regression-issue.md`](../../../../shared/templates/qa-regression-issue.md));
- `inbox/qa-finding/<plan-file>-<finding_id>.md` — reading the implementation against the spec while authoring found a defect ([`qa-authoring`](../../../qa/skills/qa-authoring/SKILL.md) Step 5a, template [`qa-finding.md`](../../../../shared/templates/qa-finding.md)).

This skill turns each one into a fix feature in the initiative's `feature_graph`, or records the person's decision to defer or reject it, and writes that outcome into the file's front matter. An artifact with no outcome is **open**, and an open artifact holds the initiative's `in_progress → done`: the poller waits and `specfuse pm transition --to done` refuses. A fix feature, being in the graph, holds the close until it is done. So the initiative cannot look finished while its own findings are open. See [`docs/qa-inbox.md`](../../../../docs/qa-inbox.md).

## When to run

- The poller prints "QA inbox artifact(s) have no disposition" for an initiative.
- A `qa_authoring` pull request lists findings (`## Findings`), or a `qa_regression_filed` event is appended.
- Before any `in_progress → done`: `specfuse pm inbox --initiative <INIT>` exits 0.

## Procedure

### Step 1 — List what is open

`specfuse pm inbox --initiative <INIT>`. Each line is an artifact with its status: `open` (no disposition), `malformed` (a disposition that does not hold: a `feature` not in the graph, a deferral without the person's answer) or `routed`. `resolved` means the QA agent already recorded the regression's resolution (`qa_regression_resolved`, no later filing): leave it. Work the `open` and `malformed` ones; an `open` regression that "failed again after its resolution" is routed again, even if its file holds an old disposition.

### Step 2 — Check each artifact

Read the file. For a finding, open each `evidence` location in `target_repo` at `commit_sha` and confirm the lines show what the finding says, and that `spec_ref` says what it quotes ([`verify-before-report.md`](../../../../shared/rules/verify-before-report.md)). A finding whose evidence does not hold is proposed as `rejected`, with what you found. Never edit the artifact's body: it is the QA agent's record.

### Step 3 — Propose an outcome to the person

One `needs_human` item per initiative pass (`level: call`), listing every open artifact with your recommendation:

- **`feature`** — a fix feature in this initiative's graph. Group artifacts that one change fixes: same `target_repo` and same cause make one feature. Recommend it for every `high` severity and every regression.
- **`deferred`** — real, but not this initiative's: it waits for a later one. Say why it can wait.
- **`rejected`** — not a defect (the evidence does not hold, or the spec was misread). Say what you found.

Show, for each proposed feature, its title, `assigned_repo`, `depends_on` and the artifacts it fixes. Adding a feature to an approved plan is the person's call: nothing is written before their answer.

### Step 4 — Record the answer

Record the person's reply verbatim with `specfuse pm answer --initiative <INIT> --id <id> --via <channel> --text '<their words>'`. Its reference, `<INIT>#needs_human/<id>`, is the `answer_ref` of every deferral or rejection it decides. Never word a deferral or a rejection yourself.

### Step 5 — Apply it

For each fix feature the person accepted:

1. Append the entry to the registry's `feature_graph`: the next free `FNN`, `type: implementation`, `assigned_repo` the artifacts' `target_repo`, `depends_on` the feature whose code it fixes when that feature is not yet done (otherwise `[]`). Run `specfuse validate-frontmatter features/<INIT>.md`.
2. Record the decision in the decision log ([`decision-log`](../decision-log/SKILL.md), `basis: human-answer`, `answer_ref` the recorded answer).
3. Draft and open its issue with [`issue-drafting`](../issue-drafting/SKILL.md): the brief quotes each artifact's finding or failed test, its evidence and its spec reference, and names the artifact files. A regression's brief also names the test that must pass again.
4. In each artifact it fixes, add to the front matter `disposition: feature` and `feature: <FNN>`.

For each deferral or rejection, add `disposition: deferred` (or `rejected`) and `answer_ref: <INIT>#needs_human/<id>` to the artifact's front matter. A deferred artifact stays in the inbox; the next intake that touches its `target_repo` lists it.

### Step 6 — Check and commit

`specfuse pm inbox --initiative <INIT>` shows every artifact `routed`. Commit the registry, the decision, the artifacts' front matter and the answer in one change: `chore(<INIT>): route QA inbox (<n> artifacts)`. The poller flips the new feature `ready` on its next pass, like any other.

## An owed plan run is not a finding

That the authored plan still has to be run (the `test_execution` item of the `full` tier) is an assurance item, not an inbox artifact: it is owed in the registry's `assurance` block and checked by `specfuse pm assurance` and the poller ([`docs/assurance.md`](../../../../docs/assurance.md)). A registration made after the fact (a catch-up of work done outside dispatch) records its tier there like any other.

## Anti-patterns

1. **Closing over an open artifact.** Writing a disposition just to let the initiative close, or closing it by hand while `specfuse pm inbox` reports one open.
2. **Deciding for the person.** `deferred` or `rejected` without their recorded answer, or an `answer_ref` that points at a different question.
3. **Filing the fix outside the graph.** An issue opened on the component repo with no graph entry is invisible to the poller, the roadmap and the close.
4. **Editing the artifact's body**, or deleting an artifact once routed. The disposition is added; the record stays.

## References

- [`docs/qa-inbox.md`](../../../../docs/qa-inbox.md) — the artifacts, the dispositions and the hold.
- [`../../../qa/CLAUDE.md`](../../../qa/CLAUDE.md) §"Cross-task regression semantics" — why QA writes the inbox and never the component repo.
- [`../issue-drafting/SKILL.md`](../issue-drafting/SKILL.md), [`../decision-log/SKILL.md`](../decision-log/SKILL.md).
