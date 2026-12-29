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

## The merge-ready notice and auto-merge

Both run from the supervisor's pass ([`supervisor.md`](supervisor.md)), on one check per open
pull request of an implementation feature: not a draft, every check completed green, and the
loop's latest terminal-judge record says `met` with the judge neither disagreeing nor
lowering it.

- **Merge-ready notice.** Every such pull request is reported once (per head commit): ready
  to merge, with whether its repo is under its thresholds. It needs no configuration and
  merges nothing.
- **Auto-merge.** Only for a repo listed in `project/merge.yml` with `auto_merge: true` and
  every threshold, only for features whose autonomy is `auto`, and only while
  `specfuse pm trust --since <since>` keeps the repo under all of them. It uses GitHub's own
  auto-merge (`gh pr merge --auto --<method>`): GitHub merges once branch protection is
  satisfied, so a repo that requires a review still waits for one, and no workflow or token
  with merge rights is added. Each pass re-checks: a breach, the repo taken out of the file,
  or `specfuse pm stop` cancels auto-merge (`--disable-auto`) on the pull requests it enabled
  and tells you. Those are kept in `.specfuse-run/merge/auto-merge.json`.

```yaml
# project/merge.yml
repos:
  acme/api:
    auto_merge: true
    merge_method: squash          # squash | merge | rebase
    thresholds:                   # every one required: no defaults
      since: 2027-01-15
      min_closes_judged: 20
      max_disagreement_rate: 0.05
      max_human_overrides: 0
      max_regressions: 0
```

Truly unattended merges on a repo also mean relaxing its required reviews in GitHub; that is a
setting you change deliberately, never something the orchestrator does.
