# Shared execution resources

Features from different initiatives, sessions and component roadmaps can share things the
orchestrator cannot see: a local test bench, per-run functional database pools, containers
started from another feature's worktree, standing end-to-end users. Two features that use
one of them at the same time collide, and each finds out at run time. This page says how to
declare them, so the runner serializes the features that share one and says who holds it
(#209).

## Declaring

**Per feature**, in the initiative registry (`features/INIT-YYYY-NNNN.md`), each
`feature_graph` entry may list what its loop holds while it runs:

```yaml
feature_graph:
  - id: F07
    type: implementation
    depends_on: []
    assigned_repo: acme/api
    resources:
      - {name: bench, mode: exclusive}      # nobody else may hold it meanwhile
      - {name: e2e-users, mode: exclusive}
  - id: F08
    type: implementation
    depends_on: []
    assigned_repo: acme/api
    resources:
      - {name: e2e-users, mode: exclusive}
```

`exclusive`: no other feature may hold the resource at the same time. `shared`: other
`shared` holders are fine, an `exclusive` one is not. Names are kebab-case. The PM writes
them during decomposition when the inputs say a feature needs one, and the human adds or
corrects them during plan review (`feature-frontmatter.schema.json`, `$defs.task.resources`).

**Features that share standing users get the same entry.** Two features that sign in as the
same standing test users (or use the same tenant or seeded records) break each other's
tokens and data when they run together. Give both the same `resources` entry, `exclusive`
(`e2e-users` above): that is the whole mechanism. The PM adds it at decomposition when two
entries' `environment.auth` names the same users (#224,
[`environment-and-preflight.md`](environment-and-preflight.md)).

**Per project**, in `project/resources.yml`, seeded by `specfuse pm init` (and by
`specfuse pm upgrade` when missing) from `shared/templates/resources.yml`:

```yaml
resources:
  bench:
    description: The local functional-test bench (one run at a time).
    check: "cat ~/.acme/bench.lock 2>/dev/null || true"
    exclusive_with:
      - the nightly full-suite run on main takes the bench from 02:00 to 03:00
  e2e-users:
    description: Standing end-to-end test users in the staging tenant.
```

| Key | Meaning |
|---|---|
| `description` | What the resource is, one line. |
| `check` | Optional shell command that prints who holds the resource, or nothing when it is free. See below. |
| `check_timeout_seconds` | Optional; default 10, at most 60. |
| `exclusive_with` | Optional notes on what else takes the resource (a nightly job, a manual procedure). For readers; the orchestrator does not act on them. |

A name a feature uses but this file does not declare is still guarded against other running
features; the runner warns that it is undeclared.

## Who holds a resource

The orchestrator knows two kinds of holder, and only two.

1. **Features it started.** Before `specfuse runner` runs a feature's loop, and before the QA
   dispatcher starts a QA session for a feature that names resources, the driver writes a
   claim file under `.specfuse-run/claims/` in the orchestration repo: the feature, its
   resources, the driver's pid and host, the start time. It removes the file when the run
   ends. A claim whose process is gone (same host, pid no longer alive) is stale and ignored,
   so a crashed driver does not hold a resource forever. A claim from another host cannot be
   checked and counts as held. Claims are shared by every initiative of the orchestration
   repo, so a runner driving one initiative sees what a runner driving another holds.
   `.specfuse-run/` ignores itself (`.gitignore` with `*`): claims are runtime state and are
   never committed.
2. **Whatever a check command reports.** **The orchestrator cannot see sessions it did not
   start**: a loop someone ran by hand, a session on another machine, a nightly job, a
   developer on the bench. The `check` command is how the project tells it about them. It
   runs with `sh -c` in the orchestration repo's root, before every start that needs the
   resource:
   - exit 0 with output: held, by whatever the first line says (`alice@laptop since 09:12`);
   - exit 0 with no output: free;
   - a non-zero exit, a command that cannot start, or a run past the timeout: **unknown**.

   Write it so that "free" exits 0: `cat lock 2>/dev/null || true`, not `cat lock`, which
   fails when the lock file is absent. Keep it fast and free of side effects.

**An unknown check does not block.** The runner prints a warning naming the resource and the
error, and starts the feature. The reasons: a broken or slow probe would otherwise stall
every initiative that names the resource, with nothing failed and nobody told why; the claims
still guard every holder the orchestrator started, which is the collision it can actually
prevent; and the check is a courtesy view of sessions it cannot see, not a lock. This is the
same choice as the `deny-specs-edit` hook, which warns and allows when its script is
missing. If a resource needs a hard lock, give the tools that use it a real lock (the probe
then reads it) rather than relying on the check failing.

## The rule

A feature may start unless, for one of the resources it needs:

- another running feature, of any initiative in this orchestration repo, holds it, and the
  feature's mode or the holder's is `exclusive`; or
- its check command reports a holder. An external holder's mode is unknown, so it blocks
  `shared` needs too: print a holder only when the resource is taken in a way that excludes
  others.

The check and the claim happen under a lock file (`.specfuse-run/claims.lock`), so two drivers
on one machine cannot both decide a resource is free and take it.

## Where the guard sits

`specfuse runner` is the only place an implementation feature's loop is started. It drives one
initiative, features one after the other, so within one runner two features never run at
once; parallelism comes from several runners (one per initiative) and from sessions started
outside the orchestrator. The guard therefore sits at that single dispatch point, just before
the loop runs, and protects across runners and against external holders. The poller only
adopts features into their component repos (it starts nothing), so it has no guard. The QA
dispatcher, which does start sessions, applies the same guard to QA features that name
resources. Both drivers then run the feature's preflight checks, with its resources claimed,
and release them when a check fails
([`environment-and-preflight.md`](environment-and-preflight.md)).

When a feature is blocked:

- the runner prints `[wait] INIT-…/F08: e2e-users (exclusive) is held by INIT-…/F07 (exclusive, pid 4242, since …) — left waiting; the next pass retries`;
- the feature's pass status is `waiting_resource`, not a failure; the summary lists it and
  recommends `WAIT F08: …`, naming the holder;
- the runner moves on to the next feature, exits 0 at the end of the pass, and the next
  `specfuse runner` pass tries again. The QA dispatcher leaves the issue `state:ready`.

## Seeing it

`specfuse pm status` lists, for each feature, the resources it declares and whether a driver
is running it now (`running`), and a `resources` section with every resource's holders, from
any initiative. Add `--check-resources` to also run the check commands and show holders the
orchestrator did not start; without the flag status runs no project command
([`status-json.md`](status-json.md)).

From code, `specfuse.orchestrator.resources.assess(state_root, initiative, *, run_checks=False)`
returns the same verdicts per feature without starting or claiming anything: its needs,
whether it is running, its conflicts (internal or external), unknown checks, undeclared
names, `contenders` (sibling features needing one of the same resources, one side exclusive,
with no `depends_on` path between them) and `blocked`.
