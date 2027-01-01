# The QA inbox: regressions and findings, routed before an initiative closes

The QA agent never files work on a component repo. What it finds goes into the orchestration
repo's inbox, one file per item, and the PM routes each file. Until a file is routed, the
initiative it belongs to cannot close (#302).

## The two kinds of artifact

| Folder | Written when | By | Template |
|---|---|---|---|
| `inbox/qa-regression/` | a test of an authored plan failed when run | `qa-regression` | `shared/templates/qa-regression-issue.md` |
| `inbox/qa-finding/` | reading the implementation against the spec while authoring a plan found a defect | `qa-authoring` Step 5a | `shared/templates/qa-finding.md` |

An artifact belongs to the initiative named by its `correlation_id_feature` (else its
`found_by`, else the `INIT-YYYY-NNNN` its file name starts with).

## Routing: the disposition

The PM ([`qa-inbox-routing`](../agents/pm/skills/qa-inbox-routing/SKILL.md)) proposes an
outcome for each artifact to the person, records their answer with `specfuse pm answer`, and
adds the outcome to the artifact's front matter:

| `disposition` | Also needs | Means |
|---|---|---|
| `feature` | `feature: FNN`, an entry of the initiative's `feature_graph` | a fix feature was added to the graph; it holds the close until it is done |
| `deferred` | `answer_ref: <INIT>#needs_human/<id>` | the person decided it waits for a later initiative |
| `rejected` | `answer_ref: <INIT>#needs_human/<id>` | the person decided it is not a defect |

A deferral or a rejection is always the person's, cited by the recorded answer; the PM never
writes one they did not give. The artifact's body is never edited, and a routed artifact is
kept.

## Resolved regressions (#313)

A regression the QA agent has already resolved needs no disposition. When the initiative's
event log holds a `qa_regression_resolved` for the artifact's implementation feature and test
(`regressed_implementation_task_correlation_id`, `test_id`), and no `qa_regression_filed` for
them after it, `specfuse pm inbox` lists the artifact `resolved`, with the resolving commit
(`resolving_commit_sha` in `--json`), and it does not hold the close. A failure after the
resolution (a later `qa_regression_filed`) opens it again, whatever disposition the file holds:
it has to be routed again. The event log is the record; no disposition value mirrors it.

## The hold

An artifact that is not resolved and has no disposition, or has one that does not hold (a `feature` not in the graph,
a deferral without an `answer_ref`, an unknown value, no readable front matter), is **open**.
While an initiative has an open artifact:

- the poller leaves it `in_progress` and says which files hold it;
- `specfuse pm transition --to done` refuses.

```
specfuse pm inbox                                # every initiative's artifacts
specfuse pm inbox --initiative INIT-2026-0040    # one initiative; --json for the list
```

Exit 0 when nothing is open, 1 when something is, 2 on a usage error.

## Adopting it

Upgrading to a version with this hold makes every existing artifact under
`inbox/qa-regression/` count. Run `specfuse pm inbox` after the upgrade: each `open` line is a
regression or finding that was never routed, and the initiative it names will not close until
the PM routes it. Findings filed earlier as plain issues on a component repo are outside the
inbox: route them by adding a fix feature to the graph, or write a `qa-finding` file for each
so the person can defer or reject it.

An owed run of the authored plan is not an inbox artifact: it is an assurance item
([`assurance.md`](assurance.md)).
