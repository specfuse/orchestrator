---
name: receive-handoff
description: "Register an initiative from a specs repo's published handoff manifest (spec-before-mint): mint the next INIT-YYYY-NNNN in this orchestration repo, write its registry entry with specs_source / specs_authored_by, validate it, and print what is left to do in the specs repo. Use when the operator hands over a manifest path, says a handoff was published, or asks to receive, register or mint an initiative from a manifest."
---

<!--
Copyright 2026 Specfuse Contributors
Licensed under the Apache License, Version 2.0. See LICENSE.
-->

The consumer half of the specs seam: the specs repo's `prepare-handoff` publishes a
manifest and mints nothing; this orchestration repo registers the initiative and is the
only writer of its own registry.

## Process

1. Switch into the **PM agent** role: read this plugin's bundled `agents/pm.md`.

2. Read the procedure, pinned to the installed wheel:
   `shared/skills/pm/receive-handoff/SKILL.md` in this orchestration repo. If it is
   missing, stop and tell the operator to run `specfuse pm upgrade .` (the substrate
   predates the wheel that ships it).

3. Follow it step by step. In short:
   - Take the manifest path from the operator; if it does not resolve, stop. Never search
     for one.
   - Fetch the specs repo and run `specfuse pm handoff check --manifest <path>`. Any
     finding (missing or blank section, bad header, open §7 blockers, stale) stops the
     receipt before anything is minted; report the findings, repair nothing.
   - A `FEAT-` manifest may be keyed (`FEAT-<KEY>-YYYY-NNNN`, from a specs repo with a
     project key); the check accepts it and the receipt goes on the same way.
   - A manifest keyed by `INIT-YYYY-NNNN` came from the dossier-only path, where the specs
     side already minted the initiative: confirm `/features/<INIT>.md` exists and stop
     (nothing to mint; escalate if the entry is missing).
   - Mint the next `INIT-{year}-NNNN` from this repo's `/features/` only.
   - Propose `involved_repos` from the manifest's consumer-repo hint and have the operator
     confirm or correct it before anything is written.
   - Write `/features/INIT-YYYY-NNNN.md` from `shared/templates/feature-registry.md` at
     `state: planning`, with `specs_source` and `specs_authored_by` together, and a
     `next_step` whose `owner` is a member of the schema's enum (`pm-agent`, not `pm`).
     If decomposition must wait for something outside the initiative (another repo's
     issue or PR, a tool release), add each as a typed `next_step.blocked_by` entry
     beside `blocking_on`; the poller hands the step back once all have cleared.
   - `specfuse validate-frontmatter --file features/INIT-YYYY-NNNN.md` must pass before
     the entry is committed.
   - Print what is left in the specs repo (flip the dossier to `minted`); do not edit it.

4. Record the initiative's creation in its event log per the PM role's output artifacts.
