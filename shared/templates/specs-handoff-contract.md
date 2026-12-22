# Specs handoff contract

> **Seeded by `specfuse pm init`** (or `specfuse pm upgrade`, when absent) from the
> orchestrator's template `shared/templates/specs-handoff-contract.md` (template version 3).
>
> - **Owner:** this orchestration repo. Edit it here, by PR. `specfuse pm upgrade` creates
>   it only when it is missing and never overwrites it.
> - **Read by the producer:** the `specfuse-authoring` kit's `/prepare-handoff` skill and
>   `handoff-composer` agent read this file from `<orchestrator>/project/specs-handoff-contract.md`
>   and stop when it is absent. They take its section list, formats, freshness rules and hard
>   constraints HC-1 to HC-8 as authoritative.
> - **Read by the consumer:** the PM agent's `receive-handoff` skill, when a manifest is received.
> - **Companion:** [`coordination-conventions.md`](coordination-conventions.md), cited below by
>   section (`conventions §N`).
> - **Upstream copy:** after `specfuse pm upgrade`, the current template ships at
>   `shared/templates/specs-handoff-contract.md`. Diff it against this file to pick up contract
>   revisions.
>
> Lines marked `TODO(project):` are decisions this project must make. The onboarding agent
> (`/onboard`) walks them with the operator. Replace each marker with the decision, or with
> "not applicable" and a reason. Keep section numbers and manifest headings unchanged: the
> producer finds them by number and by name.

**Project revision:** v0.1. Bump it on every change, and say in the PR whether the producer
must change too.

---

## Parties

- **Producer.** The specs repo's authoring plane: the `specfuse-authoring` kit's
  `/prepare-handoff` skill composes the manifest through its `handoff-composer` agent. The
  producer writes one artifact, in its own repository, and **writes nothing outside it and
  mints nothing**.
- **Consumer.** This orchestration repo's PM agent. `receive-handoff` reads the manifest,
  mints the `INIT-YYYY-NNNN` and creates the registry entry, recording the manifest path as
  `specs_source` and the manifest's correlation ID as `specs_authored_by`.
  `task-decomposition` then reads the manifest's inventories.

This is the **consumer contract**: it says what the PM agent needs from the specs side to plan
an initiative. It treats the producer as a black box. The producer may implement it however it
likes, as long as the manifest it publishes satisfies this file.

## Project parameters

The defaults below are the paths the authoring kit uses. Change one only if your kit
configuration changes it too.

| Parameter | Value |
|---|---|
| Specs repo | TODO(project): `<org>/<specs-repo>`, the repository the manifests are committed to. The `deny-specs-edit` hook keeps orchestrator sessions out of it (`product/test-plans/` excepted) once this is filled in. |
| Default branch of the specs repo | TODO(project): e.g. `main`. The freshness check runs against it. |
| Spec root | `api/specs/v1/` (kit default). TODO(project): confirm or replace. |
| Handoff directory | `api/docs/handoffs/` (kit default) |
| Rendered scenario docs | `api/docs/flows/<domain>/scenarios/` (kit default) |
| Bundled specs | `output/openapi-bundled.yaml`, `output/asyncapi-bundled.yaml` (kit default) |
| Implementation prompts | `api/docs/implementation-prompts/` (kit default) |
| Generator project config | TODO(project): the generator's project file, e.g. `<project>-project.json`. §9 reads it. |
| AI access policy | `.specfuse/authoring/handbooks/AI_Access_Policy_Framework.md` (kit default). TODO(project): the project's policy document, if it has its own. |
| AI access tiers | TODO(project): the tier scale §5 reports (e.g. Tier 0 to Tier 3), or "not applicable" when the project has no AI access policy |

---

## Manifest location and identity

One Markdown file per handoff, produced and committed by the specs side:

```
<specs repo>/api/docs/handoffs/<correlation-id>.md
```

- `<correlation-id>` is the **authoring loop feature's own id**, `FEAT-YYYY-NNNN`, or
  `FEAT-<KEY>-YYYY-NNNN` when the specs repo sets a project key: the feature that authored
  the specs. It matches the filename. The producer resolves it and
  never mints one; the orchestrator mints the `INIT-` on receipt.
