# Shared schemas

Machine-readable contracts that every agent reads from and writes to. The prose rules around these contracts (who emits what, when to escalate) live in `/shared/rules/` and the per-role `CLAUDE.md` files; this directory is the data contract only.

## Contents

- `event.schema.json` — one entry in a feature's JSONL event log (`/events/FEAT-YYYY-NNNN.jsonl`). Architecture §7.3.
- `events/` — per-event-type payload schemas, applied additively by `specfuse validate-event` on top of `event.schema.json`. See `events/README.md` for conventions. `events/task_completed.schema.json` carries the optional `payload.close` (`{verdict, judged, judge_disabled, source: loop|human|pm}`): the loop's close verdict behind a completion, from which `specfuse pm status` marks a feature that is done without a `met` close (#229).
- `feature-frontmatter.schema.json` — YAML frontmatter on each `/features/<id>.md`. Architecture §3 and §6.1. Declares the planning fields (`task_graph`, `feature_graph`, `next_step`) and composes the mint contract below by `$ref`. `next_step.needs_human` is the structured list of what a person owes (`what`, `do`, `level: stops|call`, `since`); coordinators read it instead of `summary`/`blocking_on` prose, and `validate-frontmatter` warns when `owner: human` comes without it. `next_step.blocked_by` types what the step waits for outside the initiative (`{ref, kind: issue|pr|release, until: closed|merged|published, note?}`); the poller moves cleared entries to `blocked_by_cleared` and hands the step to `pm-agent` (#206). A `needs_human` item may carry a stable `id`; `specfuse pm answer` records the person's reply verbatim as `answer: {text, at, via}` and moves the item to `needs_human_answered`, which a loop field cites as `<INIT>#needs_human/<id>` (#212). Both histories live in the root `history` block, which is kept when `next_step` is removed at `done` or `abandoned`. So does `history.standing_authorizations`: the human's standing instructions, recorded verbatim by `specfuse pm answer standing` with a closed `scope` (one value, `re-arm-non-code-failure`), revoked and kept by `specfuse pm answer revoke`, cited as `<INIT>#standing/<id>` (#212). A graph entry may carry `regen` (a regeneration planned as its own entry: groups, specs commit, acceptance) and `needs_regen` (the regenerated groups a feature waits for), and a `blocked_by` entry may name the graph entry it is reported against in `feature` (#228, [`docs/regeneration-gate.md`](../../docs/regeneration-gate.md)).
- `feature-mint.schema.json` — the mint contract: `correlation_id`, `state`, `involved_repos`, `autonomy_default`, written by the specs agent at mint. **Core-owned**: a byte-identical vendored copy of `specfuse/specfuse` `methodology/schemas/feature-mint.schema.json`. Do not edit it here — change core, then re-copy; core's drift test fails while the two differ.
- `decision.schema.json` — one decision in an initiative's decision log, one file per decision at `/features/<INIT>-decisions/D-NNN.json`: the question, every viable option, the recommended and chosen one, who decided and on what basis, the rationale, `reversible`, confidence when no human saw it, and the human's reviews. `specfuse pm decisions check` validates the files and the rules that span them, including `answer_ref`, which points a `human-answer` decision at the recorded answer and a `standing-authorization` decision at the standing authorization. Format, inclusion rule and process: `docs/decision-log.md` (#164).
- `override.schema.json` — one record under `/overrides/`. Architecture §9.3.
- `template-coverage.schema.json` — per-component-repo `.specfuse/templates.yaml` declaration file. Consumed by the PM agent's template-coverage-check skill at plan time. Architecture §9.2; stub protocol at Phase 2, replaced by a live generator query in Phase 5.
- `labels.md` — GitHub issue label taxonomy (state, type, autonomy). Not a JSON Schema: GitHub labels are not structured data the agents parse programmatically from a file, but they are a contract nonetheless.
- `examples/` — one valid instance of each JSON schema, used both as human reference and as regression fixtures for the validator.

## Versioning

Schemas are versioned with the orchestration repo itself. There is no independent version field on schema files — git history is the version history. A change to a schema is a commit like any other, and agents that consume it run against whatever the repo's current HEAD is.

Reasoning: the agents are tightly coupled to the orchestration repo they boot against; there is no publish/subscribe boundary that would justify independent schema versions. Adding one would create drift between the schema field and the git state with nothing useful bought in exchange.

If a schema change is breaking for historical data (e.g. renaming a required field), the migration is a separate commit that rewrites existing `/events/` and `/features/` files to match; events are append-only in normal operation but not immutable across schema migrations.

## Validation

Every `.schema.json` file is valid JSON Schema draft 2020-12. Validate with any draft-2020-12 capable tool, e.g.:

```sh
npx ajv-cli@5 compile --spec=draft2020 -s shared/schemas/event.schema.json
npx ajv-cli@5 validate --spec=draft2020 \
  -s shared/schemas/event.schema.json \
  -d shared/schemas/examples/event.json
```

Running the same validation pair for each schema/example under `examples/` is the minimum regression check before landing a schema change.
