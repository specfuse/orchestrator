# Merge trust

Architecture §10 defers auto-merge "until the QA loop is trusted". This page defines that
trust as numbers the orchestrator already records, and `specfuse pm trust` measures them
(#255, part of #248; see [`autonomous-operation.md`](autonomous-operation.md)). Nothing here
merges anything.

```bash
specfuse pm trust [--initiative ID] [--since YYYY-MM-DD] [--json] [--repos-root PATH]
```

## The measures

Per component repo, over the implementation features of every initiative (or the one named):

| Measure | What it counts | Source |
|---|---|---|
| `closes_judged` | Closes the loop's terminal judge judged. | `judged` events in each feature's loop folder |
| `judge_disagreed` | Closes where the judge's verdict differed from the close's own. | `judged.disagreed` |
| `judge_lowered` | Closes whose verdict the judge lowered. | `judged.lowered` |
| `not_met` | Judged closes whose verdict was not `met`. | `judged.verdict` |
| `human_overrides` | Features closed done by a person or the PM over the loop's verdict. | orchestration log: `task_completed` with `payload.close.source` `human` or `pm` (#229) |
| `regressions` | Regressions QA filed against the repo's features. | orchestration log: `qa_regression_filed` |
| `disagreement_rate` | `judge_disagreed / closes_judged`; null with no judged close. | |

`--since` counts only events at or after a date, so the trend after a change can be read on
its own. A loop folder is read on the feature's branch, else in the repo's main checkout.

## Reading it

A repo earns auto-merge with a record, not a moment: many judged closes, a disagreement rate
near zero and staying there, no human override and no regression over the same period. A repo
with few judged closes has no rate worth reading yet.

## What comes next

The second half of #255 is the gate itself: the operator lists repos and thresholds (for
example a disagreement rate under 5 % over the last 30 judged closes, no override, no
regression); the PM labels `auto-merge-enabled` the PRs of `autonomy: auto` tasks in those
repos while their report stays under the thresholds; a GitHub Action merges once branch
protection is satisfied; a breach turns it off and tells the operator. It is deliberately not
built yet: it should follow this report showing a track record, not precede it.
