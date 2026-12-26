# Coordination conventions

> **Seeded by `specfuse pm init`** (or `specfuse pm upgrade`, when absent) from the
> orchestrator's template `shared/templates/coordination-conventions.md` (template version 3).
>
> - **Owner:** this orchestration repo. Edit it here, by PR. `specfuse pm upgrade` creates
>   it only when it is missing and never overwrites it.
> - **Read by the producer:** the `specfuse-authoring` kit's `/prepare-handoff` skill and
>   `handoff-composer` agent read this file from `<orchestrator>/project/coordination-conventions.md`
>   and stop when it is absent. They apply §2 (operation classification), §4
>   (`spec_level_blocker`), §7 (async classification) and §10 (direction of reference).
> - **Read by the consumer:** the PM agent, when it decomposes an initiative and stamps close
>   units (§11), and component agents, for the boundaries in §3, §5 and §10.
> - **Companion:** [`specs-handoff-contract.md`](specs-handoff-contract.md), the manifest these
>   conventions classify (`contract §N`).
> - **Upstream copy:** after `specfuse pm upgrade`, the current template ships at
>   `shared/templates/coordination-conventions.md`. Diff it against this file to pick up
>   revisions.
>
> Lines marked `TODO(project):` are decisions this project must make. The onboarding agent
> (`/onboard`) walks them with the operator. Replace each marker with the decision, or with
> "not applicable" and a reason. **Keep the section numbers and titles**: the producer cites
> them by number, and a renumbered file makes it apply the wrong rule.

**Project revision:** v0.1. Bump it on every change.

These conventions sit on top of the orchestrator's shared rules (`shared/rules/`) and the
architecture's state machines. They extend them; they never override them.

---

## 1. Parties and repositories

| Role | Repository | Writes | Reads |
|---|---|---|---|
| Specs repo (producer) | TODO(project): `<org>/<specs-repo>` | specs, implementation prompts, handoff manifests | this file, the contract |
| Orchestration repo (consumer) | this repo | registry, events, inbox, overrides, `project/` | handoff manifests, specs (read-only) |
| Component repos | listed in [`manifest.md`](manifest.md) | hand-written code outside generated directories | specs, manifests, prompts (read-only) |
| Generator | TODO(project): the code generator and its project config file | generated directories only | specs |

- **One fact, one home.** A spec fact lives in the specs repo; coordination state lives here;
  code lives in the component repos. Nothing is copied across to be kept in sync.
- **The seam is one-way.** The specs repo publishes a manifest in its own repository and writes
  nothing here. This repo receives it (`receive-handoff`) and writes its own registry. See §10.
- TODO(project): the human who owns spec decisions (the assignee of §4 issues), and who
  approves the `generating` gate (§8).

## 2. Operation classification

Each OpenAPI operation touched by a feature is classified mechanically from its optional
`x-operation` vendor extension, read under the HTTP-method key at the root of the operation file:

| `x-operation` | Classification | Consumer work |
|---|---|---|
| absent | **auto-generated** | none: the generator covers it, no implementation task |
| `category: aggregate` | **auto-generated** | none |
| any other `category` | **hand-crafted** | one implementation task, whose prompt anchors on the operation's success criteria and on any scenario that references it |
| `category: resource` | **hand-crafted**, flagged | as above. `resource` is being phased out: re-evaluate the operation as `aggregate` or one of the non-aggregate categories, and fix the spec. |

- The field is `x-operation.category`, never `type`.
- The producer applies this rule in contract §3. The PM agent uses that column as its filter
  when decomposing and does not re-derive it: auto-generated operations contribute zero tasks;
  each hand-crafted operation contributes one.
- TODO(project): the `category` values this project's vendor-extension handbook declares.

**Where a hand-crafted task goes.** The category decides *whether* an operation needs a task,
never *where* it goes: in a project with several backends, one category spans all of them. The
task goes to the repo that implements the operation's **pillar**, a group of whole domains that
deploys as one unit:

