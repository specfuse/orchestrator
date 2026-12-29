<!--
Seeded by `specfuse pm init` (or `specfuse pm upgrade`, when absent) from the orchestrator's
template `shared/templates/role-notes.md` (template version 1). This file is yours once
written: `upgrade` never overwrites it. `specfuse pm notes check` checks it.
-->

# Project notes for the orchestrator's agents

Every agent the orchestrator starts in this repo reads its role file
(`shared/agents/<role>/CLAUDE.md`, installed and overwritten by `specfuse pm upgrade`) and then
the section of this file for its role, plus "All roles". This is the one supported place for
what is particular to this project, so nobody has to keep a copy of the role files.

**What belongs here: facts an agent cannot find out on its own.** Which repos have no merge
watcher; where goal files or a status panel live; who owns a hand-off (the generator, a
release, a deploy); a repo's quirk that changes nothing the agent does but saves it a search.
One line each, with the reason when it is not obvious.

**What does not.**

- **A procedure** — an extra step, a changed step, a step to skip. Those are the role's and
  belong upstream, in an issue on the orchestrator repo; a procedure written here is a copy
  of the role files under another name, and it drifts the same way.
- **A setting that changes what the orchestrator does.** Those are the `project/*.yml` files:
  `generation.yml` (how the generator runs), `preflight.yml`, `resources.yml`, `planning.yml`,
  `limits.yml`, `autonomy.yml`, `merge.yml`, `readiness.yml`.
- **Anything that contradicts a role file or a shared rule.** Where they disagree, the role
  file wins and the note is wrong: fix the note, or raise the disagreement upstream.

`specfuse pm notes check` refuses a section that reads like a procedure (a `Step` heading, a
numbered list longer than five items) and a file over 200 lines.

## All roles

## pm

## qa

## component

## onboarding
