# `specfuse pm qa plan check`

Whether a QA test plan can run against the spec it was written from (#227). `qa-authoring`
checks that a plan validates against its schema and covers every acceptance criterion; neither
says the plan is runnable. A response envelope the schema does not have (`#/items` where it says
`#/data`), a status the operation never returns, a route that does not exist, a precondition
nothing provides: each passes authoring and fails at the first execution run, as a plan defect
that looks like a product defect. All four are decidable from the plan and the spec alone, so
this command decides them.

`qa-authoring` runs it on the written plan before `test_plan_authored` and does not emit the
event while it reports a finding. `plan-review` and CI can run the same command.

The command is **read only**: it reads the plan and the spec, calls no API, and writes nothing.

```
specfuse pm qa plan check PLAN --spec PATH [--spec PATH ...] [--json]
```

| Argument | Effect |
|---|---|
| `PLAN` | The plan: a `.md` file whose YAML frontmatter is the plan (`/product/test-plans/<plan-file>.md`), or a YAML or JSON file holding the plan object. |
| `--spec PATH` | An OpenAPI file, or a directory searched for them (every `.yaml`, `.yml` or `.json` file with an `openapi:` or `swagger:` key and `paths`). Repeat for several. Required. |
| `--json` | Print the contract below instead of the human view. |

Run it in a checkout that has the plan and the spec at the same commit, so the plan is checked
against the spec it will run against.

`specfuse pm qa plan check` works on every install. Where the installed `specfuse` command
dispatches `qa` itself, `specfuse qa plan check ...` is the same command. So is `python3 -m specfuse.orchestrator.qa plan check ...`.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | No findings. There may be warnings: read them. |
| `1` | At least one finding. Do not emit `test_plan_authored`. |
| `2` | The plan or the spec cannot be read: no file, no frontmatter, YAML that does not parse, no `tests` list, no OpenAPI document at `--spec`. Also a usage error. The message is on stderr. |

## What a plan declares

The check reads the optional structured fields of
[`test-plan.schema.json`](../shared/schemas/test-plan.schema.json). `commands` and `expected`
are prose to it and are not read.

```yaml
fixtures:
  - id: seeded-widgets
    description: 60 widgets owned by the seed user
tests:
  - test_id: widgets-list-first-page
    covers: "AC-1: GET /widgets returns the first 50 widgets."
    commands:
      - "curl -sS -o body.json -w '%{http_code}' http://localhost:8080/widgets"
    expected: "HTTP status is 200 and data holds 50 widgets."
    preconditions: [seeded-widgets]
    steps:
      - id: list-first-page
        request: {method: GET, path: /widgets}
        expect:
          status: 200
          body:
            - "$.data[0].id"
            - ".data | length == 50"
            - "$.meta.total == 60"
```

| Field | Meaning |
|---|---|
| `fixtures[].id` | A name for state the tests rely on and no step creates. `description` and `commands` are optional. |
| `tests[].preconditions`, `steps[].preconditions` | Names of what must be in place first: a fixture `id`, or the `id` of a step that runs earlier. |
| `steps[].id` | Optional name of the step, unique among the plan's step and fixture ids. Findings name the step by it, or by its position (`steps[0]`) when it has none. |
| `steps[].request` | `method` and `path`. The path is the route as the spec templates it (`/widgets/{id}`) or with values (`/widgets/42`). A query string, a scheme and host, and the spec's base path (`servers[].url`, OpenAPI 2.0 `basePath`) are ignored when matching. A literal route wins over a templated one. A path item (`paths./x: {$ref: ...}`) or an operation (`get: {$ref: ...}`) written as a `$ref` into another file is followed, relative to the file that holds it, so an unbundled multi-file spec checks the same as its bundle (#243). |
| `steps[].expect.status` | The asserted status code, or a list of them. |
| `steps[].expect.body` | The paths the assertion reads in the response body. |

A step describes the request a command makes; the check cannot tell whether the two still agree.
Keeping them in step is the author's job.

## What is checked

Each finding and warning carries one of these as its `check`.

| `check` | A finding when |
|---|---|
| `route` | No route in the spec matches the step's path, or the route does not declare the method. |
| `status` | The operation declares no response for an asserted status. An exact code (`404`) and a range (`4XX`) both declare it. |
| `path` | An `expect.body` path does not resolve in the response schema of an asserted status, or that response declares no body. The reason says where the path stops and what the schema declares there. |
| `precondition` | A precondition names no fixture and no step in the plan, or names a step that runs later. A test's precondition may name a step of an earlier test; a step's may also name an earlier step of its own test. |
| `plan` | A fixture or step `id` is declared twice, so a precondition naming it is ambiguous. |
| `not-checked` | Never a finding: every warning has this `check`. |

### Paths

A path is JSONPath (`$.data[0].id`, `$['data'][*].id`), jq (`.data[0].id`, `.data[].id`,
`.data | .[0] | .id`) or JSON Pointer (`#/data/0/id`). It may end with a comparison to a literal
(`$.meta.total == 60`); a jq path may end with `| length`, `| type`, `| keys`, `| not`,
`| tostring` or `| tonumber`, with or without a comparison. Only the path is checked, never the
value compared with.

The path is walked through the response schema: `$ref` (in the same file or another one),
`properties`, `patternProperties`, `additionalProperties`, `items` and `prefixItems`. Through
`allOf`, `oneOf` and `anyOf` a path resolves when any branch has it. The response body is the
`application/json` (or any `*json*`) content schema of the response; for OpenAPI 2.0, the
response's `schema`.

An object schema that declares `properties` and does not have the asked one is a failure, even
though JSON Schema would allow an undeclared property: a plan asserts what the spec promises.

## Not checked

What the command cannot interpret is a warning, printed as `warning: ... not checked: ...`. A
warning does not fail the check, and nothing is passed silently. They are:

- a test with no `steps` (a prose-only test, which is every test written before this command);
- a step that is not a mapping, or has no `request` with a `method` and a `path`;
- a step with no usable `expect.status` (the route is still checked), or an `expect.body` that
  is not a list of strings, or a `preconditions` that is not a list of names;
- a status covered only by the operation's `default` response: the spec does not say the
  operation returns it. The body paths are still checked against the `default` schema;
- a path in a syntax the resolver does not read: recursive descent (`$..id`), a filter
  (`[?(...)]`), a function or operator after the path (`.data | map(.id)`: `.data` is checked,
  `map(.id)` is reported), or text that is not a path;
- a place where the schema does not say: `additionalProperties: true`, an empty schema, an array
  with no `items`, a `$ref` that does not resolve, is remote or is circular;
- an operation whose `$ref` does not resolve, is remote or is circular: neither its statuses
  nor its body paths are checked;
- a response whose content is not JSON.

Only OpenAPI is read. A test on an AsyncAPI operation or a UI outcome has no `steps` and is
reported as not checked.

## Output

The human view prints one line per finding and per warning, then a summary:

```
plan: product/test-plans/FEAT-2026-0060.md  (specs: product/api/openapi.yaml)
  finding: widgets-list-first-page / list-first-page: [path] `$.items[0].id` does not resolve in the 200 response of GET /widgets: at `$`, no property `items` (declared: data, meta)
  warning: widgets-export-csv: not checked: the test has no structured `steps`: its `commands` and `expected` are prose
1 finding(s), 1 step(s) checked in 2 test(s), 1 not checked: do not emit test_plan_authored
```

`--json` prints one object. Its fields are a contract: a field is added, never renamed or
removed.

| Field | Meaning |
|---|---|
| `plan` | The plan path, as given. |
| `specs` | The OpenAPI files read, after a directory was searched. |
| `ok` | `true` when there are no findings. |
| `tests` | The number of tests in the plan. |
| `steps` | The number of steps in the plan. |
| `steps_checked` | The steps whose request was looked up in the spec. |
| `findings` | A list of `{test_id, step, check, reason}`. |
| `warnings` | A list of the same shape, each with `check: "not-checked"`. |

In an entry, `test_id` is the test (`null` for a plan-level entry, such as a repeated fixture
id), `step` is the step's `id` or position (`null` when the entry is about the test itself),
`check` is one of the names above, and `reason` is the sentence the human view prints.
