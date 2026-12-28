# Running approved initiatives unattended

The goal: once the human has approved an initiative's plan, the orchestrator drives it to done
with the human involved only where a decision is needed. Not "no human": the human's time
goes to decisions, not to driving. Tracking issue: #248.

This page records where the human is on the path today, what of that is judgment and what is
waiting, and the order in which the waiting is removed.

## Where the human is today

### By design

| Touchpoint | Why the human |
|---|---|
| Plan approval | The plan is the human's commitment. **Stays human.** |
| Starting the drivers | `specfuse runner` runs one initiative per invocation, started by hand; the QA dispatcher and the poller run separately. Nothing drives every approved initiative. |
| Arming each gate | Under the default `review` autonomy every gate stops until `specfuse runner --approve`, including gates that ran exactly to plan. |
| Unblocking a unit | `blocked_* → ready` is the human's transition. Standing authorizations (#212) cover one class only: re-arming after a failure that is not the code's fault. |
| Closing a QA run | A `qa_execution` task produces no PR, so `in_review → done` is the human's (#150), including all-pass runs. |
| Merging | Every merge is human, whatever the task's autonomy (architecture §10: auto-merge deferred until the QA loop is trusted). |
| Regeneration | The generator hand-off (#228) waits on whoever owns the generator. |

### By what blocks

In one consumer project, the agents of 36 orchestrator-dispatched features blocked 38 times:
about one block per feature. Read by cause (approximate; one reading of the block reasons):

| Cause | Share | Can an agent settle it alone? |
|---|---|---|
| The plan contradicts itself or the repo (a deliverable an earlier unit removed, a criterion the code already meets, a value the deployed config does not use) | ~11 | Not without bounds: the easy resolution weakens the criterion, which the rules forbid. Within the approved brief, the PM can (#252). |
| A spec or generator change is needed (fixing a build means editing generated code; the spec disagrees with live behaviour) | ~8 | No path today (#256). |
| The environment (database not migrated, a container missing, an identity-provider redirect, a live host refusing auth) | ~9 | Mostly, once a check can apply its known fix (#253) and the retry is pre-authorized (#252). |
| Tooling defects | 3 | Fixed. |
| Real product defects | 2–3 | They belong on the regression path, not with the human. |
| Housekeeping (merge main, a dependency audit, a done clause with no test) | 3 | Partly. |

The terminal judge disagreed with the close's own verdict on 7 of 49 judged closes and lowered
it on 5. That rate is the trust measure auto-merge should wait on (#255).

## What stays human

Plan approval; questions only the spec owner can answer; plan contradictions beyond what the
PM may settle under a standing authorization; merges to repos the operator has not opened to
auto-merge; releases.

## The order

Each step is usable on its own, and each removes waiting without removing judgment.

1. **Limits and a stop switch** (#249). Per-initiative cost and wall-clock limits, a cap on
   concurrent feature loops, `specfuse pm stop`. A prerequisite for anything unattended.
2. **One supervisor** (#250). `specfuse supervise` drives every approved initiative: poller,
   runners, QA dispatcher, resumable from repo state, and notifies only on a stop that needs
   the human, once.
3. **Auto-arm on plan** (#251). An opt-in, confirmed at plan review: when a gate ran on plan
   and the arm predicate passes, the runner arms the next gate itself. Off-plan gates still
   stop.
4. **Preflight remedies** (#253). A check may name one command that fixes what it found; only
   the re-check decides.
5. **Two more standing-authorization scopes** (#252). Retry after an environment fix; the PM
   re-plans a contradicted unit within the approved brief, records the decision, and the
   human reviews it after the fact.
6. **Close all-pass QA runs** (#254) without the human.
7. **A spec and generator path** (#256). A spec- or generator-blocked unit becomes a drafted
   spec PR and, on merge, a regeneration and a re-arm. Feature-sized.
8. **Trust, then auto-merge** (#255). Measure first (judge disagreement, overridden closes,
   regressions after merge); then auto-merge `auto`-autonomy tasks in listed repos while the
   repo stays under the operator's thresholds. Last, because it should follow evidence.

## When to re-measure

After steps 1–4 have run one initiative: count the stops that reached the human and sort them
by the table above. The goal is that every one left is a decision.
