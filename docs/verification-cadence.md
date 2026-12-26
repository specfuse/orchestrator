# Verification cadence per initiative

A component's full functional suite can take most of an hour. When every feature close of an
initiative runs it, and every re-close at unchanged code runs it again, an initiative with
several features in one repo pays that hour many times for the same assurance. An initiative
can instead run the full suite once per component, at the last close of that component, and
let the other closes run the gate's tests plus the nearby functional areas (#211).

## The policy

In the initiative registry (`features/INIT-YYYY-NNNN.md`):

```yaml
verification:
  full_suite: last-close-per-component    # or every-close
  per_component:                          # optional, per owner/repo
    acme/web: every-close
```

| Mode | Meaning |
|---|---|
| `every-close` | Every feature close of the repo runs the full suite. The default, and the behaviour before the field existed. |
| `last-close-per-component` | Only the last close of the repo in this initiative runs the full suite. The others run the gate's tests plus the nearby functional areas. |

Absent `verification`, or a repo absent from `per_component`, means `full_suite`'s value, and
absent `full_suite` means `every-close`. A project states its default in its coordination
conventions (§11), together with its nightly full run on main, the safety net that catches
within a day whatever an area subset missed.

## Which close is last

Only the orchestrator sees the whole graph, so it computes the answer:

```
specfuse pm verification --initiative INIT-2026-0050 [--json] [--github]
```

For each component repo, among its implementation features that have not closed:

- a feature is **last** when no other remaining feature of the same repo comes after it in
  dependency order, directly or through any chain of features (including features of other
  repos and QA features);
- when several are last (parallel branches: which closes last is not known in advance), each
  of them runs the full suite, so whichever closes last has;
- features already `done` or `abandoned` (from the event log, or GitHub labels with
  `--github`) take no stamp and do not count as later closes;
- when a later feature of the same repo is added, the stamp moves to it the next time the
  command runs;
- a repo whose features have all closed, the last of them abandoned, is reported `uncovered`:
  the full suite may not have run for it in this initiative. Run it by hand or rely on the
  nightly run.

QA features carry no stamp: they have no loop close unit.

The JSON (`--json`) carries `initiative`, `policy {full_suite, per_component}`, `components[]`
(`repo`, `mode`, `features`, `remaining`, `full_suite_at`, `tie`, `uncovered`), `features[]`
(`id`, `type`, `assigned_repo`, `state` open|done|abandoned, `close` full|area|null, `stamp`,
`reason`), `warnings[]` (for example a `per_component` repo outside `involved_repos`) and
`reclose`.

## The stamp

The PM's issue-drafting skill copies each implementation feature's `stamp` into the last line
of its issue body's `## Verification` section, which the loop drafts the feature's close unit
from:

- last close: "Close verification: run the full suite. This is the last close of `acme/api`
  in INIT-…, so the full suite runs here, once for this repo in the initiative. A re-close at
  unchanged code cites the earlier full-suite result …";
- other closes: "Close verification: run the gate's tests plus the nearby functional areas,
  not the full suite. The full suite for `acme/api` runs at the close of F05 …, and nightly
  on main."

The plan-review file shows each feature's close scope for the human, and `specfuse runner`
prints it before it starts a feature's loop. When the stamp moves, the PM updates the issue
body of every open feature whose scope changed.

## Re-closes at unchanged code

A re-close (the close unit runs again on the same tree, for example after a review asked for
nothing but prose) does not run the suite again: it cites the earlier full-suite result for
that tree. Recognising an unchanged tree and reusing its evidence is the loop's job
(specfuse/loop#3840); the orchestrator only says so in the stamp.
