# PM agent — receive-handoff skill (v0.8)

> v0.8 (#277): §"Two ways an initiative is minted" says that an initiative minted on the specs side is supported, how it coexists with this skill, and who writes the registry before `planning`.

## Purpose

Receive a handoff manifest published by a specs repo, mint the `INIT-YYYY-NNNN`, and create the initiative registry entry from it.

This is the **consumer half of the specs seam**. The producer half (`prepare-handoff`, in the specs repo) composes the manifest and stops: it writes one artifact inside its own repository and mints nothing. Everything that lands in this repo is written here, by this skill.

## Why the seam is shaped this way

Through `specfuse-authoring` 0.20.x the producer did both halves: it wrote `/features/<id>.md` into this repo through a sibling filesystem path, and picked the correlation ID by globbing that directory for the highest ordinal.

Both were wrong in ways that only show up across repos.

- **The write** violated this repo's own invariant that it is *a SOURCE, never a target*. It also required a specs repo to hold write access here, and to know this repo's on-disk location — the dependency inversion `specfuse/authoring#26` exists to remove.
- **The mint** was a distributed counter read over another repo's working tree. The producer's own output documented the race it could not avoid: *"if the push is rejected, re-run."* A counter with one writer has no race to document.

Resolved in `specfuse/authoring#79` and `#117`: **the producer produces, the receiver registers.** The manifest is a one-way artifact, and this repo is the only writer of its own registry.

## Two ways an initiative is minted

Both are supported, and one initiative goes through exactly one of them (#277):

| | Minted here (this skill) | Minted on the specs side |
|---|---|---|
| Who mints the `INIT-` | the PM, from this repo's `/features/` (Step 2) | the specs side's intake (`initiative-intake` on the dossier-only path), which writes `/features/<INIT>.md` in this repo |
| When | on receipt of a `FEAT-`-keyed handoff manifest, specs already validated | at intake, before the specs exist |
| The registry starts at | `planning` (Step 4) | `drafting` |
| The manifest | is keyed `FEAT-…`; this skill reads it | is keyed `INIT-…`; this skill stops (Step 1b), and `task-decomposition` reads it at planning entry |

**Who writes the registry before `planning`.** On the specs-side path the specs side owns the registry through `drafting → validating → planning`: those entry transitions are the specs agent's ([`/shared/rules/state-vocabulary.md`](../../../../shared/rules/state-vocabulary.md) §"Feature states"), written with `specfuse pm transition` so each records `feature_state_changed`. The PM does not write a registry it did not mint while it is in `drafting` or `validating`: no `feature_graph`, no `next_step`, no state. From `planning` on the PM owns it, exactly as for one it minted: `task-decomposition` reads the `INIT-` manifest, drafts the graph, and moves the initiative to `plan_review`.

**The two never both apply.** A manifest keyed by an `INIT-` that has a registry here is the specs-side path: confirm the entry and stop. One keyed by an `INIT-` with no registry here is an escalation (the specs side minted an initiative this repo never received), never a reason to mint again. One keyed `FEAT-` is this skill's.

## Scope

In scope:

- Reading a handoff manifest at a path the operator supplies, and the dossier it names when one exists.
- Minting the next `INIT-YYYY-NNNN` from **this** repo's `/features/` — the only registry this skill reads or writes.
- Creating `/features/INIT-YYYY-NNNN.md` from `shared/templates/feature-registry.md`, recording the manifest as the initiative's spec provenance.
- Validating the result before it is written.

Out of scope:

- **Decomposing the initiative into features.** That is `task-decomposition`, after `planning`. This skill records the manifest's component inventory as the *input* to that, and infers nothing from it.
- **Editing anything in the specs repo.** Including the dossier: flipping the idea to `minted` is the specs repo's own act, and this skill prints what to run rather than reaching across.
- **Re-validating the specs.** They were authored and validated upstream under gates; re-running validation here would duplicate an oracle this repo does not own.

## Procedure

### Step 1 — Read the manifest

Take the manifest path from the operator. Read §1 (identity, including the authoring feature id), §3–§6 (operations, async surface, entities, cross-domain dependencies) and §9 (the consumer-repo hint).

If the path does not resolve, STOP and say so. Do not search for it: a manifest is published deliberately, and guessing which file was meant is how the wrong initiative gets minted.

### Step 1b — Run the contract's mechanical gates

Fetch the specs repo, then:

```sh
specfuse pm handoff check --manifest <path>
```

It checks what `project/specs-handoff-contract.md` makes the consumer's job, every time and without judgment: every section present, in order, and not blank (empty is the section's empty marker); a §1 correlation ID matching the filename and a Source commit; §7 lists no open spec-level blocker; and the manifest is **fresh** (its Source commit is the specs repo's default-branch head, or every commit since touches none of the contract's `Freshness inputs:`, or, when it names none, only the paths it exempts).

**An `INIT-` correlation ID means there is nothing to mint.** The check accepts a manifest keyed by `INIT-YYYY-NNNN`: on the dossier-only intake path the specs side's `initiative-intake` minted the initiative and wrote its registry entry before the manifest existed. Confirm `/features/<that INIT>.md` exists and STOP: this skill does not apply, and the manifest is read at planning entry (`task-decomposition`). If the entry does not exist, escalate: the manifest names an initiative this repo never registered.

Exit `0` on a `FEAT-` manifest: go on. That includes a keyed `FEAT-<KEY>-YYYY-NNNN`, which a specs repo with a project key mints (`rules/correlation-ids.md`); the key belongs to the specs repo and never reaches the `INIT-` minted here. Exit `1`: **STOP before minting** and give the operator the findings. A missing or blank section, or a bad header, goes back to the producer; a stale manifest needs `/prepare-handoff` re-run; open §7 blockers must be resolved in the specs repo first. Do not repair the manifest, infer a missing section, or register "provisionally": no silent re-derivation, and an `INIT-` id is not reusable. Read only: the check writes nothing in either repo.

### Step 2 — Mint the ordinal

Glob `/features/INIT-{currentYear}-*.md` in **this** repo. Take the largest `NNNN`, add one; `0001` when there is none. Per-year-resetting, per `correlation-ids.md`.

One writer, one registry, no race.

### Step 3 — Derive `involved_repos` from the manifest, and confirm it

The manifest's §9 Tier-B hint names the generation groups and the consumer repos they target. Propose that set; **the operator confirms or corrects it before anything is written.** The hint is advisory in the contract, and an initiative dispatched at the wrong repos is expensive to unpick.

### Step 4 — Write the registry entry

`/features/INIT-YYYY-NNNN.md`, from `shared/templates/feature-registry.md`:

```yaml
---
correlation_id: INIT-YYYY-NNNN
state: planning
involved_repos:
  - <confirmed in Step 3>
autonomy_default: <the operator's choice>
feature_graph: []
next_step:
  summary: Decompose the manifest's component inventory into per-repo features.
  owner: pm-agent
  updated: <today>
specs_source: <manifest path, repo-relative in the producing specs repo>
specs_authored_by: <the manifest's §1 Correlation ID: FEAT-YYYY-NNNN, or FEAT-<KEY>-YYYY-NNNN in a keyed specs repo>
---
```

**`state: planning`, not `drafting`.** The specs exist and were validated before this entry did; `drafting` and `validating` are transitions this initiative has no work left in. Skipping them is the point of spec-before-mint, not a shortcut around it.

`state: planning` makes `next_step` required — see the root `allOf` in `feature-frontmatter.schema.json`. It is an object (`summary`, `owner`, `updated`), not a string, and `owner` is a **closed enum**: `human`, `specs-agent`, `pm-agent`, `component-loop`, `qa-agent`, `qa-dispatcher`, `runner`, `merge-watcher`. `pm` is not a member — Step 5 catches it, which is the point of validating before the write.

If decomposition must wait for something outside the initiative — a generator bug or release, another repo's PR the specs depend on — say so in `blocking_on` and record each one as a typed `blocked_by` entry beside it (`{ref: owner/repo#N, kind: issue|pr, until: closed|merged}` or `{ref: owner/repo@<version or glob>, kind: release, until: published}`), per [`CLAUDE.md`](../../CLAUDE.md) §"Output artifacts" (**Next step**). The poller hands the step back to `pm-agent` once every one has cleared; nobody polls them by hand.

`specs_source` and `specs_authored_by` are written **together or not at all**; the schema's `dependentRequired` enforces it, because half a provenance record is worse than none.

### Step 5 — Validate before committing

```sh
specfuse validate-frontmatter --file features/INIT-YYYY-NNNN.md
```

A schema failure here is a hard error — do not commit a registry entry that does not validate.

> **Version floor.** `specs_source` and `specs_authored_by` were added to `feature-frontmatter.schema.json` for this skill. The CLI validates against the copy **vendored into the core wheel**, not against this repo's copy, so a core release carrying them is required before Step 5 passes. Until then the validator reports them as unevaluated properties. That is a real failure, not a warning to route around: if you hit it, the receiving side is ahead of the installed core.

### Step 6 — Start the event log

Append the initiative's first event to `/events/<root_correlation_id>.jsonl` (the new `INIT-YYYY-NNNN`), in the same commit as the registry entry:

```json
{"timestamp":"<UTC now, ISO-8601 Z>","correlation_id":"INIT-YYYY-NNNN","event_type":"initiative_created","source":"pm","source_version":"<the PM role version>","payload":{"initiative_title":"<the manifest's §1 title>","involved_repos":["<as confirmed in Step 3>"],"autonomy_default":"<as in the entry>","correlation_id":"INIT-YYYY-NNNN"}}
```

Validate it with `specfuse validate-event --file <the event file>` and append only on exit `0`, per [`verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §3. The payload shape is [`initiative_created.schema.json`](../../../../shared/schemas/events/initiative_created.schema.json), the same event `initiative-intake` emits on the dossier path, so a reader of the log need not know which path created the initiative.

### Step 7 — Check delivery readiness

Run [`../readiness-check/SKILL.md`](../readiness-check/SKILL.md) on the new initiative, `--stage plan`, with the areas the manifest's operations, async surface and §9 groups need. Present the report. Registering the initiative does not wait on it, but planning does: when the recommendation is `wait`, or the human goes ahead with risks, record the human's call as that skill says before `task-decomposition` starts.

### Step 8 — Tell the operator what is left

This skill does not touch the specs repo. Print:

> Registered `INIT-YYYY-NNNN` from `<manifest>`.
> In the specs repo, flip the idea's dossier and backlog row to `minted` with this
> ID — or to `delivered` if no component repo will implement it.
> Readiness: <go | go-with-risks | wait>, from `specfuse pm readiness --stage plan`.
> Next here: `task-decomposition` reads the manifest's component inventory.

## Anti-patterns

- **Writing into the specs repo.** The inversion this skill exists to remove, in the other direction. Print instructions; do not reach across.
- **Inferring `involved_repos` without confirmation.** The Tier-B hint is advisory in the contract and says so.
- **Minting before the manifest is read.** An `INIT-` id is not reusable. Resolve and read first, mint second — the same ordering `initiative-intake` uses.
- **Re-validating the specs.** They passed upstream under gates. Repeating that here claims an oracle this repo does not own, and a disagreement between the two would have no owner.
