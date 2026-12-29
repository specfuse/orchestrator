# Project

This directory holds the orchestration repo's **project-level coordination artifacts**: the things that describe the project as a whole rather than any one initiative. The onboarding agent (`/onboard`, a meta-role) produces and maintains most of them; humans and the other agents read them.

## What `specfuse pm init` writes here

`specfuse pm init` seeds this directory with six files. `specfuse pm upgrade` creates any of the last five that is missing and never overwrites one that exists: from then on they are yours.

- **`NEXT_STEPS.md`**: your next commands after `init`.
- **`README.md`**: this file.
- **`specs-handoff-contract.md`**: the consumer contract for the specs handoff. It says what a handoff manifest from the specs repo must contain: its eleven sections and their formats, the freshness rule, and hard constraints HC-1 to HC-8. The specs repo's `specfuse-authoring` kit (`/prepare-handoff` and its `handoff-composer` agent) reads it from here and stops when it is absent. The PM agent's `receive-handoff` holds manifests to it.
- **`coordination-conventions.md`**: the project's coordination rules at the specs seam, §1 to §11: operation classification (§2), `spec_level_blocker` (§4), async classification (§7), direction of reference (§10), verification cadence (§11) and the rest. The authoring kit cites it by section number.
- **`readiness.yml`**: what `specfuse pm readiness` reads to rate whether an initiative can be delivered smoothly: the generator repo and its changelog, the areas an initiative can need, the component repos and their blocking label (`docs/readiness.md` in the orchestrator repo). It works partly filled in.
- **`resources.yml`**: the shared execution resources features hold while their loops run (a local bench, a database pool, standing end-to-end users): a description of each, and an optional `check` command that prints who holds it when that is a session the orchestrator did not start. A registry entry names what it needs (`resources: [{name, mode: exclusive|shared}]`), and `specfuse runner` will not start a feature while a resource it needs is held. Seeded empty, with a commented example.
- **`preflight.yml`**: the checks that say whether a run's environment is there (the local host answers, the development certificate is valid, the standing test users can sign in): for each, a command and the exit code expected of it. A registry entry names the ones it needs (`preflight: [name, ...]`), and `specfuse runner` and the QA dispatcher run them before starting the feature; a failed check stops the dispatch as "could not run" instead of spending a session that tests nothing. `specfuse pm preflight` runs them on request. A check must not echo a secret: its output is printed. Seeded empty, with a commented example.
- **`planning.yml`**: the bounds the PM measures a plan against. Today one: `feature_size` (`max_work_units`, `max_gates`), the largest implementation feature the PM plans without asking you. The PM estimates each implementation feature on its registry entry (`size: {work_units, gates, ...}`); one above the bound is split along the dependency seam, so each dependent feature waits only for the slice it needs, or you accept it with a reason at plan review. Seeded with the defaults, 12 work units and 2 gates (`docs/feature-size.md` in the orchestrator repo).
- **`limits.yml`**: what the drivers enforce so an approved initiative can run unattended: `initiative` (`max_cost_usd`, `max_agent_hours`, with per-initiative values under `initiatives`) and `running.max_features`, the feature loops and QA sessions running at once. At a limit the runner and the QA dispatcher start nothing more for the initiative. Seeded with no limits (`docs/limits.md` in the orchestrator repo).
- **`autonomy.yml`**: the transitions you let the orchestrator take alone, project-wide or per initiative (`initiatives`). Two dials: `qa_execution_close` (`human` or `auto-on-pass`: the poller closes a reviewed `qa_execution` task whose latest run passed, with no regression open) and `gate_arm` (`review` or `auto-on-plan`: the runner arms a gate's successor when the gate ran on plan and the loop's arm predicate passed). Seeded with every dial at its human default (`docs/autonomous-operation.md` in the orchestrator repo).
- **`merge.yml`**: the repos whose pull requests go to GitHub's own auto-merge, each with `auto_merge: true` and every trust threshold (`since`, `min_closes_judged`, `max_disagreement_rate`, `max_human_overrides`, `max_regressions`; no defaults). Only `autonomy: auto` features, only while `specfuse pm trust` keeps the repo under all of them; a breach or a stop cancels it. The merge-ready notice needs nothing here. Seeded with no repo (`docs/merge-trust.md` in the orchestrator repo).
- **`generation.yml`**: how this project runs its code generator — the checkout to run in, the `list`, `preview` and `run` commands (`{targets}` replaced by the run's targets), the target that regenerates everything, the checkouts a run writes into, and the log patterns that mean a spec validation error. The PM's `regeneration-run` skill reads it; seeded empty, it asks you for the command instead of guessing (`docs/regeneration-gate.md` in the orchestrator repo).
- **`role-notes.md`**: the one supported place for facts particular to this project that the agents read after their role file — which repos have no merge watcher, where goal files live, who owns a hand-off — under `## All roles` and `## <role>`. Facts only: procedures belong upstream (an issue on the orchestrator repo), settings in the `.yml` files here. `specfuse pm notes check` checks it; `specfuse pm notes show --role <role>` prints what an agent of that role reads.

Both contracts are seeded from the orchestrator's templates with `TODO(project):` markers where the project must decide something. `/onboard` walks those markers with you. The current templates ship in `shared/templates/` after `specfuse pm upgrade`: diff them against your copies to pick up revisions. `resources.yml` carries a `TODO(project):` marker too: list your resources when features start sharing one. So does `preflight.yml`: declare checks when a QA or live-host feature needs a running host. `planning.yml` needs no filling in: it is seeded with the default bound.

## What the onboarding agent adds

- **`manifest.md`**: top-level project metadata: name, primary operator(s), default autonomy, target cadence, the involved repos with one-line summaries, and the product reference repo. Created by the `repo-inventory` skill (or `bootstrap-greenfield` on a greenfield project).
- **`repos/<repo-slug>.md`**: one file per involved component repo: purpose, tech surface, current state, spec coverage, orchestrator-readiness gaps and onboarding actions. Maintained by `repo-inventory`.
- **`integration-plan.md`**: brownfield only: phased adoption plan, risk register, success criteria. Created by `integration-plan`.
- **`bootstrap-checklist.md`**: greenfield only: the setup checklist from "I have an idea" to "first feature ready to draft". Created by `bootstrap-greenfield`.

## Optional files

- **`tracks.yml`**: the roadmap tracks this project splits its initiatives into, in roadmap-section order. Each entry is a kebab-case `id`, a `title` and an optional `description`. A registry's `track` must then name one of them; `specfuse validate-frontmatter` errors on an undeclared track and warns on a registry with none, so a project can adopt tracks gradually. Without this file, or with an empty list, any kebab-case `track` is accepted. Example:

  ```yaml
  tracks:
    - id: product
      title: Product
    - id: platform
      title: Platform
      description: Infrastructure and tooling.
  ```
- **`themes.yml`**: the planning themes this project groups its initiatives under. Same shape and rules as `tracks.yml`: a registry's `theme` must name one of them, and without this file any kebab-case `theme` is accepted. One theme per initiative. Themes are independent of tracks: a theme can hold initiatives from several tracks, and no theme name is built in. Example:

  ```yaml
  themes:
    - id: billing
      title: Billing
    - id: compliance
      title: Compliance
      description: Regulatory and audit obligations.
  ```

## What does *not* live here

- **Product brainstorming, business decisions, feature ideation.** Those live in the project's product reference repo, upstream of the orchestrator. The orchestrator picks up at intake, when a discussed idea crystallizes into an initiative.
- **Per-initiative artifacts.** `features/`, `events/` and `inbox/` hold those.
- **Agent configurations.** The `specfuse-orchestrator` plugin provides them.
- **Cross-cutting rules, schemas and templates.** `shared/` holds those, synced from the installed wheel by `specfuse pm upgrade`.

## Reading order

If you have just cloned an orchestration repo and want to understand the project it manages:

1. `manifest.md` for the project overview.
2. `repos/*.md` for the component-repo landscape.
3. `specs-handoff-contract.md` and `coordination-conventions.md` for how specs reach the orchestrator.
4. Brownfield: `integration-plan.md` for the rollout state. Greenfield mid-bootstrap: `bootstrap-checklist.md`.
