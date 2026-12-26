# The size of an implementation feature, bounded at decomposition

`task-decomposition` had no rule about how large one feature may be, and the first Backend
feature of an initiative tended to take the whole API surface. In two initiatives that
feature had 21 and 33 work units across 3 to 4 gates. The two took 18 of 33 loop escalations
between them, one ran 21 hours, and every dependent feature waited for the whole feature to
merge. When one gate was merged alone to unblock a dependent, the merge watcher read it as
the feature's completion. Fix features of up to 7 work units closed with no escalation and no
retry.

The answer (#226): the PM **estimates each implementation feature at decomposition**, on the
graph entry; the **project sets a bound**; a feature above it is **split along the dependency
seam**, so each dependent hangs off the slice it needs; and at plan review the plan **shows
the estimate per feature and warns above the bound**, where the human may accept a larger
feature with a reason.

## The estimate, on the graph entry

On an entry of `feature_graph` (or `task_graph`), in the registry and in the plan file's YAML
block:

```yaml
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
    size:
      work_units: 9
      gates: 2
      operations: 6
      surfaces: 3
      basis: "6 operations of the orders API, 3 hand-written handlers, tracer and close"
```

| Field | Meaning |
|---|---|
| `work_units` | Estimated work units of the loop feature. Required. |
| `gates` | Gates those work units imply. Required. |
| `operations` | Spec operations (and async messages) the feature covers. Optional. |
| `surfaces` | Hand-written surfaces it touches: what the generator does not produce (overrides, handlers, migrations, screens). Optional. |
| `basis` | How the estimate was reached, in one line. Optional. |
| `accepted` | `{reason, answer_ref?}`: the human's acceptance of a feature kept above the bound. See below. |

The field is optional and additive: registries without it validate as before. Every
`implementation` entry is expected to carry it; an entry of another type may.

## The project's bound

In the orchestration repo's `project/planning.yml`, seeded by `specfuse pm init` (and by
`specfuse pm upgrade` when missing, never overwritten) from `shared/templates/planning.yml`:

```yaml
feature_size:
  max_work_units: 12
  max_gates: 2
```

A feature is above the bound when **either** number is exceeded. When the file, the block or
a value is missing, the default applies: **12 work units, 2 gates**, the suggestion of the
retrospective the rule comes from. A malformed value (not a whole number of 1 or more) is
reported as a warning and the default applies.

## Splitting along the dependency seam

The seam is where the feature's consumers part. `task-decomposition` Step 5a cuts there:

1. List the feature's operations (or surfaces).
2. For each, write down its consumer set: the downstream features of this graph that need it
   before they can start or run.
3. Group the operations by consumer set: one slice per consumer set. Operations nothing
   downstream consumes form a slice of their own.
4. What two or more slices need (an entity, a migration, an authorization rule) is a shared
   foundation: its own slice, first, which the others depend on.
5. Each slice is an implementation feature with its own evidence, QA pairing and `size`.
6. `depends_on` points at the slice, not the whole: each dependent names only the slice or
   slices whose operations it consumes.

A slice still above the bound is cut the same way. A surface with no seam (one state
machine, or one single consumer for everything) is left whole, with the reason in `basis`:
cutting it elsewhere only adds merge order. That case goes to the human.

## Accepting a larger feature

Keeping a feature above the bound is the human's decision. At plan review:

1. **Phase A raises one `needs_human` item per entry** above the bound that is not accepted,
   with a stable id (`feature-size-f01`), `level: stops`, and the estimate, the bound and the
   features that wait for it in `what`.
2. **The human answers**: split it (and where), or accept it as it is and why.
3. **The PM records the reply verbatim**:
   `specfuse pm answer --initiative <INIT> --id feature-size-f01 --via chat --text-file <file>`.
4. **The entry carries the acceptance**, in the plan's YAML block:

   ```yaml
   size:
     work_units: 21
     gates: 3
     accepted:
       reason: "the surface is one state machine and cannot be cut"
       answer_ref: "INIT-2026-0035#needs_human/feature-size-f01"
   ```

Only the `reason` is required for the feature to count as accepted. An accepted entry with no
`answer_ref` is a warning: the human may have written the reason in the plan file themselves,
and the PM then records their words and adds the reference. An `answer_ref` that is given
must be an answered `needs_human` item of this initiative; a standing authorization
(`<INIT>#standing/<id>`) is refused, as for [`close_judge`](close-judge.md).

## The check

It is part of `specfuse pm evidence` ([`default-branch-evidence.md`](default-branch-evidence.md)),
which plan-review already runs at each of its points. Above the bound is a **warning with an
explicit acceptance**, not a refusal of the plan under review:

| Case | `--check` | `--check --approval` |
|---|---|---|
| An implementation feature with no `size` (plan not yet approved) | warning | warning |
| A feature above the bound, not accepted | warning | **exit 1** |
| A feature above the bound, not accepted, that other features depend on | a second warning naming them | the same warning |
| A feature above the bound, accepted with a reason, no `answer_ref` | warning | warning |
| A feature above the bound, accepted, `answer_ref` resolves | nothing | nothing |
| A malformed `size`, or `accepted` without a `reason` | exit 1 | exit 1 |
| An `accepted.answer_ref` that is a standing authorization, names another initiative or does not resolve | exit 1 | exit 1 |
| With `--from-plan`: no "Feature size" section, or one that does not name an implementation feature | warning | **exit 1** |

- `--approval` is the run the PM makes just before the human approves the plan:
  `specfuse pm evidence --initiative <INIT> --check --from-plan --approval`.
- `--markdown` prints the plan's generated sections: "How the graph was derived",
  "Environment", "Close judge", then "Feature size".
- `--json` adds `size_bound` (`{work_units, gates, source}`; `source` is `default` or
  `project/planning.yml`) and `size`: one row per implementation entry, `{id, type,
  assigned_repo, recorded, work_units, gates, operations, surfaces, basis, over, dependents,
  accepted, reason, answer_ref, confirmed}`. `over` lists which of `work_units` and `gates`
  exceed the bound; `dependents` the entries that depend on it directly; `confirmed` is true
  when the `answer_ref` resolves.
- The text report gains one `size:` line per implementation feature.

As for the other checks, a plan approved earlier is reported and exits `0`, unless
`--strict`; it is not warned about missing estimates.

## The plan's "Feature size"

The plan file shows the estimates after "Close judge" and before its graph block:

```markdown
## Feature size

The estimated size of each implementation feature (#226), against the project's bound of 12
work units and 2 gates per feature (`project/planning.yml`). A feature above the bound is
split along the dependency seam, so each dependent waits only for the slice it needs, or the
human accepts it as it is, with a reason.

- **F01** (`acme/api`, implementation): 21 work units over 3 gates (14 operations, 6 hand-written surfaces) — 14 operations of the orders API, 6 hand-written handlers. **Above the bound** (21 work units > 12, 3 gates > 2). F02, F03 depend on it and wait for the whole feature. Not accepted: split it along the dependency seam, or accept it with a reason.
- **F04** (`acme/web`, implementation): 7 work units over 1 gate.
```

The fields are canonical; the section is their rendering.

Code: `specfuse/orchestrator/feature_size.py` (the bound, the check and the plan section,
called by `evidence.py`). Skills: `agents/pm/skills/task-decomposition` (Step 5a) and
`agents/pm/skills/plan-review` (§"Feature size").
