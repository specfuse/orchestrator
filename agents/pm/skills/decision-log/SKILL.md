# Skill: decision-log

**Version:** 1.0 (#164)

Keep the initiative's decision log: one JSON file per decision at
`/features/<INIT>-decisions/D-NNN.json`, the format and fields defined in
[`docs/decision-log.md`](../../../../docs/decision-log.md) and
[`shared/schemas/decision.schema.json`](../../../../shared/schemas/decision.schema.json).
The log is how the human reviews what was decided while they were not in the loop, and
changes course. It is the single place decisions are written: the registry, the goal file
and a feature's PLAN.md link to `D-NNN` instead of restating a decision.

## Scope

- Starting the log when the plan is approved.
- Recording a decision when it is taken, by the PM or carried over from a component agent.
- Handling the human's questions about a logged decision, whichever way they arrive.
- Checking the log before the initiative closes.

Not in scope: deciding anything. This skill records decisions other steps take.

## Step 1 — Start the log at plan approval

On `plan_review → generating`, start the log:

```
specfuse pm decisions init --initiative <INIT>
```

It creates `features/<INIT>-decisions/` and ensures the `decision-review` label on the
orchestration repo (so the page's prefilled issues carry it). Commit the folder with the
registry change. Decisions taken during planning (the feature split, the gate shape, the
choices the plan approval settled) are recorded now, `phase: planning`.

## Step 2 — Record a decision when it is taken

A decision qualifies when someone chose between at least two options a reasonable team could
have taken differently and the choice reaches beyond the unit that made it (the full rule and
its exclusions: `docs/decision-log.md` §"What counts as a decision"). Re-runs, flakes,
acknowledgements of tooling noise and code mechanics inside one unit are not entries.

Record it **in the same change** that records the decision anywhere else (registry, goal
file, gate-review answer, PLAN.md), not afterwards:

1. `specfuse pm decisions next-id --initiative <INIT>` for the id.
2. Write `features/<INIT>-decisions/D-NNN.json`:
   - every option that was really open, each with pros and cons; never invent one;
   - `recommended`: the option you recommended, or would have when asked. A gate-review
     question always carries a recommendation;
   - `decided_by` and `basis`: `human-answer` when the human picked; `standing-authorization`
     when you took your own recommendation under the human's standing instruction;
     `agent-own-call` when an agent decided within its role without asking;
   - `confidence` and `confidence_why` whenever `basis` is not `human-answer`;
   - `reversible`, with the levels' examples in mind (`easy` only when nothing merged or
     released depends on it);
   - `rationale`: why the pick beat each alternative.
3. `specfuse pm decisions check --initiative <INIT>` must exit 0 before the commit.
4. In the registry, goal file or PLAN.md, link the id (`D-NNN`) instead of restating it.

**Component agents' decisions.** A component agent records its own calls in its feature's
PLAN.md. When you review or arm a gate, carry each new qualifying PLAN decision into the log
(`decided_by: component-agent`, `basis: agent-own-call`, `refs` naming the PLAN.md), and
replace the PLAN entry's prose with a link to the id when the PLAN is yours to edit.

If two writers picked the same id, git reports an add/add conflict on `D-NNN.json`: take the
next id for yours; never renumber a committed decision.

## Step 3 — When the human questions a decision

Questions arrive mostly as chat in this session, sometimes as a `decision-review` issue
(the page's "File a decision-review issue"; `gh issue list -l decision-review` whenever you
work on the initiative). However it arrives, it is a review:

1. Add a `reviews` entry to the decision: `opened`, `kind` (`clarify` or `change`),
   `channel` (`session`, or `issue` with `issue: owner/repo#N`), `ask` verbatim,
   `outcome: open`; set the decision's `status: under-review`. Commit.
2. Answer in plain English (on the issue when there is one): what was decided, why, and what
   each alternative would cost now.
3. A clarification: record `answer`, `outcome: explained`, `closed`; status back to
   `active`. Close the issue.
4. A change: say what it affects (units, money, merged work, other decisions) and act only
   after the human confirms. Then the old decision becomes `superseded` with
   `superseded_by`, a new decision `supersedes` it with `basis: human-answer`, and the review
   closes `changed`. If, having seen the cost, the human keeps the decision, it closes
   `kept` and the status goes back to `active`.
5. `specfuse pm decisions check --initiative <INIT>` exits 0; commit.

## Step 4 — Before the initiative closes

The poller holds `in_progress → done` while a decision is `under-review`. Answer every open
review first. `specfuse pm decisions check` must exit 0 at close.

## Verification

- `specfuse pm decisions check --initiative <INIT>` exits 0 after every change to the log.
- Every decision recorded in this session also appears in the log (re-read the folder; do not
  trust session memory).
- No decision file was edited in place to change what was decided: a change is a new
  decision that supersedes the old one.