- Optional first-creation notes live beside it at `<correlation-id>.notes-draft.md` (see §11).
- The PM agent reads this file and no other handoff-shaped artifact.

## Required sections

The manifest MUST contain the eleven sections below, **in this order**, under the manifest
headings given. An empty section is explicit, with the empty marker given. It is never
omitted. A manifest missing a section, or with sections out of order, is invalid: the PM agent
treats it as a `spec_level_blocker` (conventions §4) and does not plan against it.

### §1. Feature header

Manifest heading: `## 1. Feature header`

A bulleted list:

- **Correlation ID:** `FEAT-YYYY-NNNN` (or `FEAT-<KEY>-YYYY-NNNN` in a keyed specs repo),
  matching the filename
- **Feature title:** short and human-readable, at most 80 characters
- **Source commit:** the specs repo's short SHA the manifest was produced against
  (`git rev-parse --short HEAD` at production time, after the in-scope spec changes are staged)
- **Produced:** ISO 8601 UTC timestamp at production time
- **Producer:** the command and version that produced it, e.g. `/prepare-handoff v0.1`
- **Registry entry:** optional. A link to the orchestration repo's registry entry, present only
  when the caller supplies its path. The producer never assumes where it lives (conventions §10).

### §2. Scenarios in scope

Manifest heading: `## 2. Scenarios in scope` · Empty marker: `_None._`

| Scenario file | Rendered doc | Status | Tags |
|---|---|---|---|
| `<spec root>/domains/<domain>/scenarios/<file>.arazzo.yaml` | `api/docs/flows/<domain>/scenarios/<file>.md` | new / changed / referenced-only | tag1, tag2 |

- **new**: drafted for this feature. **changed**: an existing scenario modified.
  **referenced-only**: an existing, unchanged scenario an in-scope file depends on.
- The rendered doc must exist and be current as of the source commit (§8).

### §3. Operations affected — pre-classified

Manifest heading: `## 3. Operations affected — pre-classified` · Empty marker: `_No operation changes._`

| Operation file | HTTP method | operationId | x-operation.category | Classification |
|---|---|---|---|---|
| `<spec root>/domains/<d>/operations/<f>.yaml` | get / post / put / patch / delete | `<operationId>` | `<category>` or `_(absent)_` | auto-generated / hand-crafted |

- Operation files are keyed by HTTP method at the root. `operationId` and
  `x-operation.category` are read under that key. The field is `category`, not `type`.
- The classification applies conventions §2 mechanically. The PM agent does not re-derive it.
- A row with `category: resource` is classified hand-crafted and carries a footnote saying the
  spec needs review (conventions §2).

### §4. Async surface affected — pre-classified

Manifest heading: `## 4. Async surface affected — pre-classified` · Empty marker: `_No async surface changes._`

| File path | Verb prefix | Worker? | x-ai.enabled? | Classification |
|---|---|---|---|---|
| `<spec root>/domains/<d>/async-operations/<f>.yaml` | on- / run- / emit- | yes / no (`x-worker` set) | yes / no | worker / scheduled-job / emission-only |

The classification applies conventions §7 mechanically.

### §5. Entities affected — with AI access tier

Manifest heading: `## 5. Entities affected — with AI access tier` · Empty marker: `_No entity changes._`

One block per entity the feature adds, or whose `aiAccess` tier it changes:

```markdown
### <EntityName> (<aggregate>)

- **AI access tier:** <new tier> (was <prior tier>, when reclassified)
- **Policy reference:** <AI access policy document> §<section confirming the change>
```

### §6. Cross-domain dependencies

Manifest heading: `## 6. Cross-domain dependencies` · Empty marker: `_None._`

| Domain | Artifacts consumed | Live as of source commit |
|---|---|---|
| `<domain>` | operations / events / entities consumed | yes |

**Scope: spec level only.** The producer walks `$ref`s **one hop** from the in-scope operation
files (`domains/*/operations/*.yaml`) and async-operation files
(`domains/*/async-operations/*.yaml`). It excludes refs into shared infrastructure
(`<spec root>/common/`, `<spec root>/async-common/`), and does not follow refs through
messages, channels or shared traits: those pull in inherited references that are
infrastructure, not feature consumption.

