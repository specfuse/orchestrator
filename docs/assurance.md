# What an initiative owes before it is `done`

`done` used to mean that every feature in the graph was done, and the graph held only what
the decomposition happened to plan. Work shipped without its test plan, its product doc or an
end-to-end journey, and nothing noticed until someone went looking. So an initiative records,
at intake, an **assurance tier**. The tier names the deliverables the initiative **owes**, the
PM plans a closing feature for each, plan review shows what nothing covers, and `done` is
refused while an owed item is neither delivered nor waived by a person (#274).

A project that does not use it sees no change: an initiative with no tier owes nothing, unless
the project makes a tier mandatory.

## The tier and what it owes

The tiers are the project's, in `project/planning.yml`:

```yaml
assurance:
  required: false      # true: every initiative records a tier before its plan is approved
  tiers:
    full: [scenarios, product_doc, test_plan, e2e_journey, test_execution, explainer]
    light: [scenarios, product_doc, test_plan, explainer]
    minimal: []
```

Without the section these three are the defaults. Item names are the project's own
(lowercase, `_` between words); the defaults are only names.

On the registry, the tier is chosen at intake. When in doubt between two, take the higher one;
lowering it later is a waiver of what the higher one owed, not an edit.

```yaml
assurance:
  tier: light
  owed: [scenarios, product_doc, test_plan, explainer, runbook]   # optional: the tier's, plus any added
  delivered:                         # owed items produced outside the graph
    - item: scenarios
      ref: acme/specs#88             # where it is: a pull request, an issue, a path
  waivers:                           # a person's decision not to deliver one
    - item: explainer
      by: "Dana (product owner)"     # a person, never an agent
      at: "2026-12-10"
      reason: "no audience outside the team yet; revisit at the next release"
      answer_ref: "INIT-2026-0040#needs_human/explainer"   # optional: where they said it
```

`owed` may add items; leaving out one of the tier's is a finding until it is waived.

## Planning: closing features

`task-decomposition` Step 4c reads the tier. For each owed item it either finds it already
delivered outside the graph (`delivered`, with a `ref`), marks the feature that produces it
(a `qa_authoring` delivers the test plan, a `qa_execution` the test execution), or plans a
closing feature for it, with `delivers` on the entry:

```yaml
feature_graph:
  - id: F06
    type: implementation
    depends_on: [F01, F02]
    assigned_repo: acme/e2e
    delivers: [e2e_journey]
```

An item delivered by an entry is **planned** until the entry is done, then **met**.

## Plan review

`specfuse pm evidence --initiative <INIT> --check --from-plan` warns about each owed item that
nothing covers, and with `--approval` refuses the plan until each is planned, delivered or
waived. `--markdown` prints the plan's `## Assurance` section: the tier, and each owed item
with its status (`met`, `planned`, `missing`, `waived`) and what covers it.

## The `done` gate

`specfuse pm transition --initiative <INIT> --to done` refuses while an owed item is not met
or waived, naming each. The poller, which closes an initiative when every feature is done,
holds it in `in_progress` instead and prints what is owed. An item is met when:

- a graph entry that `delivers` it is done (its feature issue is `state:done` or closed; offline,
  the event log's last label for it says `state:done`); or
- `assurance.delivered` records it with a `ref`.

A waiver needs `item`, `by`, `at` and `reason`. One missing any of them waives nothing and is
reported. The PM records a waiver only from the person's own words, and never writes one of
its own.

## Seeing it

```
specfuse pm assurance [--initiative ID] [--json]
```

lists each initiative's tier and owed items with their status. It exits 1 when an item has
nothing covering it, a waiver is malformed or a tier is unknown.

## Where it is written

- `specfuse/orchestrator/assurance.py`: the policy, the evaluation, the CLI.
- `evidence.py` (plan review), `transition.py` and `poller.py` (the `done` gate).
- `shared/schemas/feature-frontmatter.schema.json`: `assurance` on the registry, `delivers` on
  a graph entry.
- `task-decomposition` Step 4c, `plan-review` §"Assurance", `agents/pm/CLAUDE.md` §"Role-specific
  verification".

## A registration made after the fact

An initiative registered after its work was done (a catch-up of work delivered outside
dispatch, a retroactive registration) records its `assurance` block like any other: the `tier`,
and what is already `delivered` with a `ref`. What it still owes, typically the run of a test
plan authored during the catch-up, then shows in `specfuse pm assurance` and holds the close,
instead of living in the registry's prose where nothing can see it (#302).
