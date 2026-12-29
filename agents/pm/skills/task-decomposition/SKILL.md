# PM agent — task decomposition skill (v2.1)

> v2.1 (#274): Step 4c plans the closing features the initiative owes by its assurance tier (`delivers:` on the entry).
> v2.0 (#270): initiative-first. The skill decomposes an initiative (`INIT-YYYY-NNNN`) into the `feature_graph` of its registry: features `FNN`, one implementation feature per capability per repo, each dispatched to that repo's loop, which owns the feature's gates and work units; the event is `feature_graph_drafted`. The legacy `FEAT` / `task_graph` case is stated once, under "Legacy feature registries". The folder keeps its name: code and docs refer to this skill as `task-decomposition`.

## Purpose

This skill turns a validated initiative specification into a complete **feature graph** persisted in the initiative registry frontmatter (`feature_graph`). It is the first skill in the PM pipeline: every downstream skill (plan-review, issue-drafting, dependency-recomputation, template-coverage-check) consumes the graph this one produces. The shape of the graph is therefore a **hard internal contract**.

Each entry of the graph is a **feature** (`INIT-YYYY-NNNN/FNN`): a single-repo goal. An implementation feature is dispatched to **one component repo's loop**, which decomposes it into gates and work units through its own gate cycle and owns them. QA features (`qa_authoring`, `qa_execution`, `qa_curation`) are dispatched to the QA agent by the QA dispatcher (`specfuse.orchestrator.qa_dispatcher`), not to a loop. **The PM never decomposes a feature into gates or work units, and never enumerates them**: the graph stops at features.

The skill does not draft issue bodies, does not open GitHub issues, and does not validate template coverage. It produces the graph structure only; its siblings take it from there.

## Scope

In scope:

- Reading the initiative spec files and the initiative registry to understand what the initiative delivers and which repos it touches.
- Identifying implementation features and QA features (with QA subtypes per architecture §6.2).
- Assigning each feature to a specific component repo from the initiative's `involved_repos`.
- Checking each candidate implementation feature against the assigned repo's default branch, recording what was found, and planning one validate-and-pin feature where the behaviour already exists (v1.5, #223).
- Naming the environment each `qa_execution` or live-host feature needs (host, auth, data setup), saying whether each piece exists today, and resolving the pieces that do not before the plan is approved (v1.6, #224).
- Proposing how the close of each feature that needs a live host, or whose suite outlasts the loop's terminal-judge timeout, is judged (`close_judge`: `default`, `human-proof` or `disabled`, with the reason), for the human to confirm at plan review (v1.7, #225).
- Constructing the `depends_on` edges between features, including the cross-repo edges the orchestrator owns.
- Estimating the size of each implementation feature (`size`: work units, gates, operations, hand-written surfaces) and, when one exceeds the project's bound (`project/planning.yml`; 12 work units and 2 gates by default), splitting it along the dependency seam so each dependent hangs off the slice it needs (v1.8, #226). The estimate counts; it does not plan the loop's gates or work units.
- Planning a regeneration as its own graph entry (`regen`), and making every feature that needs the regenerated code (`needs_regen`) depend on it (v1.9, #228).
- Setting autonomy (initiative-level default, with skill-driven overrides where safety policy requires).
- Writing the resulting graph to the initiative frontmatter and emitting `feature_graph_drafted`.

Out of scope (each belongs to a later skill, the loop, or another role):

- Drafting the feature issue bodies (each feature's brief) — [`../issue-drafting/SKILL.md`](../issue-drafting/SKILL.md), WU 2.4.
- Materializing the feature graph as a human-readable review file — [`../plan-review/SKILL.md`](../plan-review/SKILL.md), WU 2.3.
- Confirming Specfuse template coverage for each feature — [`../template-coverage-check/SKILL.md`](../template-coverage-check/SKILL.md), WU 2.6.
- **Decomposing a feature into gates and work units** — the receiving component loop's gate cycle. The loop owns them.
- Flipping the initiative state from `planning` to `plan_review` — that happens in the plan-review skill after this skill plus template-coverage have succeeded.

## Legacy feature registries

A registry minted before initiatives existed (`/features/FEAT-YYYY-NNNN.md`) holds a `task_graph` instead of a `feature_graph`. The entry shape is the same (`$defs/task` in [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json)); ids are `TNN`, sub-unit correlation IDs `FEAT-YYYY-NNNN/TNN`, the routing section may be called `## Task routing`, and the event is `task_graph_drafted`, whose payload carries `task_count` in place of `feature_count`. The poller still reads either array. When you re-decompose such a registry, keep its shape and apply this skill with those substitutions; everything else applies unchanged. New registries are initiatives: [`../receive-handoff/SKILL.md`](../receive-handoff/SKILL.md) mints `INIT-YYYY-NNNN` with an empty `feature_graph`.

## Inputs

The skill reads, in order:

1. The initiative registry at `/features/<correlation_id>.md` — its frontmatter (`correlation_id` = `INIT-YYYY-NNNN`, `state`, `involved_repos`, `autonomy_default`) and its prose body.
2. The spec files listed in the registry's `## Related specs` section — typically paths under the product specs repo's `/product/` tree (OpenAPI, AsyncAPI, Arazzo, feature narratives, test-plan stubs).
3. The registry's `## Feature routing` section (if present) — the explicit mapping from capability to target repo when `involved_repos` has more than one entry. The specs agent or human writes this section during drafting.
4. This skill's own file and [`../../CLAUDE.md`](../../CLAUDE.md) — reloaded per [`/shared/rules/role-switch-hygiene.md`](../../../../shared/rules/role-switch-hygiene.md).

5. **The default branch of each assigned component repo** (v1.5, #223), in a clone fetched at decomposition time — read in Step 3a, for one question only: does the behaviour a candidate implementation feature asks for already exist there? The spec and the manifest say how the spec changed; they do not say what the component already ships.

Beyond Step 3a the skill does **not** read the target component repos' source. Every claim an issue body makes about target-repo state is still re-verified at issue-drafting time (WU 2.4), per [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md): Step 3a decides the **shape** of the graph before the human approves it, issue-drafting verifies the **claims** of each brief after. Neither replaces the other.

## Outputs

- The `feature_graph` array in `/features/<correlation_id>.md`'s frontmatter, populated, each implementation entry carrying `main_evidence` (Step 3a) and each `qa_execution` or live-host entry carrying `environment`, and `preflight` where the project declares checks (Step 4a), and each entry that needs a live host, or whose suite outlasts the judge's timeout, carrying the proposed `close_judge` (Step 4b), and each implementation entry carrying its `size` estimate (Step 5a).
- A `feature_graph_drafted` event appended to `/events/<root_correlation_id>.jsonl` (the root is the initiative's ID, `INIT-YYYY-NNNN`).

No GitHub API calls. No issue creation. No state flip on the initiative (it stays in `planning`).

## The decomposition procedure

**The procedure consists of 8 numbered steps** (Step 1 through Step 8), plus Step 3a (check each implementation feature against the default branch), Step 4a (name the environment of each QA-execution and live-host feature), Step 4b (propose the terminal judge mode of each live-host or long-suite feature), Step 5a (estimate each implementation feature and split one above the bound), Step 6a (shared resources and verification cadence) and Steps 6b and 6c, which only apply when the plan regenerates code (6c plans the regeneration as its own graph entry, #228). Downstream references — in the feature issue body's `## Verification` section, in [`../../CLAUDE.md`](../../CLAUDE.md) §"Role-specific verification", or in any other consumer — should use this SKILL's step numbering as the canonical source. Step 1 (Read the initiative context), Step 2 (Identify capabilities from the spec), Step 3 (Derive implementation features + target-repo assignment), Step 3a (Check each implementation feature against the assigned repo's default branch), Step 4 (Derive QA features), Step 4a (Name the environment of each QA-execution and live-host feature), Step 4b (Propose the terminal judge mode of each live-host or long-suite feature), Step 5 (Construct `depends_on` edges), Step 5a (Estimate each implementation feature and split one above the bound along the dependency seam), Step 6 (Set autonomy levels), Step 6b (Resolve the codegen step: regenerate, or consume an in-flight regeneration), Step 6c (Plan the regeneration as its own graph entry), Step 7 (Validate the graph), Step 8 (Write to frontmatter and emit `feature_graph_drafted`).

### Step 1 — Read the initiative context

State the intent (per [`verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §1): "I will decompose `<correlation_id>` into a feature graph."

Read the initiative registry frontmatter and confirm:

- `state` is `planning` (the skill runs only while the initiative is in the PM-owned planning window).
- `feature_graph` is currently empty. If it is non-empty, the initiative has already been decomposed once; this is a **re-decomposition pass** (the spec has changed since the first pass) and the skill must increment `decomposition_pass` in its emitted event. Re-decomposition overwrites the prior `feature_graph` field — it is not a merge.
- `involved_repos` lists at least one repo.
- `autonomy_default` is set.
- **When the entry has `specs_source`** (it was minted from a handoff manifest), the manifest still passes the contract's mechanical gates at planning entry: `specfuse pm handoff check --manifest <specs repo checkout>/<specs_source>` exits `0`. Fetch the specs repo first, so freshness is measured against its current default branch. A `stale` or `open_blockers` finding is a `spec_level_blocker` (escalate per [`escalation-protocol.md`](../../../../shared/rules/escalation-protocol.md); do not decompose); the producer re-runs `/prepare-handoff`. The contract requires this check "at receipt and again when planning starts" because the specs can move between the two.

Read the prose body for the `## Description`, `## Scope`, `## Out of scope`, `## Related specs`, and `## Feature routing` sections. Every spec path listed under `## Related specs` is read next.

**Decisions that amend a brief.** On a re-decomposition pass of an initiative that has a decision log, run `specfuse pm decisions amending --initiative <INIT> --feature <FNN>` for every feature already in the graph (`specfuse pm status` marks the ones with any). Treat each output as part of that feature's brief, and where the brief and a decision disagree, the decision holds: carry the decided premise into the re-drafted brief and work-unit prompt, and paste the `amending` output verbatim under the brief so the drafting and dispatch prompts built from it see the same thing. A decision taken during decomposition that changes an existing feature's brief is recorded in the log with that feature in `amends` (the [`decision-log`](../decision-log/SKILL.md) skill), not only in the brief.

### Step 2 — Identify capabilities from the spec

A **capability** is a discrete, user-facing or system-facing behavior the initiative delivers. The spec is the source of truth for the capability list; the skill does not invent capabilities from the registry prose alone.

For each spec type, the capability unit is:

- **OpenAPI** — one capability per operation (`path` + `method`). An operation with multiple response schemas is still one capability.
- **AsyncAPI** — one capability per operation (per channel direction). A single channel with both `publish` and `subscribe` operations yields two capabilities.
- **Arazzo workflow** — one capability per workflow. Multi-step workflows are a single capability at the decomposition level; the step-by-step shape is the loop's concern.
- **DB schema / migration fragment** — one capability per logical change (a new table, a new column on an existing table, a new index).
- **UI screen / component spec** — one capability per top-level screen or component. Sub-components are implementation detail.
- **Feature narrative in `/product/features/*.md` without a formal spec** — one capability per explicit "behavior" or "user story" heading.

If a spec type is not listed above, the skill escalates `spec_level_blocker` with reason "unhandled spec type: `<path>`". It does not invent a capability unit.

### Step 3 — Derive implementation features + target-repo assignment

One candidate `implementation` feature per capability per repo (Step 3a then replaces the candidates whose behaviour already exists with one validate-and-pin feature per repo), with the following target-repo assignment rules (applied in order):

1. **Single-repo initiative.** If `involved_repos` has exactly one entry, every implementation feature is assigned to that repo. No capability-level mapping required.
2. **Multi-repo initiative.** If `involved_repos` has two or more entries, every capability must have an explicit target-repo declaration. The skill looks in:
   - The spec file itself (frontmatter `x-repo: owner/repo`, or a `Repo: owner/repo` line in a feature-prose spec).
   - The registry's `## Feature routing` section, which maps capabilities to repos (e.g. `- GET /widgets/export → acme/api-sample`).
3. **No explicit declaration.** If rule 2 applies and a capability has no explicit declaration, the skill escalates `spec_level_blocker` with reason "target repo not declared for capability: `<capability>`". **The skill does not guess from repo names, path conventions, or spec heuristics.**

If a single capability is implemented across two repos (a legitimate and common case — e.g., an API operation with a paired persistence port, or an operation that emits an event and a worker that consumes it), the skill produces **one implementation feature per repo**, with the cross-repo dependency per Step 5. Coordinating those cross-repo edges is the orchestrator's job; each loop sees only its own feature.

The unit is the **feature**, not a work unit: "implement the export handler in `acme/api-sample`" is one feature, dispatched to that repo's loop, which plans its gates and work units itself. Do not split a feature into work units here, and do not write a work-unit list into the graph or the brief. The only bound on a feature's size is Step 5a's.

Each implementation feature that survives Step 3a gets a sequential feature ID (`F01`, `F02`, …) in the order they emerge from the capability list. The skill does not renumber mid-decomposition.

### Step 3a — Check each implementation feature against the assigned repo's default branch (v1.5; #223)

Step 3 produced **candidate** implementation features from how the spec changed. Before any of them enters the graph, look at what the assigned repo already ships. A graph derived from the manifest alone has planned behaviour the default branch had carried for weeks (one initiative: 6 of 13 features), and briefs that contradicted the code (a "fifth creation path" that did not exist, "ten stubs" that were eight); issue-drafting catches it, but only after the human has approved the plan, at the cost of an escalation and a re-plan.

For each candidate implementation feature:

1. **Read the default branch, at a named commit.** In a clone of `assigned_repo`, `git fetch`, then take the default branch's commit (`git rev-parse origin/HEAD`, or `origin/<default branch>`). Everything below is read at that commit (`git grep <pattern> <commit> -- <paths>`, `git show <commit>:<path>`), never from a working tree that may be on another branch. When no clone can be read, obtain one or ask the human; never record a result for a search that was not run.
2. **Look for the behaviour**, outside generated code and migrations:
   - the operation's **hand-written override** (the handler, service method or screen that implements the operation the capability names: search by operation ID, route, handler and type names);
   - the **events and behaviours the feature must produce** (the event names it emits or consumes, the fields and states it writes, the rule it applies).
3. **Decide the shape from what is there:**
   - **The behaviour exists.** Do not plan a build feature for it. Plan **one validate-and-pin feature for the repo** covering every capability of the initiative whose behaviour already exists there, **instead of a build feature per surface**: the feature finds or adds the test that proves each behaviour against the current spec, and fixes the gaps the tests expose. The candidate build features it replaces are dropped (feature IDs are assigned after this step, so nothing is renumbered). Split it only when the behaviours cannot be proven together (different resources, an ordering another feature depends on), and say why in `note`.
   - **Nothing is there.** The candidate stays a build feature.
   - **Part of it is there.** The candidate stays a build feature for what is missing; its brief starts from what exists (the paths) and says what does not.
4. **Record the evidence on the graph entry**, in `main_evidence` (schema: [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json)):

   ```yaml
   main_evidence:
     status: exists            # exists | partial | not-found
     commit: f35d0533f         # the default-branch commit read in 1
     branch: develop           # only when the default branch is not main
     paths:                    # exists and partial: where the behaviour is
       - src/Widgets/ExportHandler.cs
     searched: "git grep -i 'WidgetExport' f35d0533f -- src"   # not-found: what was looked for and how
     approach: validate-and-pin   # exists -> validate-and-pin; not-found -> build; partial -> either
     note: "CSV quoting is not implemented"   # partial: what is not there
   ```

   `status: not-found` with `searched` is the explicit "not found on main" statement. An entry with neither paths nor that statement has no evidence, and plan-review Phase A refuses the plan ([`../plan-review/SKILL.md`](../plan-review/SKILL.md)). QA features carry no `main_evidence`.

The evidence is shown to the human in the plan's **"How the graph was derived"** section, which plan-review writes from these fields (`specfuse pm evidence --markdown`). The brief of a validate-and-pin feature names the paths and the commit, so the loop starts from the code that exists, not from the manifest's description of the change.

### Step 4 — Derive QA features

Per architecture §6.2, QA has three subtypes. Each is a **feature** of the graph, dispatched to the QA agent by the QA dispatcher rather than to a component loop:

- `qa_authoring` — the QA agent drafts a test plan in `/product/test-plans/` (on the specs repo). One `qa_authoring` feature per implementation feature that changes observable behavior. Features that are internal refactors (no observable behavior delta) do not require QA authoring.
- `qa_execution` — the QA agent executes an authored plan against the delivered code. One `qa_execution` feature per corresponding `qa_authoring` feature. They pair 1:1.
- `qa_curation` — the QA agent reviews whether any existing regression suite entry should be added, updated, or retired in light of the initiative. **One `qa_curation` feature per initiative**, not per implementation feature. Assigned to the repo that hosts the dominant regression suite for the initiative (if ambiguous, pick the repo with the most implementation features, and escalate `spec_level_blocker` if still ambiguous — do not guess).

#### Initiative scope overrides

**The initiative's `## Scope` section can explicitly constrain `qa_authoring` cardinality.** When it does — for example, "one authored test plan covering both behaviors" on an initiative with two observable-behavior implementation features — honor the stated shape and collapse the default per-behavior count to the number the initiative names. The skill's default rule (one `qa_authoring` per implementation feature that changes observable behavior) applies only when the `## Scope` section does not address `qa_authoring` cardinality.

The override is one-directional: the scope can only collapse the count (fewer `qa_authoring` features than the default), not expand it. A scope that is silent on `qa_authoring` always uses the default.

*Example:* a two-repo initiative with two behaviors names "one authored test plan covering both behaviors" in its `## Scope` section. The default rule would produce two `qa_authoring` features (one per behavior), but the explicit scope constraint collapses the count to one — resulting in one `qa_authoring` feature on the primary-behavior repo, one `qa_execution` paired with it, and one `qa_curation`. Read the `## Scope` before counting `qa_authoring` features; when in doubt whether a scope clause is constraining cardinality, treat it as constraining and produce the collapsed count.

QA feature repo assignment:

- `qa_authoring` and `qa_execution` are assigned to the **same repo** as the implementation feature they pair with. If a capability spans two repos (per Step 3), the QA features pair with the primary repo (the one where the user-facing behavior is observable — typically the API or frontend side).
- `qa_curation` is assigned as described above.

QA feature IDs continue the same sequence (`F03`, `F04`, …).

### Step 4a — Name the environment of each QA-execution and live-host feature (v1.6; #224)

A `qa_execution` feature, and any feature whose acceptance needs a running host (an end-to-end journey, a contract test against a deployed service), depends on things no implementation feature of the plan may build: a host to run against, tokens from an identity provider, seeded data. When nobody asks whether they exist, the plan finds out last: one QA-execution feature blocked after every implementation feature had merged (no audience for the tokens its plan needed, no way to mint them for the test users, no runner for the live host) and four features were added mid-flight to build the environment; a test plan asserted behaviour only a real OAuth client with a consent grant can show while the fixtures used a password grant, so the assertion could never pass and held up three features.

For each `qa_execution` feature, and each feature of another type whose acceptance needs a running host:

1. **Name the three pieces**, from the spec, the test plan's subject, the manifest's design notes and the project's conventions. Ask the human when the inputs do not say; never write a piece from a guess.
   - **`host`**: what must be running and reachable (which services, local or deployed, over what scheme).
   - **`auth`**: the identities and tokens the feature needs (which users or clients, which audience), and in `identity_provider` **what its assertions need from the identity provider**: the grant type, whether a consent screen or grant must be shown, the audience and claims. An assertion about consent cannot pass on a password grant; say which grant the assertion needs and compare it with the one the fixtures use.
   - **`data`**: the setup the run needs (seeded tenants, records, feature flags).

   A piece the feature does not need is written `needs: none`. All three pieces are always present.
2. **Say whether each piece exists today** (`exists: true | false`). "Exists" means usable now by the agent that will run the feature: the host can be started with a command that works, the tokens can be obtained for those users, the data is seeded or a script seeds it. When you cannot tell, ask; do not write `true` for something nobody confirmed.
3. **Resolve every piece that does not exist**, before the plan reaches the human, with one of:
   - **Plan the feature that builds it.** Add the implementation feature to the graph (it goes through Step 3a like any other) and record `resolution: {kind: feature, feature: FNN}`. In Step 5 the QA feature **depends on that feature**, so it cannot be dispatched before its environment exists.
   - **Scope the plan to what exists.** Drop or change the assertions that need the missing piece (in the feature's prompt and, for a `qa_authoring` pair, in what the plan may assert) and record `resolution: {kind: scoped, note: "<what was left out>"}`.
   - **Move the QA pair, or the assertions that need the piece**, to where the environment will exist (a later initiative, another repo's QA) and record `resolution: {kind: moved, note: "<where>"}`. When the whole pair moves, the features leave this graph.
4. **Name the preflight checks.** Read `project/preflight.yml` and add `preflight: [name, ...]` with the declared checks that confirm the pieces this feature needs (the host answers, the development certificate is valid, the test users can sign in). `specfuse runner` and the QA dispatcher run them before starting the feature; a failed check stops the dispatch as "could not run" instead of spending an agent session that tests nothing. Use only names the file declares. When a needed piece has no check, say so in the plan for the human to add one; do not invent a name.
5. **Record it on the graph entry**, in `environment` (schema: [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json)):

   ```yaml
   preflight: [api-up, test-users]
   environment:
     host:
       needs: "the API on the local HTTPS host"
       exists: true
     auth:
       needs: "access tokens for the two standing test users, audience `orders`"
       identity_provider: "authorization-code grant with a consent screen; the fixtures' password grant cannot show consent"
       exists: false
       resolution: {kind: feature, feature: F03}
     data:
       needs: none
   ```

**Features that share standing users get the same `resources` entry.** When two features sign in as the same standing test users (or use the same tenant, the same seeded records), running them at the same time breaks each other's tokens and data. Give both the same `resources` entry, with `mode: exclusive` (for example `{name: e2e-users, mode: exclusive}`, a name `project/resources.yml` declares), in Step 6a: the runner and the QA dispatcher then serialize them (#209). The `auth` piece naming the same users on two entries is the cue; this is the one case where `resources` follows from what this step recorded and not only from prose in the inputs.

The environment is shown to the human in the plan's **"Environment"** section (`## Environment`), which plan-review writes from these fields (`specfuse pm evidence --markdown`). A `qa_execution` entry without `environment`, or with a missing piece and no resolution, is refused by plan-review Phase A ([`../plan-review/SKILL.md`](../plan-review/SKILL.md)).

### Step 4b — Propose the terminal judge mode of each live-host or long-suite feature (v1.7; #225)

When a feature closes in the loop, a terminal judge re-runs the feature's oracle **from its own sandbox** and writes the verdict. Two kinds of oracle defeat it: one that drives a **live host** (the judge's sandbox cannot reach a local host), and a **suite that runs longer than the judge's timeout** (an hour-long full suite). The human then turns the judge off for that feature, in their own words. Left to close time, that is settled after failed closes: in four consecutive initiatives of one project the question came up only at the close; one feature needed two extra closes before the judge was disabled, and another close took four attempts over 8.5 hours and three human re-arms. The lesson was written down after the first occurrence and recurred, because nothing in planning asked the question. This step asks it.

1. **Find the features concerned.**
   - Every feature whose `environment.host` (Step 4a) is **needed**, that is, anything but `needs: none`. The cue is the field, not the feature type: a `qa_execution` feature and an implementation feature with an end-to-end acceptance are treated the same. **Every such feature carries `close_judge`**, even when the proposal is `default`.
   - Every feature whose acceptance oracle is a suite expected to run longer than the loop's terminal-judge timeout. Take the suite's duration from what the component records (its CI runs, its verification contract, a recent full run), and the timeout from the loop version the component repo runs. When either is unknown, ask the human; do not guess a duration or a timeout.
2. **Propose one mode**, with the reason in one sentence the human can confirm or correct:
   - **`default`**: the judge can re-run the oracle as it is (the host is reachable from the judge's sandbox, the suite fits the timeout). No reason is required; give one when the feature needs a host, so the human sees why the judge is expected to cope.
   - **`human-proof`**: the judge stays on for everything it can judge from evidence, and the **live proof moves to a human step**: the human runs the part that needs the host and gives the evidence. Prefer it to `disabled` whenever only part of the acceptance needs the host.
   - **`disabled`**: the loop's terminal judge is off for the feature. Propose it only when the acceptance as a whole cannot be judged from the judge's sandbox (the whole oracle drives the live host, or is the long suite).
3. **Record the proposal on the graph entry**, in `close_judge` (schema: [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json)):

   ```yaml
   close_judge:
     mode: disabled            # default | human-proof | disabled
     reason: "the oracle drives the local HTTPS host, which the judge's sandbox cannot reach"
   ```

   A feature that is not concerned carries no `close_judge`: absent means `default`.
4. **Do not write `answer_ref`.** A mode other than `default` is the human's decision. This step proposes it; [`plan-review`](../plan-review/SKILL.md) asks the human through a `needs_human` item, records the reply with `specfuse pm answer`, and only then does the entry cite it (`answer_ref: <INIT>#needs_human/<id>`). A standing authorization never covers it (#212): `specfuse pm evidence --check` refuses a `#standing/` reference there.

The proposal is shown to the human in the plan's **"Close judge"** section, which plan-review writes from these fields (`specfuse pm evidence --markdown`). A feature that needs a live host and has no `close_judge`, or a mode other than `default` without a `reason`, is refused by plan-review Phase A.

### Step 4c — Plan the closing features the initiative owes (v2.1; #274)

When the registry records an assurance tier (`assurance.tier`; [`/docs/assurance.md`](../../../../docs/assurance.md)), the initiative owes the items that tier names in `project/planning.yml` (`assurance.tiers`; default `full`: scenarios, product doc, test plan, e2e journey, test execution, explainer; `light`: scenarios, product doc, test plan, explainer; `minimal`: nothing), plus any added in `assurance.owed`. For each owed item:

1. **Already delivered outside the graph** (a scenario or product doc drafted with the specs): nothing to plan; it is recorded in `assurance.delivered` with a `ref` saying where it is. If it is not recorded, ask the specs side for the ref; never invent one.
2. **Delivered by a feature Steps 3 and 4 already planned** (a `qa_authoring` is the test plan, a `qa_execution` the test execution): add the item to that entry's `delivers`.
3. **Otherwise plan a closing feature for it**, continuing the `FNN` sequence, with `delivers: [<item>]`: an implementation feature on the repo that holds the deliverable (an end-to-end journey on the e2e repo, a doc close-out on the docs repo), depending on the features whose behaviour it covers. Its repo must be in `involved_repos`; when it is not, escalate `spec_level_blocker`.

**No tier recorded** while `project/planning.yml` sets `assurance.required: true`: escalate `spec_level_blocker` ("no assurance tier recorded"); never choose one. Never drop an owed item: dropping one is a waiver, and a waiver is the deciding person's, in their words, never the PM's. `specfuse pm evidence --check` lists what nothing covers.

### Step 5 — Construct `depends_on` edges

The skill constructs dependencies between features (`FNN`) using these rules, each applied independently:

1. **Implementation → implementation** (capability chain). If capability B builds on capability A (A's output is B's input), the `implementation` feature for B depends on the `implementation` feature for A. The capability chain is derived from the spec's `## Scope` ordering, explicit Arazzo workflow steps, and OpenAPI `$ref` chains. **This includes the cross-repo edges** (the consumer's feature depends on the producer's): each loop sees only its own feature, so the orchestrator is the only place these edges exist. If the chain is ambiguous from the spec, the skill escalates `spec_level_blocker` — it does not guess ordering.
2. **qa_authoring** — no dependencies on implementation features. Test plans are authored from the spec in parallel with implementation.
3. **qa_execution** — depends on (a) the `implementation` features **for the same behavior** as its matched `qa_authoring`, AND (b) the matched `qa_authoring` feature itself. The scope is the behavior, not the whole repo.

   *Same-behavior identification:* the initiative's `### Behavior N` headings and `## Feature routing` section map each behavior to its implementation feature(s). Read those to determine which implementation features realize the behavior the `qa_execution` covers; only those features go into `depends_on`. When the initiative has only one behavior implemented on a given repo, this rule collapses to "all implementation features on that repo" and is identical to the prior whole-repo reading.

   *Cross-repo implementation features mocked at the test boundary:* when the initiative's narrative or `## Feature routing` section states that the test-side repo mocks the cross-repo component (e.g. "the API side mocks the persistence port"), the cross-repo implementation feature is NOT added to `qa_execution.depends_on`. The mock boundary is identified by reading the behavioral description and the implementation feature's stated contract; do not infer it from repo names alone.

   *Worked example — two behaviors on the same repo:* an initiative with Behavior 1 (impl on api-repo: F02) and Behavior 2 (impl on api-repo: F03), each with its own `qa_authoring` (F04 for B1, F06 for B2) and `qa_execution` (F05 for B1, F07 for B2), produces: `F05.depends_on = [F02, F04]` (not `[F02, F03, F04]`) and `F07.depends_on = [F03, F06]` (not `[F02, F03, F06]`). Each `qa_execution` waits only for its own behavior's implementation to land, not for the unrelated behavior.
4. **qa_curation** — depends on every `qa_execution` feature on the initiative. Curation runs after all execution is green.
5. **No cross-initiative dependencies.** `depends_on` only contains feature IDs (`FNN`) within the same initiative. A capability that genuinely depends on another initiative's work is a **staging problem** — escalate `spec_level_blocker` so the specs/human can serialize the two initiatives.

After building the edge set, the skill checks:

- **No cycles.** Standard topological-sort check. A cycle is a correctness bug in the rules above or a malformed spec; escalate `spec_level_blocker`.
- **No orphan references.** Every `FNN` in any `depends_on` array must correspond to a feature `id` in the graph.

### Step 5a — Estimate each implementation feature and split one above the bound along the dependency seam (v1.8; #226)

Nothing in the steps above says how large one implementation feature of an initiative may be, and the first API feature of an initiative tends to take the whole API surface. In two initiatives of one project that feature had 21 and 33 work units across 3 to 4 gates. The two took 18 of 33 loop escalations between them, one ran 21 hours, and every dependent feature waited for the whole of it to merge; merging one gate alone to unblock a dependent was read downstream as the feature's completion. Fix features of up to 7 work units closed with no escalation and no retry. This step bounds the size, and it runs after Step 5 because the cut it makes follows the `depends_on` edges.

The estimate is a count, made to size the feature: the loop still decides the feature's gates and work units when it plans the feature. Do not write the units out, in the graph or in the brief.

1. **Estimate every implementation feature.** Count, from the spec and from what Step 3a read:
   - **operations**: the spec operations (and async messages) the feature covers;
   - **hand-written surfaces**: what the generator does not produce for them (override or handler implementations, migrations, queries, authorization rules, UI screens), from the paths Step 3a found or the generator's coverage of the repo;
   - **work units**: one per hand-written surface that needs its own red test, plus the units the feature always carries (the tracer bullet, the close). A validate-and-pin feature counts one unit per behaviour to pin, plus one per known gap;
   - **gates**: the review checkpoints those units imply. Units that cannot be reviewed together (a foundation the rest builds on, then the behaviour, then hardening) are separate gates.

   Record the estimate on the graph entry, in `size` (schema: [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json)):

   ```yaml
   size:
     work_units: 9
     gates: 2
     operations: 6             # optional
     surfaces: 3               # optional: hand-written surfaces
     basis: "6 operations of the orders API, 3 hand-written handlers, tracer and close"   # optional
   ```

   It is an estimate: say what it rests on in `basis`, and do not shave it to fit the bound.
2. **Read the bound.** The project sets it in `project/planning.yml` of the orchestration repo: `feature_size: {max_work_units, max_gates}`. When the file or a value is missing, the default applies: **12 work units, 2 gates**. A feature is above the bound when either number is exceeded.
3. **Split a feature above the bound along the dependency seam.** The seam is where the feature's consumers part: cut there, and each dependent waits for the slice it needs instead of the whole.
   1. List the feature's operations (or surfaces).
   2. For each one, write down its **consumer set**: the downstream features of this graph (Step 5) that need it before they can start or run (another repo's client, the QA execution of that behaviour, a later capability).
   3. Group the operations by consumer set: **one slice per consumer set**. Operations no downstream feature consumes form one slice of their own.
   4. What two or more slices need (the entity, the migration, the authorization rule, the persistence port) is a **shared foundation**: it becomes its own slice, **first**, and the others depend on it.
   5. Each slice is an implementation feature with its own id, `main_evidence` (re-run Step 3a for it), QA pairing (Step 4), environment and judge mode where they apply (Steps 4a, 4b), and `size`.
   6. **Point `depends_on` at the slice, not the whole.** Every feature that depended on the original now names only the slice or slices whose operations it consumes; a slice names the foundation and the slices it builds on. No feature names all the slices unless it consumes something from each.
   7. Estimate each slice again. A slice still above the bound is cut the same way; when one consumer set alone exceeds the bound, cut it by capability chain (Step 5 rule 1), foundations first.
4. **When the cut does not exist**, leave the feature whole and say so. A surface that is one state machine, or whose operations all serve the same single consumer, has no dependency seam; cutting it elsewhere only adds merge order. Record the estimate as it is, and the reason in `basis`. **Do not write `size.accepted`**: keeping a feature above the bound is the human's decision, asked at plan review through a `needs_human` item ([`plan-review`](../plan-review/SKILL.md) §"Feature size"), and the entry cites the recorded answer.

The estimates are shown to the human in the plan's **"Feature size"** section, which plan-review writes from these fields (`specfuse pm evidence --markdown`). `specfuse pm evidence --check` warns about a feature above the bound that is not accepted, about a feature above the bound that others depend on, and about an implementation feature with no estimate; with `--approval`, a feature above the bound that is neither split nor accepted is refused.

### Step 6 — Set autonomy levels

Every feature starts with `autonomy` unset (it inherits `autonomy_default` from the initiative frontmatter). The skill applies these **two override rules**, in order:

1. **`qa_execution` is never `auto`.** If `autonomy_default` is `auto`, every `qa_execution` feature gets `autonomy: review` set explicitly on the entry. Reasoning: a QA execution running without review can silently mark a regression as "green" through a brittle assertion — the loss is asymmetric.
2. **Sensitive-path implementation features get `supervised`.** A feature is "sensitive-path" if the spec-file or capability narrative explicitly mentions one of: authentication, authorization, credential handling, PII storage, payment processing, key management, or security-boundary enforcement. The skill sets `autonomy: supervised` on such implementation features (even if `autonomy_default` is `review` — the override strengthens, never weakens).

All other features keep `autonomy` absent, inheriting `autonomy_default`. Any additional per-feature override — including weakening `supervised` back to `review` — is the human's call during plan review (WU 2.3).

The skill does not apply overrides beyond rules 1 and 2. Extending the override set requires a skill revision with retrospective justification.

### Step 6a — Shared resources and verification cadence (v1.4; #209, #211)

Two optional registry fields, set only from what the inputs say:

1. **`resources` per graph entry.** When the spec, the manifest's design notes, the `## Feature routing` section or the initiative prose says a feature needs a shared execution resource while its loop runs (a local test bench, a functional database pool, standing end-to-end users, containers another feature starts), add `resources: [{name, mode}]` to that entry: `exclusive` when no other feature may use it meanwhile, `shared` when other `shared` users are fine. Use the names `project/resources.yml` declares (read it); a needed resource it does not declare is named anyway and listed in the plan-review file for the human to declare. **Never infer a resource from a repo name or from the fact that a feature runs tests.** Features whose `environment.auth` (Step 4a) names the same standing users get the same `resources` entry, `exclusive`, so they are serialized (#224). Prose such as "F07 and F08 must run one after the other because they share the e2e users" is the cue: it becomes `resources` on both entries (the runner then serializes them at run time, across initiatives too), not prose alone. When the inputs say nothing, leave `resources` absent; the human adds it during plan review.
2. **`verification` at the root.** When the initiative prose or the project's coordination conventions (§11) set a verification cadence, write `verification: {full_suite: last-close-per-component | every-close, per_component?: {owner/repo: mode}}`. Absent means `every-close` for every repo, the behaviour before the field existed; do not set it on your own judgment. The stamps it produces are computed later, by `specfuse pm verification`, at plan-review and issue-drafting time.

### Step 6b — Resolve the codegen step: regenerate, or consume an in-flight regeneration

Applies to every feature whose plan regenerates generated code in a component repo (a new or changed operation, async surface or entity the generator emits). Before planning a regeneration of its own, find out whether one is already in flight in that repo. Work elsewhere (a component-roadmap feature moving to a new generator pin, a drift hygiene PR) may already be regenerating the same groups; a second regeneration then conflicts with it, and the feature's trial regenerations are wasted (#207).

1. Fetch the component repo and the specs repo, then run:

   ```sh
   specfuse pm drift check --specs-repo <specs clone> --specs-ref <the commit the feature needs> \
     --repo <component clone> --input <spec root> --input <generator project config> \
     --generator-version <the pin the feature needs> --covered-by-open-prs --json
   ```

   `--specs-ref` is the specs commit the feature must be generated from: the manifest's Source commit, or the specs default branch when the manifest is current with it. The inputs are the contract's spec root and generator project config. `--generator-version` is the pin the feature is planned on.
2. Read, for each group the feature needs, its `status` and `covering_pr`:
   - `current`: nothing to regenerate for that group.
   - `behind` or `unknown`: plan the regeneration as usual.
   - `covered`: an open PR regenerates the repo. Its `covering_pr` gives the PR (`number`, `url`, `head_ref`), whether it changes this group's stamp (`stamp_changed`), and the PR's version of the stamp: `specs_commit`, `generator_version`, and against the specs clone `at_or_after_specs_ref` and `inputs_current`, plus `generator_version_matches`.
3. **The PR covers the feature** when, for every group the feature needs: `stamp_changed` is true; `at_or_after_specs_ref` is true (the PR was generated from the needed specs commit or a later one; `inputs_current: true` with a later commit also qualifies); and `generator_version_matches` is true. Then the codegen step is **"consume regen <owner/repo>#<N>"**: the feature does not regenerate; its branch starts from the default branch after that PR merges. Record it in the feature's plan entry and its brief, and keep the feature from being dispatched before the merge: name the PR in the plan, and in the registry's `next_step.blocking_on` while it is the next thing waited on.
4. When the PR covers some groups and not others, or covers them at an older specs commit or another generator version, it does not cover the feature. Plan the feature's own regeneration, after the PR merges (so the two do not conflict), and say why in the plan.
5. **Record the choice as a decision** per [`../decision-log/SKILL.md`](../decision-log/SKILL.md) (`phase: planning`): options "consume <PR>" and "regenerate in the feature", each with its pros and cons (waiting on someone else's merge, against a duplicate regeneration that conflicts with it), the evidence (`covering_pr` fields) in the rationale, and the PR in `refs`. The decision log is started at plan approval; a choice made during decomposition is recorded then, with the other planning decisions.

A `gh` failure leaves groups `behind` with a warning: the check never reports a group covered it could not verify. Treat a warning as "not known to be covered" and say so in the plan.

### Step 6c — Plan the regeneration as its own graph entry (v1.9; #228)

Applies whenever Step 6b found a group to regenerate in a component repo, or a covering PR to consume. Step 6b decides **which** regeneration the feature builds on; this step makes that regeneration **an entry of the graph**, so that nothing is dispatched on top of a regenerated branch nobody has seen build. In two initiatives the first work unit after a regeneration was, in effect, "make the branch build" (six `preexisting_gate_failure` escalations, generated tests that did not compile); in three others a generator defect or release held a feature for hours to days, and the loop attributed it to that feature's first work unit.

1. **One regen entry per component repo that regenerates.** An `implementation` entry carrying `regen` (schema: [`feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json)):

   ```yaml
   - id: F01
     type: implementation
     depends_on: []
     assigned_repo: acme/api
     regen:
       groups: [Orders, Billing]       # every group Step 6b found behind, unknown or covered
       specs_ref: 3f2a9c1d0            # the specs commit of Step 6b's --specs-ref
       generator_version: "0.32.1"     # the pin, when the project has one
       pr: acme/api#412                # the covering PR when Step 6b consumes one; else absent
       owner: pm-agent                 # who owns the generator hand-off
       acceptance: "build, generated suites and format are green on the regen branch"
   ```

   - **`acceptance` is the component's gates on the regen branch**: the build, the generated suites and the format check, as the repo's verification names them. Nothing else belongs in it; behaviour is the dependents' business.
   - **`owner` is whoever owns the generator hand-off** (the PM, which runs it with the [`regeneration-run`](../regeneration-run/SKILL.md) skill; the person or team named by the project's conventions otherwise). A regen entry is never handed to the component loop, and it carries no `main_evidence` (Step 3a does not apply: it builds no behaviour the default branch could already hold) and no `size` estimate (Step 5a does not apply: it has no loop, so no work units or gates to count; the size check skips it). Its issue is drafted like any entry's, with the acceptance as its one criterion; that issue is where a failure of the regeneration is recorded.
   - **`pr`**: when Step 6b's answer is "consume regen <owner/repo>#<N>", the entry **points at that PR**. When the plan regenerates itself, `pr` is absent at plan time and is added to the entry when the owner opens the regeneration PR.
2. **Every feature of that repo that needs the regenerated code names the groups and depends on the entry**: `needs_regen: [Orders]` on the feature, and the regen entry's id in its `depends_on` (directly, or through a feature that already depends on it). This is one more Step 5 rule: a feature that builds on a new or changed operation, model, reason code or status code the generator emits waits for the regen entry. A feature that touches no regenerated group carries no `needs_regen` and does not wait.
3. **The entry is done when its acceptance is met**: its issue is `state:done`, or, when it names `pr`, that PR is merged with no failed or running check. Until then the poller leaves its dependents `pending` and `specfuse runner` does not start their loops (status `waiting_regen`). `specfuse pm status --github` shows whether the regen branch is green (`green`, `pending`, `failing`; offline `unchecked`).
4. **A failure is reported against the regen entry, not against a work unit.** When the regen branch does not build, a generated suite fails or the generator has a defect, file or find the generator issue and record it on the registry's `next_step.blocked_by` as `{ref: <owner/repo>#<N>, kind: issue, until: closed, feature: <the regen entry's id>}` (#206). No work unit of a dependent feature is opened, re-armed or blocked for it.

**When the specs change mid-initiative.** When a specs PR that changes response models, reason codes or status codes merges while the initiative is `in_progress`, record a regen owner at merge time, before any further dispatch: either add a regen entry for each component repo whose generated groups it touches (with the merged commit as `specs_ref`), and add it to the `depends_on` and `needs_regen` of every feature not yet done that needs the regenerated code; or, when the regeneration is someone else's to do, write a handover that lists the items (the groups, the specs commit, the features that wait) and name its owner in `next_step`. This is a re-decomposition: the plan file is re-emitted and the human sees the change. Nothing detects the merge for you: `specfuse pm drift check` compares a component repo's stamps with the specs and is run on request, so run it when a specs PR merges.

The regeneration is shown to the human in the plan's **"Regeneration"** section, which plan-review writes from these fields (`specfuse pm evidence --markdown`). A feature with `needs_regen` that does not depend on a regen entry of its repo for those groups is refused by plan-review Phase A ([`../plan-review/SKILL.md`](../plan-review/SKILL.md)).

### Step 7 — Validate the graph

Before writing, the skill runs these checks against the draft graph in memory:

1. **Schema round-trip.** The full initiative frontmatter (including the draft `feature_graph`) validates against [`/shared/schemas/feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json) using `ajv`, `jsonschema`, or equivalent. Additional-properties rejection is on; unknown fields fail.
2. **Cycle check.** Topological sort of the `depends_on` edge set succeeds (no back-edges).
3. **Orphan check.** Every `FNN` appearing in any `depends_on` array matches a feature `id` in the graph.
4. **Assigned-repo sanity.** Every feature's `assigned_repo` is a member of `involved_repos`. A feature assigned to a repo not declared in `involved_repos` means the decomposition is reaching outside the initiative's declared footprint — escalate `spec_level_blocker`.
5. **QA pairing.** Every `qa_execution` feature has exactly one matching `qa_authoring` feature on its same repo, and vice versa (unless the implementation feature is an internal refactor with no observable behavior, in which case both QA features are absent by design).
6. **Default-branch evidence (v1.5, #223).** `specfuse pm evidence --initiative <id> --check` exits `0` on the draft: every implementation entry has `main_evidence` with a commit and either paths or an explicit not-found with what was searched, and no entry whose behaviour exists is planned as `build`. Add `--clone <owner/repo>=<path>` for each clone read in Step 3a: the command then confirms the commit is on the default branch and each path exists at it. A warning that a repo has several validate-and-pin features is answered by merging them or by the `note` that says why not.
7. **Environment (v1.6, #224).** The same `specfuse pm evidence --initiative <id> --check` run covers it: every `qa_execution` entry, and every entry that names an `environment` or declares `preflight` checks, has `host`, `auth` and `data`, each with what is needed and whether it exists; `auth` says what the assertions need from the identity provider; a piece that does not exist has a resolution, and a `feature` resolution names a feature of this graph the entry depends on; every `preflight` name is declared in `project/preflight.yml`. A warning that an entry needs a host and declares no preflight check is answered by naming one or by telling the human which check is missing.
8. **Close judge (v1.7, #225).** The same run covers it: every entry whose `environment.host` is needed has `close_judge`, and every mode other than `default` has a `reason`. The warning that such a mode has no `answer_ref` is expected at this point: the human has not been asked yet (plan-review asks).
9. **Feature size (v1.8, #226).** The same run lists the `size` of each implementation entry against the project's bound. It prints no warning that an implementation entry has no estimate. A warning that an entry is above the bound, or that others depend on such an entry, is answered by the split of Step 5a, or, when no seam exists, left for the human: plan-review asks, and the check refuses the plan at approval (`--approval`) until the entry is split or accepted.
10. **Verification plan (when `verification` is set).** `specfuse pm verification --initiative <id>` runs and prints no warning (a `per_component` key outside `involved_repos` is a correctable error).
11. **Regeneration gate (v1.9, #228).** The same `specfuse pm evidence --initiative <id> --check` run covers it: every `regen` entry is an `implementation` entry with `groups`, `specs_ref` and `acceptance`, and every entry with `needs_regen` depends, directly or through other features, on a regen entry of its own repo that regenerates each group it names. A warning that nothing depends on a regen entry is answered by naming the features that need it, or by removing the entry.

Note on the orphan check (check 3): the failure shape is asymmetric by edit direction. Adding a feature risks orphans only on the new feature's own `depends_on` entries — typically under the human's immediate attention during plan editing. Removing a feature risks orphans in any surviving feature's `depends_on` array, which may be far from the human's focus at the moment of the edit. The same check catches both directions; the asymmetry is worth keeping in mind when reviewing a plan-review edit that removes features.

If any check fails, the skill **does not write** the graph. It either corrects the draft (re-entering steps 3–6) or escalates `spec_level_blocker`. It does not ship a partially-validated graph.

### Step 8 — Write to frontmatter and emit `feature_graph_drafted`

After all checks pass:

1. Write the updated initiative frontmatter to `/features/<correlation_id>.md`. Preserve the prose body unchanged — the skill edits frontmatter only.
2. Re-read the file back and confirm the frontmatter parses as written (per [`verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §3, re-read the produced artifact).
3. Construct the `feature_graph_drafted` event:
   - `timestamp`: ISO-8601 at emission time.
   - `correlation_id`: the initiative ID (`INIT-YYYY-NNNN`, no `/FNN` suffix).
   - `event_type`: `feature_graph_drafted`.
   - `source`: `pm`.
   - `source_version`: produced by `python3 -m specfuse.orchestrator._version pm` at emission time — never eye-cached from `version.md`.
   - `payload`: see shape below.
4. Pipe the event through `specfuse validate-event`. Require exit 0 before appending.
5. Append the event to `/events/<root_correlation_id>.jsonl`.
6. Re-read the appended event line and confirm it matches what was constructed.

### `feature_graph_drafted` payload shape

```json
{
  "feature_count": 5,
  "involved_repos": ["acme/api-sample", "acme/persistence-sample"],
  "decomposition_pass": 1
}
```

- `feature_count` — integer, the number of features in the written `feature_graph`.
- `involved_repos` — the `involved_repos` array from the initiative frontmatter at emission time. Duplicated into the payload so a downstream consumer reading the event log without pulling the registry can still reason about scope.
- `decomposition_pass` — 1 on first decomposition; incremented by 1 on each re-decomposition (spec change after planning). **This counter is not persisted in the registry frontmatter.** It is derived at emission time by counting the number of prior `feature_graph_drafted` events already present in `/events/<root_correlation_id>.jsonl` for this initiative (plus 1). On the first decomposition pass, the event log contains zero prior `feature_graph_drafted` events for the initiative, so `decomposition_pass` is 1. On each subsequent re-decomposition, count the existing `feature_graph_drafted` events before appending the new one.

`feature_graph_drafted` is in the `event_type` enum of [`event.schema.json`](../../../../shared/schemas/event.schema.json) and has no per-type payload schema under `/shared/schemas/events/`, so validation is envelope-only. No code reads the payload either: the shape above is defined here, as the `task_graph_drafted` shape with `feature_count` in place of `task_count`, and must remain stable. The payload is deliberately minimal. The graph itself lives in the registry frontmatter and is not duplicated into the event — events reference state, they do not replicate it.

## Verification

Before emitting `feature_graph_drafted`, every check from step 7 must have passed with direct evidence (not inferred, not assumed). The skill's verification evidence for a decomposition includes:

- The ajv/jsonschema command output confirming the frontmatter validates.
- The cycle-check output (a topologically-sorted feature-ID sequence, or the explicit "no edges" result for a dep-free graph).
- The orphan-check output (the set of `FNN` references minus the set of feature IDs — must be empty).
- The assigned-repo check (every `assigned_repo` ∈ `involved_repos`).
- The QA-pairing check.
- The `specfuse pm evidence --check` output (exit `0`), with the `--clone` verification of every repo read in Step 3a; the same output lists the environment of each QA-execution and live-host entry (Step 4a) and the proposed judge mode of each live-host or long-suite entry (Step 4b), and the size of each implementation entry against the project's bound (Step 5a).

Beyond the skill's local checks, the universal checks from [`/shared/rules/verify-before-report.md`](../../../../shared/rules/verify-before-report.md) apply:

- Re-read the initiative registry file after writing (step 8 above).
- Round-trip the `feature_graph_drafted` event through `specfuse validate-event` with exit 0.
- Confirm `source_version` is produced by `python3 -m specfuse.orchestrator._version pm` at emission time.
- Confirm the registry file path being written is not in [`never-touch.md`](../../../../shared/rules/never-touch.md).
- Confirm no state-machine transition was performed (the skill does not transition state; `state` remains `planning`).

Failure handling follows [`verify-before-report.md`](../../../../shared/rules/verify-before-report.md) §3: locally correctable → retry, spinning at 3 cycles → escalate `spinning_detected`, unrecoverable → escalate `spec_level_blocker`.

## Worked example

Fictional initiative `INIT-2026-0050 — Widget export endpoint`, used for illustration. Two component repos (API + persistence), five features, one autonomy override. The initiative registry before decomposition:

```yaml
---
correlation_id: INIT-2026-0050
state: planning
involved_repos:
  - acme/api-sample
  - acme/persistence-sample
autonomy_default: auto
feature_graph: []
next_step:
  summary: Decompose the manifest's component inventory into per-repo features.
  owner: pm-agent
  updated: 2026-04-22
---

## Description

Add a `GET /widgets/export` endpoint that streams all widgets as a filtered CSV,
supporting the `status` and `created_after` query parameters. The endpoint reads
from the persistence component via a new repository method.

## Scope

- New `IWidgetRepository.ExportAsync(filter, cancellation)` port in the persistence
  component, returning an async enumerable of widgets matching the filter.
- New `GET /widgets/export` handler in the API component, streaming the port's
  output as CSV with RFC 4180 quoting.

## Out of scope

- Pagination. The endpoint streams the full result set.
- Authorization. The sample repo has no auth; a real deployment would add it in
  a separate initiative.

## Related specs

- `product/api/openapi.yaml` (operation `GET /widgets/export`).
- `product/features/widget-export.md` (narrative).
- `product/persistence/ports.md` (port contract).

## Feature routing

- `GET /widgets/export` → `acme/api-sample`
- `IWidgetRepository.ExportAsync` → `acme/persistence-sample`
```

### Capability identification (step 2)

From the spec set, the skill identifies two capabilities:

1. **Persistence port `ExportAsync`** (from `product/persistence/ports.md`).
2. **API operation `GET /widgets/export`** (from `product/api/openapi.yaml`).

### Implementation features (step 3)

`involved_repos` has two entries, so rule 2 applies: capabilities must declare their target repo. The `## Feature routing` section declares both:

- `F01 implementation` → `acme/persistence-sample` (the port), dispatched to that repo's loop.
- `F02 implementation` → `acme/api-sample` (the handler), dispatched to that repo's loop.

Each loop plans its own feature's gates and work units when it adopts the feature; the graph does not list them.

### Default-branch check (step 3a)

- `acme/persistence-sample` at `9c1e2ab` (`origin/main`): `git grep -n 'ExportAsync' 9c1e2ab -- src` returns nothing. F01 stays a build feature, `status: not-found`.
- `acme/api-sample` at `4d7f0c3`: `git grep -n -i 'widgets/export\|ExportWidgets' 4d7f0c3 -- src` returns nothing. F02 stays a build feature, `status: not-found`.

Had `src/Widgets/ExportHandler.cs` already served `GET /widgets/export` on `acme/api-sample`, F02 would be a validate-and-pin feature (`status: exists`, that path, `approach: validate-and-pin`): find or add the test that proves the CSV response against the current OpenAPI operation, and fix what it exposes.

### QA features (step 4)

The API endpoint is user-observable (new HTTP response), so it gets `qa_authoring` + `qa_execution`. The persistence port is internal (no externally observable behavior), so by the rule in step 4 it does not get its own QA features — the API endpoint's QA covers the port indirectly via behavior. The initiative gets one `qa_curation`. All three go to the QA agent through the QA dispatcher.

- `F03 qa_authoring` → `acme/api-sample`.
- `F04 qa_execution` → `acme/api-sample`.
- `F05 qa_curation` → `acme/api-sample` (dominant-suite repo: api-sample has 2 QA features vs 0 for persistence).

### Environment (step 4a)

F04 runs the authored plan against the API. Its spec says the endpoint is called by a signed-in user and returns the tenant's widgets:

- `host`: the API on the local HTTPS host. It can be started today with the repo's run script: `exists: true`.
- `auth`: an access token for one standing test user. The assertions need only a valid token for that user; the fixtures' password grant gives one: `exists: true`.
- `data`: one tenant with three widgets. The functional-test seed script creates it: `exists: true`.

`project/preflight.yml` declares `api-up` and `test-users`; both confirm pieces F04 needs, so `preflight: [api-up, test-users]`. No other feature signs in as that user, so no `resources` entry follows.

Had the plan asserted that a third-party client sees a consent screen, `auth.identity_provider` would read "authorization-code grant with consent" and `exists: false`: the PM would then add the implementation feature that registers such a client (and make F04 depend on it), scope the consent assertion out of the plan, or move it to a later initiative, and record which.

### Close judge (step 4b)

F04's `environment.host` is needed, so it carries `close_judge`. Its oracle is the authored plan run against the local HTTPS host, which the terminal judge's sandbox cannot reach, and nothing in F04's acceptance can be judged without that host: the PM proposes `mode: disabled` with that reason. No other feature needs a host, and no suite in either repo outlasts the judge's timeout, so no other entry carries the field. The PM writes no `answer_ref`: plan-review asks the human.

### Dependencies (step 5)

- F01 (persistence port) → no deps. Capability chain puts it before F02.
- F02 (API handler) → depends on F01. The handler consumes the port: a cross-repo edge only the orchestrator holds.
- F03 (qa_authoring) → no deps. Authored from the spec in parallel with implementation.
- F04 (qa_execution) → depends on [F01, F02, F03]. F03 is the matched `qa_authoring`. F02 (api-sample) and F01 (persistence-sample) are both the implementation features for the same capability the test covers — the API endpoint behavior directly invokes the persistence port, so the test must wait for both. The narrative does not describe a mock boundary on the test side, so F01 is included. (If the initiative had stated "API tests mock the persistence port", F01 would be excluded per the cross-repo mock carve-out in step 5 rule 3.)
- F05 (qa_curation) → depends on [F04]. Runs after execution is green.

Cycle check: topological order is `F01 → F02 → F04 → F05`, with F03 in parallel. No cycles. Orphan check: all `FNN` in `depends_on` arrays match a feature `id`. Clean.

### Size (step 5a)

`project/planning.yml` sets no bound of its own, so the default applies: 12 work units, 2 gates.

- F01 covers one port method with one hand-written surface (the query): the tracer, the query and the close make an estimated 3 work units in 1 gate.
- F02 covers one operation with two hand-written surfaces (the handler, the CSV writer): with the tracer and the close, an estimated 4 work units in 1 gate.

Both are within the bound; nothing is split. The counts size the features; each loop still plans its own units.

Had F02 been "the widgets API" with 14 operations and 21 work units over 3 gates, with the web client (another repo's feature) consuming the five read operations and F04 exercising the export alone, the consumer sets would be {web client}, {F04} and {} for the nine write operations nobody downstream consumes, with the widget entity and its migration needed by all three. The split: a foundation slice (entity, migration), a read slice the web client's feature depends on, an export slice F04 depends on, and a write slice nothing waits for; each depends on the foundation, and no dependent names more than the slice it consumes.

### Autonomy (step 6)

Initiative default is `auto`. Overrides:

- F04 `qa_execution` → **override to `review`** (rule 1: qa_execution is never auto).
- No sensitive-path keywords in this spec (no auth, PII, payments, etc.) — no supervised overrides.

F01, F02, F03, F05 have no `autonomy` field set (inherit `auto`).

### Written feature graph

```yaml
---
correlation_id: INIT-2026-0050
state: planning
involved_repos:
  - acme/api-sample
  - acme/persistence-sample
autonomy_default: auto
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/persistence-sample
    main_evidence:
      status: not-found
      commit: 9c1e2ab
      searched: "git grep -n 'ExportAsync' 9c1e2ab -- src"
      approach: build
    size: {work_units: 3, gates: 1, operations: 1, surfaces: 1}
  - id: F02
    type: implementation
    depends_on: [F01]
    assigned_repo: acme/api-sample
    main_evidence:
      status: not-found
      commit: 4d7f0c3
      searched: "git grep -n -i 'widgets/export\\|ExportWidgets' 4d7f0c3 -- src"
      approach: build
    size: {work_units: 4, gates: 1, operations: 1, surfaces: 2}
  - id: F03
    type: qa_authoring
    depends_on: []
    assigned_repo: acme/api-sample
  - id: F04
    type: qa_execution
    depends_on: [F01, F02, F03]
    assigned_repo: acme/api-sample
    autonomy: review
    preflight: [api-up, test-users]
    environment:
      host:
        needs: "the API on the local HTTPS host"
        exists: true
      auth:
        needs: "an access token for one standing test user"
        identity_provider: "a valid token for that user is enough; the fixtures' password grant gives one"
        exists: true
      data:
        needs: "one tenant with three widgets (the functional-test seed script)"
        exists: true
    close_judge:
      mode: disabled
      reason: "the oracle runs against the local HTTPS host, which the judge's sandbox cannot reach"
  - id: F05
    type: qa_curation
    depends_on: [F04]
    assigned_repo: acme/api-sample
next_step:
  summary: Check template coverage, then emit the plan for review.
  owner: pm-agent
  updated: 2026-04-22
---
```

### Emitted event

```json
{
  "timestamp": "2026-04-22T18:30:00Z",
  "correlation_id": "INIT-2026-0050",
  "event_type": "feature_graph_drafted",
  "source": "pm",
  "source_version": "1.0.0",
  "payload": {
    "feature_count": 5,
    "involved_repos": ["acme/api-sample", "acme/persistence-sample"],
    "decomposition_pass": 1
  }
}
```

The event passes `specfuse validate-event` (exit 0) and is appended to `/events/INIT-2026-0050.jsonl`.

## What this skill does not do

- It does **not** decompose a feature into gates or work units, and does not enumerate them. The receiving loop owns a feature's gates and work units; Step 5a only estimates how many, to size the feature.
- It does **not** draft feature issue bodies. The feature graph gives the structural skeleton; drafting each feature's brief is [`../issue-drafting/SKILL.md`](../issue-drafting/SKILL.md) (WU 2.4).
- It does **not** materialize the feature graph as a human-readable review file. That is [`../plan-review/SKILL.md`](../plan-review/SKILL.md) (WU 2.3).
- It does **not** check Specfuse template coverage. That is [`../template-coverage-check/SKILL.md`](../template-coverage-check/SKILL.md) (WU 2.6).
- It does **not** flip `state: planning` to `state: plan_review`. That is the plan-review skill, after template-coverage has also succeeded.
- It does **not** verify the claims of an issue body. Step 3a reads the default branch to decide whether a feature builds or validates; every claim a brief makes about target-repo state is re-verified at issue-drafting time per [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md) — the two skills have different verification windows and responsibilities.
- It does **not** plan a build feature for behaviour the default branch already has. Step 3a plans one validate-and-pin feature for the repo instead.
- It does **not** leave a QA-execution or live-host feature's environment unnamed, and does not write `exists: true` for a host, a token or a data set nobody confirmed. Step 4a names each piece and resolves the missing ones.
- It does **not** decide that a feature's terminal judge is off or that its live proof is a human step. Step 4b proposes the mode and the reason; the human confirms it at plan review, and the entry cites that answer.
- It does **not** accept an implementation feature above the project's size bound. Step 5a estimates each one and splits along the dependency seam; where no seam exists, the human accepts the larger feature at plan review, with a reason.
- It does **not** plan a regeneration that an open PR already provides. Step 6b consumes it instead.
- It does **not** guess. Every escalation point in the procedure above is `spec_level_blocker` — the specs or routing information is insufficient, and the human (or specs agent) must resolve it before decomposition continues.

## References

- [`/docs/orchestrator-architecture.md`](../../../../docs/orchestrator-architecture.md) §3 (vocabulary, unit types), §6.2 (state machine), §6.3 (transition ownership), §9.2 (template coverage at plan time — this skill's sibling).
- [`/shared/schemas/feature-frontmatter.schema.json`](../../../../shared/schemas/feature-frontmatter.schema.json) — the machine contract this skill's output must validate against (`feature_graph`, ids `FNN`; legacy `task_graph`).
- [`/shared/schemas/event.schema.json`](../../../../shared/schemas/event.schema.json) — the event contract for `feature_graph_drafted`.
- [`/shared/rules/verify-before-report.md`](../../../../shared/rules/verify-before-report.md) — the four-step discipline every action here sits under.
- [`/shared/rules/role-switch-hygiene.md`](../../../../shared/rules/role-switch-hygiene.md) — the re-read requirement before this skill runs.
- [`../../CLAUDE.md`](../../CLAUDE.md) — the PM role config that orchestrates this skill alongside its siblings.
- [`../../issue-drafting-spec.md`](../../issue-drafting-spec.md) — inherited contract the downstream issue-drafting skill must honor; referenced here for the split verification windows.
- [`/docs/default-branch-evidence.md`](../../../../docs/default-branch-evidence.md) — `main_evidence`, `specfuse pm evidence` and the "How the graph was derived" section (#223).
- [`/docs/environment-and-preflight.md`](../../../../docs/environment-and-preflight.md) — `environment`, `preflight`, `project/preflight.yml`, `specfuse pm preflight` and the plan's `## Environment` section (#224).
- [`/docs/close-judge.md`](../../../../docs/close-judge.md) — `close_judge`, the `needs_human` confirmation, `specfuse pm evidence --approval` and the plan's `## Close judge` section (#225).
- [`/docs/feature-size.md`](../../../../docs/feature-size.md) — `size`, the bound in `project/planning.yml`, the split along the dependency seam and the plan's `## Feature size` section (#226).
- [`/docs/regeneration-gate.md`](../../../../docs/regeneration-gate.md) — `regen`, `needs_regen` and how dependents wait (#228).
- [`/docs/orchestrator-implementation-plan.md`](../../../../docs/orchestrator-implementation-plan.md) §"Work unit 2.2 — Task decomposition skill" — the work unit that authored this skill.