Runtime dependencies (a worker that loads another domain's entities at execution time, a
handler that resolves another aggregate's ids) create no `$ref` and do not appear here. They
are documented in the implementation prompt §10 cites. The PM agent reads §6 **together with
§10**; §6 alone is not the whole cross-domain picture.

**Live predicate (mechanical, per artifact type):**

| Artifact type | Live iff |
|---|---|
| OpenAPI operation | `deprecated: true` is absent or false |
| OpenAPI schema / entity | `deprecated: true` is absent (OpenAPI 3.1+) |
| AsyncAPI message / channel | `deprecated: true` is absent |
| Arazzo scenario / workflow | `x-version.status` ∈ {`draft`, `active`, absent} |

Every row must be live (HC-7). A dependency that is not live, or an artifact whose deprecation
flag and `x-version.status` disagree, is a `spec_level_blocker` (conventions §4) and the
manifest is not produced.

### §7. Open spec issues blocking planning

Manifest heading: `## 7. Open spec issues blocking planning` · Empty marker: `_None._`

| Issue | Title | Assignee |
|---|---|---|
| `<owner>/<repo>#<number>` | <title> | <assignee> |

- Lists the open issues labelled `spec_level_blocker` in the specs repo whose body cites at
  least one in-scope spec path (conventions §4 says how they are filed).
- When non-empty, the manifest carries one line under the table:

  > _§7 is non-empty. Per the contract, the PM agent will not transition this feature to `planning` until these issues are resolved._

- **Consumer rule:** the PM agent does not plan against a manifest whose §7 is non-empty.
  The producer re-runs `/prepare-handoff` once the issues close.

### §8. Validation and generation status

Manifest heading: `## 8. Validation and generation status`

Three lines, always present:

- `Layer 1 validation: PASS`: the specs repo's validators passed against the in-scope files.
- `Tier-A scenario regen: PASS`: the rendered scenario docs are current as of the source
  commit (conventions §8, Tier A).
- `Bundled spec freshness: regenerated at source commit <sha>`: the bundled specs were
  regenerated as a step of this production.

**Producer behavior: produce, don't check.** The producer always regenerates the bundles while
producing the manifest. It does not compare mtimes or hashes: the bundle is a producer-owned
artifact, rebuilt on every run, and the line records that it was rebuilt at the pinned commit.

A manifest with any `FAIL` is invalid (HC-3). The PM agent does not plan against it.

### §9. Suggested Tier-B targeting (advisory)

Manifest heading: `## 9. Suggested Tier-B targeting (advisory)` · Empty marker:
`_None — feature has no consumer-repo-touching surfaces._`

A bulleted list of generator project-config groups whose destinations overlap the consumer
surfaces §3 to §5 touch (conventions §8, Tier B).

**Advisory rule.** The producer reads the generator project config live at production time and
emits the group names it finds. The PM agent treats the list as a **hint**: at planning time it
reads the project config itself and is not bound by §9. `receive-handoff` proposes
`involved_repos` from it and the operator confirms. A renamed or restructured config file
therefore cannot silently mis-target a plan.

### §10. References — design notes and implementation prompts

Manifest heading: `## 10. References — design notes and implementation prompts` · Empty marker: `_None._`

| Surface | Reference path | Why relevant |
|---|---|---|
| <consumer surface, e.g. "worker on-<event>", or the spec path> | `api/docs/implementation-prompts/<topic>.md` | <the prompt's `relevance`> |

- One row per implementation prompt whose front-matter `targets[].path` names an in-scope spec
  path, deduplicated by file.
- The referenced prompt must exist and overlap the scope (HC-4). The lookup runs producer-side,
  from the prompts' front-matter; specs never point at prompts (conventions §10).
- Component agents read every prompt listed here before writing hand-crafted code for the
  surface.

### §11. Design notes (feature-scoped)

Manifest heading: `## 11. Design notes (feature-scoped)` · Empty marker: `_None._`

The last-resort home for feature-scoped reasoning that is not already in the spec, the AI
access policy, a scenario's `x-doc.businessOutcome`, or an implementation prompt (conventions
§10 orders the three homes).

- **Bounded:** at most 30 lines (HC-5). Each note is 2 to 4 sentences: the decision, the
  reasoning, the constraint it puts on the consumer. Material that grows past that is
  pattern-level and belongs in an implementation prompt or a handbook.
