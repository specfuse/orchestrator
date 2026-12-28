# Limits and the stop switch

An approved initiative can only run unattended inside limits you set once and the
orchestrator enforces: what one initiative may spend, how much agent time it may take, how
many features run at once, and one switch that stops every driver (#249, part of #248; see
[`autonomous-operation.md`](autonomous-operation.md)).

## `project/limits.yml`

Seeded by `specfuse pm init` (and by `specfuse pm upgrade` when absent) from
`shared/templates/limits.yml`, with every value `null`: as seeded, nothing is limited. The
file is yours once written; `upgrade` never overwrites it.

```yaml
initiative:                 # every initiative
  max_cost_usd: 300
  max_agent_hours: 40
initiatives:                # per-initiative values, over the block above
  INIT-2026-0040: {max_cost_usd: 600}
running:
  max_features: 2           # feature loops and QA sessions running at once
```

| Key | Meaning |
|---|---|
| `initiative.max_cost_usd` | Agent spend one initiative may reach, in USD. |
| `initiative.max_agent_hours` | Agent time one initiative may reach, in hours, summed over attempts. Not time since approval, which includes the time the initiative waited on you. |
| `initiatives.<INIT>.*` | The same keys for one initiative; each replaces the value above for it. |
| `running.max_features` | Features running at once across every initiative of this orchestration repo: implementation loops started by `specfuse runner` and sessions started by the QA dispatcher. |

A value that is absent or `null` is no limit. A value that is not a number above 0 (a whole
number for `max_features`), or a key that is not a limit, is printed as a warning and ignored.

## What is counted

The agent spend recorded in the loop folders of the initiative's implementation features:
each `attempt_outcome`'s `cost_usd` and `duration_seconds`, and each `judged` event's
`usage.cost_usd` (the terminal judge). A feature's folder is read on the branch it runs on
(see [`feature-locations.md`](feature-locations.md)), else in its repo's main checkout, where
it lands once the feature merges.

Not counted: QA sessions, which do not record their cost today, and any agent session the
orchestrator did not start.

## Where it is enforced

| Driver | Check | At a limit, or under a stop |
|---|---|---|
| `specfuse runner` | Before it starts each feature's loop | Starts nothing more for the initiative. The feature's pass status is `over_budget` or `stopped`; no attempt is made. The summary names the limit and the measured value, or the stop, and the runner exits **4**. |
| QA dispatcher | Before it claims a QA issue | Starts no QA session; the issue keeps `state:ready`. A one-pass run exits 4. |

`running.max_features` is checked where a driver claims a feature, under the same lock as the
shared resources ([`execution-resources.md`](execution-resources.md)): over the cap, a feature
is left waiting (`waiting_resource`), its summary line names what is running, and the next
pass retries.

A limit stops what has not started. A work unit already running finishes, so the spend can
end above the limit by what that unit costs.

## The stop switch

```bash
specfuse pm stop [--initiative INIT-2026-0040] [--reason "deploy freeze"]
specfuse pm resume [--initiative INIT-2026-0040]
```

`stop` writes a record under `.specfuse-run/stop/` (runtime state, never committed): one per
initiative, or one for every initiative without `--initiative`. Every driver reads it before
it starts a feature. `resume` removes the initiative's record; without `--initiative` it
removes every record.

## Seeing it

`specfuse pm limits [--initiative ID] [--json]` prints each initiative's spend against its
limits, what it has reached, and any stop. `specfuse pm status` shows the same per initiative
(`initiatives[].limits` in `--json`, [`status-json.md`](status-json.md)).