1. Find the operation's domain, and the pillar that owns it in the spec's `info.x-pillars`.
2. Look the pillar up in the table below.
3. A spec that declares no `info.x-pillars` is one implicit pillar: the table has one row.
4. An AsyncAPI consumer (an event or scheduled-job handler) goes to the repo of the pillar
   that owns its subscriber.

| Pillar | Component repo |
|---|---|
| TODO(project): each pillar in `info.x-pillars`, or `(implicit)` when the spec declares none | TODO(project): the repo that implements it |

Splitting a backend later means declaring `info.x-pillars` in the spec and adding rows here; the
PM's routing stays mechanical.

## 3. Generated-code boundary

Generated files are safe to overwrite on every regeneration (architecture §9.1, `never-touch.md`
§1). Therefore:

- A path is either wholly generator-owned or wholly hand-written. Nothing the consumer fills in
  lives inside a generated file.
- Customization happens **outside** the generated boundary: the generator emits a complete base
  (abstract class, partial, interface, stub), and the consumer extends or composes it from a
  separate file.
- A problem in generated code is raised as a spec or generator issue (`shared/templates/spec-issue.md`),
  never fixed in place. The only exception is an authorized override recorded in `overrides/`.
- A proposed generator change must pass the same test: is the output re-run-safe? If it needs
  consumer edits inside the artifact, redesign it.
- TODO(project): each component repo's generated directories (`_generated/`, `gen-src/`, …), or a
  pointer to where `repos/<repo>.md` records them.

## 4. Spec-level blockers (`spec_level_blocker`)

`spec_level_blocker` is the shared escalation reason (`shared/rules/escalation-protocol.md`)
for a spec contradiction, omission or ambiguity that cannot be resolved inside the current task.
At the seam it is raised when:

1. a cross-domain dependency is not live, or an artifact's deprecation flag and
   `x-version.status` disagree (contract §6, HC-7): the producer stops;
2. a received manifest is invalid: a section missing or out of order, a `FAIL` in §8, or stale
   under the contract's freshness rule;
3. a spec, scenario, handbook or AI access policy contradicts a feature's intent, or no longer
   reflects it;
4. an implementation-prompt pattern has crystallized across features and should be promoted into
   a handbook (§10).

**The response has two parts, and both are required:**

1. **A GitHub issue in the specs repo**, labelled `spec_level_blocker`, whose body names every
   affected spec path, repo-relative to the specs repo, and asks one question whose answer is a
   decision. The label and the paths are load-bearing: `/prepare-handoff` finds blockers by that
   label and matches them to its scope by those paths, and lists them in contract §7. Use
   `shared/templates/spec-issue.md` for the body.
2. **When orchestrator work is blocked by it**, the escalation per the escalation protocol: an
   inbox file under `inbox/human-escalation/` (`shared/templates/human-escalation.md`), the
   task moved to `blocked_spec`, and a `human_escalation` event that cites the issue URL.

The issue is the durable decision record; the escalation is the live signal that work waits on
it. Each without the other loses either the audit trail or the block.

- The producer files issues in its own repository, so it still writes nothing outside it.
- Nobody "helpfully" fixes a spec, scenario, handbook or policy from the orchestrator side: those
  files belong to the specs repo and change only through it.
- A generator defect is not a spec blocker: it is filed against the generator project, and the
  orchestrator tracks it.
- TODO(project): the default assignee of these issues, and confirm the `spec_level_blocker`
  label exists in the specs repo.

## 5. Specs-repo read and write surface

What the orchestrator side (PM, component and QA agents) may do in the specs repo. The paths are
the authoring kit's defaults.

