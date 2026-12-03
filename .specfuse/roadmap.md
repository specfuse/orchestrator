---
project: specfuse-orchestrator
---

# Roadmap

The master plan for this repository. Each feature lives in its own folder under
`.specfuse/features/` with a `PLAN.md` (task graph), `GATE-NN.md` files, and
`WU-*.md` files. This roadmap owns *feature* definitions and *feature* status; the
PLAN owns the *graph*; GATE files own *gate* status; WU files own *work-unit* status.
One fact, one home — the same split the Specfuse Orchestrator uses, so this folds in
unchanged.

Detail a feature's first-gate work units when you are ready to start it; the gate
after that is drafted for you by the prior gate's plan-next. Until you start a
feature, a one-line entry here is enough.

Add your first feature with **`/roadmap-add`** (it auto-picks the next
`FEAT-YYYY-NNNN` ID and writes the row + detail section), or add a row by hand in
the canonical column order below.

| Feature ID     | Title | Status | Folder | Detail |
|----------------|-------|--------|--------|--------|
| FEAT-2026-0001 | Local-first, location-agnostic `init` (adoption feature A) | done  | — | [→ archive](roadmap-archive.md#feat-2026-0001) |
| FEAT-2026-0002 | Drivers resolve agent versions from the package (adoption feature B) | done | agent-version-from-package | [→ archive](roadmap-archive.md#feat-2026-0002) |
| FEAT-2026-0003 | E2E-capable QA contracts: test tiers, components, stack manifest | done | — | [→ archive](roadmap-archive.md#feat-2026-0003) |
| FEAT-2026-0004 | Structured human decisions and an interactive initiative review page | planned | — | [→ detail](#feat-2026-0004) |
| FEAT-2026-0115 | Release check: one go/no-go for a generator update across components | planned | — | [→ detail](#feat-2026-0115) |

Status: `planned` → `active` → `done` (or `abandoned`).

<a id="feat-2026-0004"></a>
## FEAT-2026-0004 — Structured human decisions and an interactive initiative review page

**Why.** The first initiative driven end to end through the orchestrator
(RestoManager INIT-2026-0012, December 2026) reached plan review with five open
decisions: whether to keep a feature the handoff manifest missed, a cross-repo
dependency, a stale `templates.yaml`, autonomy levels, and QA cardinality.
They existed only as prose in the plan file. To answer them, the human needed a
hand-built HTML page laying out each decision's options, pros, cons and
recommendation (prototype: RestoManager orchestrator
`docs/viz/init-2026-0012-plan.html`), and then had to copy the answers back into
chat for the PM to re-ingest. Nothing machine-readable records the question,
the options, the recommendation or the answer. The loop has the same kind of
moment in `/arm-gate`, `/answer-escalation` and `/block-feature`. A further gap:
the PM skills this work builds on (`feature-decomposition`, `plan-review`,
`initiative-status`, `roadmap-sync`, `draft-initiative`, `codegen-run`) exist
only in the RestoManager downstream at PM 1.9.2, while the package ships PM
1.6.5 with the legacy `task-decomposition`.

**Goal.**
- Define a decision record: question, context, the options with pros and cons,
  a recommendation with its reason, the answer, who answered and when, and a
  note. It is stored beside the plan (for example
  `features/INIT-YYYY-NNNN-decisions.yaml`) as the single source of truth.
- PM skills write their open decisions into that record.
- A generator renders a self-contained review page per initiative from the
  registry, the plan, the event log and the decisions: lifecycle, feature
  dependency graph, progress, and decisions.
- A `specfuse-orchestrator review <INIT>` command serves the page locally and
  writes the human's answers back to the decisions file, then runs the
  plan-review re-ingest.
- Prerequisite: port the downstream PM 1.9.2 skills into the package.
- Decide whether the decision schema belongs in core, so the loop's human
  checkpoints can reuse it.

**Benefits.**
- The human answers every decision in one place, with the options laid out,
  and never copies text into chat.
- The PM reads the answers deterministically.
- Each initiative keeps an auditable record of what was decided and why.
- The same page follows the initiative's progress through `generating` and
  `in_progress`.
- The package catches up with the downstream PM, so other adopters get
  initiative→feature planning.

**Status: planned.**

<a id="feat-2026-0115"></a>
## FEAT-2026-0115 — Release check: one go/no-go for a generator update across components

**Why.** A generator release or kit pin bump reaches every component repo at once. Each component can audit its own regen with loop's `/specfuse:adopt-regen`, which writes `.specfuse/regen-check/latest.json`, but nothing answers whether the project can adopt generator X and what it costs across all components. Today an operator collects those files by hand (issue #115).

**Goal.** An orchestrator skill that, for a named generator version, reads every component's latest `adopt-regen` result (flagging missing, stale or incomplete ones), prints one go/no-go (blocked by any generator-owned finding, otherwise the summed adoption plan per component), and on the operator's go-ahead dispatches each component's `land` to its component agent in dependency order. Starts once `adopt-regen` lands on loop's `main`; today it exists only on loop's `feat/adopt-regen-skill` branch.

**Benefits.** One project-level answer instead of collecting per-component files by hand; reads `adopt-regen`'s `schema: 1` result rather than redefining it; no per-project dashboards.

**Status: planned.**

## Notes

- Correlation IDs are allocated here, sequentially per year: `FEAT-YYYY-NNNN`. Work
  units take `FEAT-YYYY-NNNN/TNN`. The same scheme threads commits (trailer
  `Feature: FEAT-YYYY-NNNN/TNN`), the per-feature event log, and — at fold-in —
  GitHub issues across repos.
- The feature folder name carries the full ID plus a slug, so it greps, sorts, and
  threads cleanly.
- **Read `.specfuse/LEARNINGS.md` before detailing a new feature.** It is the
  accumulated output of every gate's lessons step and exists to make the next plan
  better than the last.