- **First creation:** the producer takes the notes from `<correlation-id>.notes-draft.md` (or
  inline notes) verbatim, then deletes the draft.
- **Re-run:** §1 to §10 are regenerated; §11 is copied verbatim from the existing manifest and
  any draft is ignored (HC-8). To revise §11, edit the manifest and commit it.
- Notes are reviewed at retrospective, for promotion to a stable home or removal.

---

## Hard constraints

The producer stops, and publishes nothing, when any of these fails.

- **HC-1: never invent operationIds.** Every `operationId` in §3 appears in the producer's
  operation inventory, built from the in-scope spec files.
- **HC-2: never invent event names.** Every event named in §4 appears in the producer's async
  inventory.
- **HC-3: never publish a failed validation.** A manifest with `Layer 1 validation: FAIL` or
  `Tier-A scenario regen: FAIL` is not written.
- **HC-4: §10 references resolve and overlap the scope.** Each referenced
  `implementation-prompts/<topic>.md` exists, and its front-matter declares at least one
  `targets[].path` among the in-scope paths.
- **HC-5: §11 is at most 30 lines.**
- **HC-6: no language references.** The manifest names no programming language, framework,
  class, namespace, package path or generated file path. The contract layer is language-neutral;
  consumer agents derive those details from the specs and their own conventions.
- **HC-7: every §6 dependency is live.** Per the §6 predicate. A dependency that is not live,
  or an internally inconsistent artifact, is a `spec_level_blocker` (conventions §4).
- **HC-8: §11 source rule.** On re-run, §11 comes verbatim from the existing manifest and no
  notes source is read. An existing manifest and a notes source supplied together is a producer
  error.

## Freshness contract

A manifest is valid for planning only when either:

1. its **Source commit** is the current HEAD of the specs repo's default branch, or
2. every commit between its Source commit and that HEAD touches only paths that do not affect
   the specs: `api/docs/handoffs/`, `docs/`, and TODO(project): any other path in the specs
   repo that cannot change a spec, a rendered scenario or a bundle.

Otherwise the manifest is **stale**: the PM agent treats it as a `spec_level_blocker`
(conventions §4) until the producer re-runs `/prepare-handoff`. The check is mechanical:
`git log --name-only <source-commit>..<default-branch>` in the specs repo, at receipt and again
when planning starts. There is no "recent enough".

A specs repo that also holds agent state, scripts or tooling config changes paths outside item 2
every day, and every manifest goes stale with it. Such a project can name instead the paths that
*can* change a manifest, in one paragraph that starts `Freshness inputs:`, each path in
backticks; a glob such as `api/docs/Handbook_*.md` matches files. When the paragraph is filled
in, item 2 becomes "touches none of the freshness inputs", and the paths it lists are the only
ones that make a manifest stale. A path left off the list never does, so add a new spec location
here the day it appears.

Freshness inputs: TODO(project): optional. The spec root, the handbooks, the rendered scenario
docs, the implementation prompts, the generator project config and the generator pin, each in
backticks; or delete this paragraph to keep item 2's exempt paths.

## Producer guarantees

1. **One manifest per correlation ID.** No partial manifests; no reuse for another feature.
2. **Every section present.** Empty is explicit; missing is invalid.
3. **Accurate pre-classification.** §3 and §4 reflect the spec at the source commit, derived
   by tooling, never typed by hand.
4. **Gates passed before publication.** §8 lines come from the commands, not from assertion.
5. **Atomic publication.** The manifest lands with the spec changes it describes (same commit or
   paired PR), so its Source commit exists when the orchestrator looks.
6. **One repository.** The producer writes nothing in the orchestration repo and mints nothing.

## Consumer guarantees

1. **Read-only.** The orchestrator never writes into the specs repo's handoff directory.
2. **No silent re-derivation.** A missing or malformed section is escalated, never guessed.
3. **The manifest is the only handoff input.** No side channels (chat, ticket comments) for
   scope.
4. **Mechanical gates.** The freshness check and the §7 rule run every time, without judgment.

## Out of scope

Deliberately not part of this contract. Raise them at retrospective if they cause friction:

- one manifest for several correlation IDs;
- producer-side effort estimates, risk registers, or QA priorities;
- a lifecycle for implementation prompts beyond their front-matter `targets[]` convention.
