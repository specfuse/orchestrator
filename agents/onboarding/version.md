# Onboarding agent version

Current version: **0.2.1**

**Phase 4.5 interlude — pre-real-project draft.** Skills are v0.1 working drafts intended to be exercised against a real project (greenfield or brownfield) and hardened based on what surfaces. Not frozen; expect changes.

## Changelog

- `0.2.1` — #276: `CLAUDE.md` gains §"Project notes": after the role file and the shared rules, the agent reads the `## All roles` and `## onboarding` sections of `project/role-notes.md` when it exists (facts particular to the project, never procedures), and a note never overrides the role file or a shared rule. The plugin agent says the same. Patch-level bump.
### 0.2.0 — 2026-12-21 (specs-seam contracts, #173)

New responsibility and procedural step: fill in the project-specific placeholders of the
two specs-seam contracts `specfuse pm init` now seeds in `/project/`
(`specs-handoff-contract.md`, `coordination-conventions.md`, from
`shared/templates/`). `repo-inventory` gains Step 4 (walk the `TODO(project):` markers
with the human once the product reference repo is known; never renumber the sections
the authoring kit cites); its verification and event steps become 5 and 6.
`bootstrap-greenfield`'s checklist gains the matching Phase 3 item. The `/onboard` skill
and the flattened plugin agent carry the same step.

**Justification.** The authoring kit's `/prepare-handoff` and `handoff-composer` read both
files from the orchestration repo and stop when they are absent, and say onboarding writes
them; nothing did, so every project hand-wrote stand-ins that could drift from what the
producer reads. Minor bump: a new procedural step and output surface, no change to an
existing artifact's shape. The role is not frozen (Phase 4.5 draft), so no freeze
exception is needed.

### 0.1.1 — 2026-08-08 (suite command migration)

`bootstrap-greenfield` updated for specfuse 0.11.0: the suite is driven through the
single `specfuse` command and the umbrella hard-depends on every component, so the
checklist now says `uv tool install specfuse` (no extras, no `--include-deps`) and
`specfuse pm init` / `specfuse --version` in place of `pip install
specfuse-orchestrator`, `pipx install specfuse[orchestrator]`, and the flat
`specfuse-orchestrator` commands. Doc-only change; no procedural step or contract
modified.

### 0.1.0 — 2026-04-26 (Phase 4.5 WU)

Initial draft of the onboarding agent — a meta-role that operates project-wide rather than per-feature, runs once at integration time and rarely thereafter. Adds three skills:

- `repo-inventory` — inventories the project's repos, produces per-repo readiness assessments under `/project/repos/`.
- `integration-plan` — for brownfield projects, drafts a phased transition plan at `/project/integration-plan.md`.
- `bootstrap-greenfield` — for new projects, drafts a setup checklist at `/project/bootstrap-checklist.md`.

Companion to the upcoming Phase 5 config-steward meta-role; both operate on the orchestration repo's own workspace rather than per-feature.
