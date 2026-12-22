<!--
Copyright 2026 Specfuse Contributors
Licensed under the Apache License, Version 2.0. See LICENSE.
-->

# Role skills

The step-by-step procedures of the orchestrator's agent roles, one folder per role:
`pm/`, `component/`, `qa/`, `onboarding/`. Each skill is `<role>/<skill>/SKILL.md`, for
example `pm/receive-handoff/SKILL.md`, which registers an initiative from a specs repo's
handoff manifest.

**Managed by `specfuse pm init` / `specfuse pm upgrade`.** In an orchestration repo this
folder is a copy from the installed `specfuse-orchestrator` wheel, so the procedures are
pinned to the wheel like `shared/rules/` and `shared/schemas/`. Do not edit it: the next
upgrade overwrites it. A change belongs upstream, in the orchestrator repo's
`agents/<role>/skills/`, which the wheel build mirrors here.

The agents load them from the role definitions the `specfuse-orchestrator` Claude Code
plugin ships (`agents/pm.md` and the others). In a skill, a link to `../../CLAUDE.md` means
that role definition, and a link into `docs/` points at the orchestrator repo's
documentation, which an orchestration repo does not carry.

In the orchestrator source repo this folder holds only this README; the role folders are
added at build time.
