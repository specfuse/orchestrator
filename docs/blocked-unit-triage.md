# Triage of blocked work units

When a loop work unit's agent reports itself blocked, the only record of why is prose. Until
now a person read it, worked out what kind of block it was, and acted. `specfuse pm triage`
does the reading and the routing; every action still ends at your yes or no (#252 option B,
#256 option A, part of #248; see [`autonomous-operation.md`](autonomous-operation.md)).

```bash
specfuse pm triage [--initiative ID] [--dry-run] [--repos-root PATH] [--state-root PATH]
```

The supervisor ([`supervisor.md`](supervisor.md)) runs it for each initiative on every pass.

## What it does

For each unit that is `blocked_human` with a `human_escalation` of reason
`agent_reported_blocked`, once per escalation, it runs the PM's `blocked-unit-triage` skill in
a fresh session (`claude -p`, in the feature's worktree, reading only). The skill writes one
result: the class of the block, why, the evidence, and for some classes a proposal.

| Class | Meaning | What happens |
|---|---|---|
| `plan` | The unit contradicts the code at HEAD, another unit, or the deployed configuration. | The proposed diff to the unit's own file is checked (it must change only that file and apply cleanly) and kept in `.specfuse-run/triage/<id>.patch`; a `needs_human` item asks you to approve it. |
| `spec` | The spec is silent, ambiguous or wrong against the observed behaviour. | A spec issue is filed on the specs repo (`project/specs-handoff-contract.md`'s Specs repo row) with the unit as the triggering task. |
| `generator` | The fix would mean editing generated code, or a generated surface is missing. | The same spec issue route. |
| `environment`, `code`, `other` | | Nothing: the block stays yours, as the supervisor reports it. An environment refusal the loop recognised itself (`could_not_run`) has its own re-arm ([`decision-log.md`](decision-log.md)). |

The skill never proposes an amendment that weakens an assertion, a test or a criterion's
check, changes a consumer-visible contract or the gate's Definition of done, or stands in for
a waiver, a judge-disable or a human step; it picks `other` instead.

## Your answer

Answer with `specfuse pm answer --initiative <INIT> --id <id> --via chat --text '...'`, as the
item's `do` says.

- An answer starting with **yes** (`yes`, `approve`, `go`, `ok`) applies it: the diff is
  applied to the unit's file, the unit is re-armed (`status: pending`, `attempts: 0`, a
  `re_arm_history` entry whose `reason` is your answer and whose `answer_ref` is
  `<INIT>#needs_human/<id>`, as the loop's lint requires), and the change is committed in the
  feature's worktree. The next runner pass runs the unit again.
- Any other answer declines it: the unit stays blocked, the record says `declined`.

For a spec or generator issue, nothing waits on you until the issue is closed (by the specs
agent's triage and the spec pull request you review). Then a `needs_human` item asks whether
to re-arm the unit; if generated code changed, its regeneration (#228) must be merged first.
The specs agent triages the issues when the supervisor runs `spec_issue_dispatcher`, which it
does when the specs repo and its local clone (`project/readiness.yml` `specs.path`) are set.

## Records

`.specfuse-run/triage/<INIT>-<FNN>-<TNN>.json` (runtime state, never committed): the class,
why, the evidence, the escalation it answered, the route, and its status (`proposed`,
`applied`, `declined`, `filed`, `left`).
