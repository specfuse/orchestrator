# Operator runbook — from idea to `planning`

Turning an idea into a validated, planning-ready initiative is **authoring-plane** work: the
specs agent does it, in an interactive Claude Code session opened in the **product specs
repo**. The orchestrator does not ship that agent. It ships in the `specfuse-authoring`
plugin ([`specfuse/authoring`](https://github.com/specfuse/authoring)), which carries the
specs agent and its skills; the split is recorded in
[`decision-authoring-execution-boundary.md`](decision-authoring-execution-boundary.md). The
orchestrator picks the initiative up at `planning`.

For everything after `planning` (PM decomposition, component implementation, QA, inbox
handling, escalations), see [`operator-pipeline-reference.md`](operator-pipeline-reference.md).

## Prerequisites

- **Product specs repo** with the plugin enabled. In Claude Code:

  ```
  /plugin marketplace add specfuse/specfuse
  /plugin install specfuse-authoring@specfuse
  ```

  `specfuse authoring init` wires it into the repo's `.claude/settings.json`
  (`"specfuse-authoring@specfuse": true`). Pull newer skills with
  `/plugin update specfuse-authoring@specfuse`.
- **Orchestration repo** checked out beside it, upgraded with `specfuse pm upgrade`. The specs
  agent writes the initiative registry (`features/INIT-YYYY-NNNN.md`) and its event log
  (`events/INIT-YYYY-NNNN.jsonl`) there, and validates them there.
- **The `specfuse` suite** on `PATH` (`uv tool install specfuse` or `pipx install specfuse`):
  `specfuse validate-event`, `specfuse validate-frontmatter` and the spec validator.
- **`gh`** authenticated, for spec issues and the backlog's GitHub issues.

## The flow

| Step | Skill (`specfuse-authoring`) | Result |
|---|---|---|
| Capture an idea | `ideation-capture` | a backlog row and a stub dossier in the specs repo |
| Shape it until it is ready | `ideation-shape` | a `ready` dossier (and any bundling decision) |
| Groom the backlog | `ideation-groom` | stale, duplicate and ready items surfaced |
| Mint the initiative | `initiative-intake` | `features/INIT-YYYY-NNNN.md` in `drafting`, `initiative_created` |
| Draft the specs | `spec-drafting` | spec files under `/product/` |
| Validate them | `spec-validation` | `drafting → validating → planning` |
| Triage spec issues later | `spec-issue-triage` | the issue fixed in `/product/` or routed |

The order of minting and drafting is the project's choice: the plugin's default for spec-first
projects is to author the specs first and mint from the handoff manifest. The skills
themselves are the procedure; this page does not repeat them.

Once the initiative is in `planning`, open a PM session in the orchestration repo
(`/pm`, or the PM role file in `shared/agents/pm/`) and hand it the `INIT-` id.

**Assurance tier.** If the project declares tiers in `project/planning.yml`, the initiative
records one at intake ([`assurance.md`](assurance.md)). The plugin's `initiative-intake` does
not ask for it yet (specfuse/authoring#241): until it does, set `assurance.tier` in the
registry frontmatter by hand right after the mint.

## Coming from a local copy of the specs role

Projects that adopted the orchestrator before the move may still have the specs role as files:
`agents/specs/` in the orchestration repo, and a copy under `.specfuse/agents/specs/` (with its
skills linked into `.claude/skills/`) in the specs repo. Nothing upgrades them, and the plugin
is ahead of them. `specfuse pm upgrade` prints a note when it finds `agents/specs/`, or any
other `agents/<role>/` copy.

To retire them:

1. Enable `specfuse-authoring` in the specs repo (above).
2. Check the copy for anything that is only there. Project facts belong in the orchestration
   repo's `project/role-notes.md`; settings in `project/*.yml`. Procedure that the plugin lacks
   is an issue on `specfuse/authoring`, not a local edit.
3. Delete `agents/specs/` from the orchestration repo, and `.specfuse/agents/specs/` plus its
   `.claude/skills/` links from the specs repo. Otherwise each skill loads twice, once under
   the copy's name and once as `specfuse-authoring:<skill>`.

Names that changed: `backlog-groom` is `ideation-groom`; `feature-intake` is
`initiative-intake`. The plugin adds `ideation-publish` and `prepare-handoff`.

## Common gotchas

- **Don't bump state by hand.** Each transition is owned by one role and skill; a manual
  `state:` edit breaks the event-log audit. `specfuse pm transition` is the checked way for the
  states the orchestrator owns.
- **`/business/` is off-limits** to every agent ([`never-touch.md`](../shared/rules/never-touch.md) §4).
- **One initiative per session.** Several in one session muddle correlation IDs.
- **`tail -1 log | json.tool` fails on a blank trailing line.** Use
  `grep -v '^$' log | tail -1 | python3 -m json.tool`.
