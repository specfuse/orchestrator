<!--
Copyright 2026 Specfuse Contributors
Licensed under the Apache License, Version 2.0. See LICENSE.
-->

# Role files

The role definition of each orchestrator agent, one folder per role: `pm/CLAUDE.md`,
`qa/CLAUDE.md`, `component/CLAUDE.md`, `onboarding/CLAUDE.md`. A session the orchestrator
starts in this repo reads its role from here: the QA dispatcher points every QA session at
`qa/CLAUDE.md` (#283).

**Managed by `specfuse pm init` / `specfuse pm upgrade`.** In an orchestration repo this
folder is a copy from the installed `specfuse-orchestrator` wheel, pinned to it like
`shared/skills/`. Do not edit it: the next upgrade overwrites it. The copy's links to the
role's skills point at `shared/skills/<role>/`; a link into `docs/` points at the orchestrator
repo's documentation, which an orchestration repo does not carry. A change belongs upstream, in
the orchestrator repo's `agents/<role>/CLAUDE.md`, which the wheel build mirrors here.

In the orchestrator source repo this folder holds only this README; the role files are added
at build time.