| Path | Contents | Orchestrator side |
|---|---|---|
| `api/specs/v1/` | OpenAPI, AsyncAPI, Arazzo specs | read; never write |
| `api/docs/handoffs/` | handoff manifests (producer-owned) | read; never write |
| `api/docs/implementation-prompts/` | implementation prompts | read the ones a manifest's §10 cites; never write |
| `api/docs/flows/<domain>/scenarios/` | rendered scenario docs (generated) | read before planning or implementing in the domain; never write |
| `output/*-bundled.yaml` | bundled specs (generated) | read; never write |
| `.specfuse/authoring/handbooks/` | the project's handbooks | read the relevant section before a decision; never write |
| `business/` (or `/business/`) | brand and business collateral | never read, never write (`never-touch.md`) |

- Every correction to the specs repo goes through §4.
- TODO(project): adjust the paths to this project's specs-repo layout, and add any other
  surface agents should read (product narrative, test plans).

## 6. Deprecation cascade

When a feature deprecates a spec artifact (an operation, a message or channel, a scenario),
hand-written code in component repos may still depend on it, and would quietly become dead.

- The producer reports the deprecation in the manifest: the artifact's row in §2, §3 or §4 shows
  it changed, and its impact analysis (the authoring kit's `/impact-scenarios`) names what the
  artifact uniquely covered.
- The PM agent creates **one audit task per component repo** that implements the deprecated
  surface. The component agent either confirms the code is still needed, citing a live spec that
  covers it, or proposes its deletion.
- A new feature never depends on a deprecated artifact: contract §6's live predicate rejects it
  (HC-7), as a `spec_level_blocker` (§4).
- TODO(project): how long a deprecated artifact stays in the specs before removal, if the project
  has a policy.

## 7. Async classification

Each AsyncAPI operation or message touched by a feature is classified mechanically from its file
name's verb prefix and its `x-worker` extension:

| Verb prefix | `x-worker` | Classification | Consumer work |
|---|---|---|---|
| `on-` | set | **worker** | one hand-crafted task: the handler body |
| `run-` | set | **scheduled-job** | one hand-crafted task: the job body |
| `emit-` | any | **emission-only** | none: the emission is declared, not implemented |

- `x-ai.enabled` is reported alongside (contract §4). It does not change the classification;
  it tells the PM agent which consumer implements the worker.
- An `on-` or `run-` file without `x-worker` is classified by its prefix and flagged for spec
  review, the way §2 flags `resource`.
- The producer applies this rule in contract §4; the PM agent does not re-derive it.
- TODO(project): which component repo hosts workers, scheduled jobs and AI-enabled workers.

## 8. Generation tiers

Generation runs at three tiers. The contract's manifest names the first two.

- **Tier A: pre-plan, specs-repo-local.** Before a handoff, the producer validates the specs
  and regenerates the documentation group only: rendered scenario docs and bundles. It is cheap,
  stays in the specs repo, and is reported in contract §8.
- **Tier B: targeted, per feature.** After plan approval (the `generating` gate, which a human
  approves per the architecture), the generator runs only the project-config groups whose
  destinations are the component repos the plan touches. The manifest's §9 suggests the groups;
  the PM agent reads the project config itself and decides (contract §9).
- **Tier C: scheduled drift hygiene.** A periodic full regeneration that opens a drift PR per
  component repo, to catch what targeted runs miss. Independent of feature work.
- TODO(project): the generator project config file, how Tier B's generated diff reaches each
  component repo (e.g. one generated branch per feature and repo), and Tier C's cadence, or
  "not adopted yet".

## 9. Precedence and change control

- **Precedence.** For what a spec means, the specs repo's handbooks win over this file. For how
  the orchestrator works, `docs/orchestrator-architecture.md` and `shared/rules/` win. This file
  records project decisions on top of both; when it disagrees with either, it is wrong. Fix it by
  PR, and do not reconcile in place.
- **Changes.** Every change is a PR against this file that bumps the project revision. A change
  to a rule the producer applies (§2, §4, §7, §10) or to the contract is a change to the seam:
  the PR says whether the producer must change too, and it lands before the producer relies on it.
- **Promotion.** When a convention here proves general (a rule every project would want), it is
  proposed upstream: to the orchestrator's template, or to the authoring kit or a handbook. This
  file then links to the canonical home instead of restating it.
- **Upgrades.** `specfuse pm upgrade` refreshes `shared/templates/coordination-conventions.md` and
  never this file. Diff the two after an upgrade and port what applies.

## 10. Direction of reference

**References point upstream only.** Artifacts are ordered from most stable to most derived:

```
handbooks  ←  specs  ←  implementation prompts  ←  handoff manifest  ←  orchestration repo
(contract     (contract)  (guidance for the        (one feature's        (registry, tasks,
 semantics)                consumer-side work)       snapshot)              issues)
```

An artifact may cite anything to its left, and nothing to its right.

- **Specs never reference implementation prompts.** A spec file (OpenAPI operation, AsyncAPI
  message, Arazzo scenario) carries no pointer to an implementation prompt, and no vendor extension
  is introduced to hold one. Specs carry the contract; prompts carry guidance about consumer-side
  work the contract drives. Pointing back would put downstream concerns into the contract layer.
- **The reverse lookup runs producer-side.** Each implementation prompt declares, in YAML
  front-matter, the spec paths it targets (`targets[].path`). The producer builds a spec path to
  prompt index from that front-matter and fills contract §10 from it. HC-4 checks each row.
- **Prompts anchor on stable references:** spec paths, handbook section ids, named handbook
  patterns. Never on implementation details (method signatures, class names, internal paths),
  which rot silently as code changes. HC-6 keeps the manifest itself language-neutral.
- **The specs repo never references the orchestration repo.** The producer reads this file and
  the contract, writes nothing here, and does not assume where this repo lives. The orchestrator
  cites the manifest (the registry's `specs_source`), never the other way. The single exception
  is contract §1's optional registry-entry link, present only when the caller supplies it.

**Three homes for design reasoning, in priority order:**

1. **The spec itself**: an operation's `description`, a scenario's `x-doc.businessOutcome`, the
   AI access policy's `reason` fields. Co-located with the contract and maintained by spec
   tooling.
2. **A topical implementation prompt** (`api/docs/implementation-prompts/<topic>.md`), when the
   reasoning is pattern-level and outlives one feature. One file per algorithm, worker or pattern,
   not per feature.
3. **The manifest's §11 design notes**, the bounded last resort for feature-scoped material
   (contract §11).

**Promotion path.** When a pattern in an implementation prompt holds across several features, file
a `spec_level_blocker` (§4) to promote it into the relevant handbook. The prompt then cites the new
handbook section as its anchor and shrinks.

**Consumer obligation.** A component agent implementing hand-crafted work reads every
implementation prompt the manifest's §10 lists, and its §11 notes, before writing code. The PM
agent names them in the task's issue body.

## 11. Verification cadence

How often a feature close runs a component's full test suite. Orchestrator-side only: the
producer applies nothing here.

- **Policy.** Each initiative's registry may set `verification.full_suite` (and
  `verification.per_component` for one repo):
  - `every-close` (the default): every feature close runs the full suite.
  - `last-close-per-component`: the full suite runs once per component per initiative, at
    the close of the **last** feature assigned to that repo in dependency order. Every other
    close runs the gate's tests plus the nearby functional areas.
- **Who decides which close is last.** Only the orchestrator sees the whole graph, so the PM
  runs `specfuse pm verification --initiative <INIT>` and stamps each feature's close unit
  with what it prints: "run the full suite" for the last close of a repo (every one of them,
  when parallel branches leave several), "the gate's tests plus the nearby functional
  areas" for the others. When a later feature of the same repo is added, the stamp moves.
- **Re-closes.** A re-close at unchanged code cites the earlier full-suite result for that
  tree instead of running the suite again (loop-side evidence reuse, specfuse/loop#3840).
- **Safety net.** A nightly job runs the full suite on each component's main branch, so a
  regression an area subset missed surfaces within a day, whatever the policy.
- TODO(project): the policy your initiatives use by default (`every-close` until decided),
  and where each component's nightly full run is defined, or "not adopted yet" (then keep
  `every-close`).
