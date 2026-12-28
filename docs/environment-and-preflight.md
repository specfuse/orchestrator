# Environment and preflight for QA and live-host features

A `qa_execution` feature, and any feature whose acceptance needs a running host (an
end-to-end journey, a contract test against a deployed service), depends on things no
implementation feature of the plan may build: a host to run against, tokens from an identity
provider, seeded data. Nothing at decomposition or plan review asked whether that
environment existed, and nothing checked it before a run was dispatched. What that cost, in
one project:

- a QA-execution feature blocked after every implementation feature had merged (no audience
  for the tokens its plan needed, no way to mint them for the test users, no runner for the
  live host); four features were added mid-flight to build the environment;
- a test plan and an end-to-end journey asserted behaviour only a real OAuth client with a
  consent grant can show, against fixtures that use a password grant; the assertion could
  never pass and held up three features;
- one QA run was dispatched three times, and the first two tested nothing (an expired local
  HTTPS development certificate, then a stale password typed by hand); each cost a full agent
  session;
- two features that share standing test users ran at the same time and broke each other's
  tokens.

Three things answer this (#224): the environment is **named at decomposition** and shown in
the plan; the project declares **preflight checks** that the drivers run before starting a
feature; and features that share standing users get **the same `resources` entry**.

## The environment, on the graph entry

On each `qa_execution` entry of `feature_graph` (or `task_graph`), and on any other entry
whose acceptance needs a running host, in the registry and in the plan file's YAML block:

```yaml
feature_graph:
  - id: F03
    type: implementation
    depends_on: []
    assigned_repo: acme/api
    main_evidence: {status: not-found, commit: f35d0533f, searched: "git grep -i 'consent'", approach: build}
  - id: F05
    type: qa_execution
    depends_on: [F02, F03, F04]
    assigned_repo: acme/api
    preflight: [api-up, dev-cert, test-users]
    resources:
      - {name: e2e-users, mode: exclusive}
    environment:
      host:
        needs: "the API and the web app on the local HTTPS host"
        exists: true
      auth:
        needs: "access tokens for the two standing test users, audience `orders`"
        identity_provider: "authorization-code grant with a consent screen; the fixtures' password grant cannot show consent"
        exists: false
        resolution: {kind: feature, feature: F03}
      data:
        needs: none
```

`environment` always has three pieces: `host`, `auth`, `data`. An entry whose `host` is
needed also says how its close is judged, in `close_judge` (#225,
[`close-judge.md`](close-judge.md)): the loop's terminal judge may not reach that host.

| Field of a piece | Meaning |
|---|---|
| `needs` | What the feature needs from this piece, in a sentence. `none` when it needs nothing of this kind: the explicit statement, so a piece nobody thought about cannot pass for one that is not needed. |
| `exists` | `true` or `false`: whether what is needed exists today, usable by the agent that will run the feature. Required unless `needs` is `none`. |
| `identity_provider` | On `auth`: what the feature's assertions need from the identity provider (grant type, consent, audience, claims). Required when `auth` is needed. This is where "the assertion needs a consent grant and the fixtures use a password grant" is found before the plan is approved. |
| `resolution` | Required when `exists` is `false`: how the plan resolves the missing piece (below). |
| `note` | Optional free text shown with the piece (how it is known to exist, where it lives). |

A piece that does not exist is resolved in one of three ways:

| `resolution` | Meaning | The check also requires |
|---|---|---|
| `{kind: feature, feature: FNN}` | A feature of this graph builds it. | `FNN` is in the graph, is not the entry itself, and the entry depends on it, directly or through other features. Otherwise the feature could be dispatched before its environment exists. |
| `{kind: scoped, note}` | The plan is scoped to what exists: the assertions that need the missing piece were dropped or changed. | `note`: what was left out. |
| `{kind: moved, note}` | The assertions that need it (or the whole QA pair) were moved to where the environment will exist. | `note`: where. When the whole pair moves, its entries leave this graph. |

Both fields are optional in
[`feature-frontmatter.schema.json`](../shared/schemas/feature-frontmatter.schema.json), which
checks their shape only: a registry written before they existed validates as before.

## The check: `specfuse pm evidence`

The environment is checked by the command that checks default-branch evidence
([`default-branch-evidence.md`](default-branch-evidence.md)), not by a second one: both ask,
at the same two points, whether the graph was compared with what exists before the human
approves it.

```sh
specfuse pm evidence --initiative INIT-2026-0050 [--check] [--strict] [--from-plan] [--markdown] [--json]
```

- `--check` exits `1`, with an `error:` line naming the feature and its repo, on any of:
  - a `qa_execution` entry with no `environment`;
  - an entry of another type that declares `preflight` checks and has no `environment` (it
    says it needs a host);
  - an `environment` without one of `host`, `auth`, `data`, or a piece without `needs`;
  - a needed piece without `exists`, or a needed `auth` without `identity_provider`;
  - a piece with `exists: false` and no `resolution`, or a resolution that resolves nothing
    (an unknown `kind`, a `feature` that is not in the graph or that the entry does not
    depend on, `scoped` or `moved` without a `note`);
  - a `preflight` name that `project/preflight.yml` does not declare.
- It warns, without failing, when an entry needs a host and declares no preflight check.
- `--from-plan` reads the graph from the plan file and also requires the plan's
  "Environment" section to exist and to name each such feature (only when the graph has one).
- `--markdown` prints the plan's "How the graph was derived" and then its "Environment"
  section.
- `--json` adds `environment`: one row per QA-execution or live-host entry,
  `{id, type, assigned_repo, recorded, pieces: {host, auth, data}, preflight}`; each piece is
  `{needs, needed, exists, resolution}` or null when it is not recorded.

Entries of other types that name no environment and declare no preflight check are not
checked. As for default-branch evidence, the check is enforced only while the registry state
is `planning` or `plan_review`; a plan approved earlier is reported and exits `0`, unless
`--strict`.

| Where | On a finding |
|---|---|
| `task-decomposition` Step 4a records it, Step 7 checks it | The graph is not written. |
| `plan-review` Phase A, before emission | No plan file, no state flip, no `plan_ready`. |
| `plan-review` Phase B, re-ingest (`--from-plan`) | No write to the registry; `spec_level_blocker`. |

## The plan's "Environment"

The plan file shows the record after "How the graph was derived" and before its graph block:

```markdown
## Environment

What each QA-execution or live-host feature needs running, and whether it exists today
(#224). A piece that does not exist names the feature that builds it, or how the plan was
scoped or the assertions moved.

- **F05** (`acme/api`, qa_execution; preflight: api-up, dev-cert, test-users):
  - host: the API and the web app on the local HTTPS host — exists today.
  - auth: access tokens for the two standing test users, audience `orders`; from the identity provider: authorization-code grant with a consent screen; the fixtures' password grant cannot show consent — does not exist today; built by F03.
  - data: not needed.
```

The fields are canonical; the section is their rendering. The PM may add prose under the
generated lines (a check the project should declare, a piece the human should confirm).

## Preflight checks

### Declaring them

**Per project**, in `project/preflight.yml`, seeded empty by `specfuse pm init` (and by
`specfuse pm upgrade` when missing) from `shared/templates/preflight.yml`; never overwritten
once it exists:

```yaml
checks:
  api-up:
    description: The local API answers its health endpoint.
    command: "curl -fsS -o /dev/null https://localhost:8443/health"
    timeout_seconds: 15
  dev-cert:
    description: The local HTTPS development certificate is valid for another day.
    command: "openssl x509 -checkend 86400 -noout -in certs/dev.pem"
  test-users:
    description: The standing test users can obtain a token.
    command: "scripts/check-test-users.sh"
```

| Key | Meaning |
|---|---|
| `command` | Required. A shell command. |
| `expected_exit` | Optional, default `0`. The exit code that means "passed" (0 to 255). |
| `timeout_seconds` | Optional, default 60, at most 900. Running past it is a failure. |
| `description` | Optional. What the check confirms, one line. |

Names are kebab-case. **Per feature**, a graph entry names the checks it needs:
`preflight: [api-up, test-users]`.

### How a check runs

`sh -c <command>`, **from the orchestration repo's root, with the environment of whoever runs
the driver**, standard input closed. It passes when its exit code equals `expected_exit`. A
check that cannot start, runs past its timeout (it and what it started are stopped), or is
named by a feature and not declared in the file **has failed**. A malformed
`project/preflight.yml` fails every check.

This is deliberately the opposite of a resource's `check` command
([`execution-resources.md`](execution-resources.md)), where a probe that cannot answer warns
and does not block. A resource probe is a courtesy view of sessions the orchestrator cannot
see; a preflight check exists to keep a session from starting against an environment nobody
confirmed, so no answer is a "no".

Keep checks fast and free of side effects: they run before every dispatch that names them.

### Remedies

A check may name one command that fixes what it finds (#253): applying pending database
migrations, starting a container, refreshing a test token.

```yaml
checks:
  db-migrated:
    description: Every functional database is at the latest migration.
    command: "scripts/db-at-latest-migration.sh"
    remedy: "scripts/db-migrate-all.sh"
    remedy_timeout_seconds: 600   # optional, default 300, at most 900
```

When the check fails, the remedy runs once, the same way a check does (`sh -c`, from the
orchestration repo's root, your environment), and then **the check runs again. Only the
re-check decides**: a remedy that exits 0 but leaves the check failing is a failed check. A
remedy that exits non-zero, cannot start or times out is a failed check too, and the check is
not re-run.

The drivers (`specfuse runner`, the QA dispatcher) always apply remedies; `specfuse pm
preflight` applies them only with `--remedy`. A driver prints `[remedied] <feature>: …` for
each check its remedy fixed, and keeps what it applied for the feature's latest dispatch in
`.specfuse-run/remedied/<INIT>-<FNN>.json` (`{feature, ok, remedies: [{check, remedied, ok,
exit_code, seconds, output, output_truncated, error}], at}`, runtime state, never committed;
removed by a dispatch that needed no remedy). A failed check's result carries its `remedy`
too, in the "could not run" record and in `--json`. In a dry run no remedy runs.

A remedy changes the environment, so it is where side effects belong, not in the check. Make
it safe to run when nothing is wrong (idempotent): it runs whenever the check fails, for
whichever feature names the check. The same secrets rule applies to its output.

### Secrets

The orchestrator **never prints environment values**. It does print a failed check's output
(standard output and error together, the last 4,000 characters) and keeps it in the "could
not run" record. **A check must not echo a secret**: no `set -x`, no `curl -v` with an
authorization header, no printing of a token or password it read or fetched. Read credentials
from the environment or a credential store, test them, and print only the verdict.

### Where the checks run, and what a failure is

| Driver | When | On a failed check |
|---|---|---|
| `specfuse runner` | Before it runs an implementation feature's loop, after its resources are claimed. | The loop is not started. The feature's pass status is `could_not_run`; its resources are released; the runner goes on to the next feature and exits `3` (missing prerequisite) at the end of the pass. The summary recommends `FIX ENVIRONMENT FNN: …`. |
| QA dispatcher (`python3 -m specfuse.orchestrator.qa_dispatcher`) | Before it claims a ready QA issue, after its resources are claimed. | No QA session is started. The issue keeps `state:ready`; its resources are released; a one-pass run exits `1`, and with `--interval` the next pass retries. |

Every check a feature declares runs even after one fails, so one pass names everything that
is wrong. Both drivers print each failed check's name, why it failed (`exited 1, expected 0`,
`timed out after 15s`, `not declared in project/preflight.yml`) and its output.

**A failed check is recorded as "could not run", not as a failed run.** Nothing was tested,
so nothing failed:

- no loop attempt is made and no work unit is blocked: the feature is `could_not_run` for
  the pass, not `blocked`;
- no `qa_execution_failed` is emitted, and nothing is written to the event log: the QA issue
  is exactly as it was, ready for the next pass;
- the stop is kept in `.specfuse-run/could-not-run/<INIT>-<FNN>.json` in the orchestration
  repo (`{feature, outcome: could_not_run, failed, results, at}`), runtime state that is never
  committed, like the resource claims beside it. The file holds the latest stop for the
  feature and is removed when its checks next pass.

`could_not_run` shows the initiative as `blocked` in Herdr: a person has to fix the
environment. In a dry run (`--dry-run`) no check command is run; the driver prints which
checks it would run.

### Running them yourself: `specfuse pm preflight`

```sh
specfuse pm preflight [--initiative ID [--feature FNN] | --check NAME ...] [--remedy] [--list] [--json] [--state-root PATH]
```

- `--initiative ID --feature FNN`: the checks that feature declares. Without `--feature`:
  those of every feature of the initiative.
- `--check NAME` (repeatable): the named checks.
- Neither: every declared check.
- `--remedy`: run a failing check's `remedy` once, then the check again.
- `--list`: print the declared checks and run nothing.
- `--json`: `{feature, ok, failed, results[], problems[]}`; each result is
  `{name, description, ok, exit_code, expected_exit, seconds, output, output_truncated, error}`,
  plus `remedy` (`{ok, exit_code, seconds, output, output_truncated, error}`) and `remedied`
  when a remedy ran.

Exit `0` when every check passed (or there was none to run), `1` when one failed, with
`error: <feature> could not run:` and each failed check's name and output on stderr, `2` on a
usage error, an unknown initiative or feature, or a malformed `project/preflight.yml`. It
writes no record: only the drivers record a dispatch that could not run.

## Features that share standing users

Two features that sign in as the same standing test users, or use the same tenant or seeded
records, break each other when they run at the same time. There is no new mechanism for
this: they get **the same `resources` entry, `exclusive`** (for example
`{name: e2e-users, mode: exclusive}`, a name `project/resources.yml` declares), and the
runner and the QA dispatcher serialize them, across initiatives too
([`execution-resources.md`](execution-resources.md), #209). `task-decomposition` adds it when
two entries' `environment.auth` names the same users; the human corrects it during plan
review.

Code: `specfuse/orchestrator/environment.py` (the check and the plan section, called by
`evidence.py`), `specfuse/orchestrator/preflight.py` (the checks, the record and the
command), `runner.py` and `qa_dispatcher.py` (the two dispatch points). Skills:
`agents/pm/skills/task-decomposition` (Step 4a) and `agents/pm/skills/plan-review`
(§"Environment").
