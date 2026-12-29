# Initiative decision log

Once agents decide on their own (the human's standing instruction "accept your
recommendations", gate reviews answered on the recommended option), most decisions are taken
with no human in the loop. The decision log records each one with its question, every option
that was open, the one recommended and the one chosen, who chose it and on what basis, why, and
how reversible it is, so the human can review them afterwards and change course.

The format comes from a pilot on one initiative (108 decisions); its findings are on #164.

## Files

One JSON file per decision, in the orchestration repo next to the initiative's registry:

```
features/
  INIT-2026-0040.md                 the registry
  INIT-2026-0040-decisions/
    D-001.json
    D-002.json
  INIT-2026-0040-decisions.html     the rendered page, committed with the log
```

Each file is one decision, validated by
[`shared/schemas/decision.schema.json`](../shared/schemas/decision.schema.json). One file per
decision rather than one per initiative because several agents record decisions in the same
hour: two writers adding different decisions never touch the same file, and two writers picking
the same id get an add/add conflict from git instead of a silently merged file.

```
specfuse pm decisions next-id --initiative INIT-2026-0040   # prints D-003
specfuse pm decisions check                                  # every log; exit 1 on a finding
specfuse pm decisions check --initiative INIT-2026-0040 --json
```

`check` validates every file against the schema, then the rules one file cannot express: the
id matches the file name, option keys are unique and `recommended` and `chosen` each name one,
`supersedes` and `superseded_by` point at each other, every feature in `amends` is in the
registry's `feature_graph` (skipped when the registry has none or cannot be read), and a
decision is `under-review` exactly when one of its reviews is `open`. It also reports a log
whose registry is missing and any file in the folder that is not `D-NNN.json`, and checks each
`answer_ref` (see "The human's words behind a decision" below). It writes nothing.

**Findings and warnings.** A finding fails the check (exit 1); a warning does not (exit 0 when
there are only warnings). The text output prints each warning as `warning: <file>: <message>`
after the findings, and the verdict line counts them (`3 decision(s) checked: OK, 1
warning(s)`). `--json` prints `{"decisions": N, "findings": [...], "warnings": [...]}`: each
warning has the same `{file, message}` shape as a finding, and `warnings` is a new key, so a
consumer that reads only `decisions` and `findings` sees what it saw before (a warning was
never a finding). `specfuse pm update` and `specfuse pm validate-changes` print the warnings
and do not fail on them.

## The human's words behind a decision

A decision whose `basis` is `human-answer` or `standing-authorization` rests on something the
human said. `answer_ref` points at that text, recorded verbatim in the initiative's registry
(`specfuse pm answer`, [`operator-pipeline-reference.md`](operator-pipeline-reference.md)):

| `basis` | `answer_ref` | What it points at |
|---|---|---|
| `human-answer` | `<INIT>#needs_human/<id>` | The human's recorded answer to the `needs_human` item that asked the question. |
| `standing-authorization` | `<INIT>#standing/<id>` | The human's standing instruction, recorded with `specfuse pm answer standing`. |
| `agent-own-call` | none | No human saw it. |

`specfuse pm answer show --ref <answer_ref>` prints the text. `check` reports, as findings:

- an `answer_ref` that does not resolve in the registry (skipped when the registry cannot be
  read, which is already a finding of its own);
- a `human-answer` decision that cites a standing authorization, or a
  `standing-authorization` decision that cites a needs_human answer;
- an `answer_ref` that names another initiative;
- a standing authorization given after the decision's `date`, or revoked on or before it
  (the date parts are compared: a revocation the same day counts).

A `human-answer` or `standing-authorization` decision with no `answer_ref` is a **warning**
only, so logs written before the field existed keep passing. Set it on every new one.

A standing authorization has one scope, `re-arm-non-code-failure`: re-arming a work unit after
a failure that is not the code's fault. Waivers, disabling the AI judge and the evidence of a
human step are not covered by any standing instruction; a decision on one of those is a
`human-answer` decision citing the recorded answer for that case.

`specfuse runner` takes one such re-arm itself (#252): a unit the loop gave back as
`could_not_run` with `failure_class: environment`, when the initiative has an active standing
authorization for `re-arm-non-code-failure` and the feature's preflight checks pass again
(remedies applied). It writes the `/unblock-wu` re-arm with `answer_ref` and
`failure_evidence` (the refused command and output), at most twice per unit. A `sandbox`
refusal is never re-armed this way: getting past it means running outside the sandbox, which a
person decides. See `specfuse/orchestrator/rearm.py`.

The log is the single place decisions are written. The registry, the goal file and a feature's
PLAN.md link to a decision by id (`D-014`) instead of restating it; restated copies drifted in
the pilot.

## Reading it

```
specfuse pm decisions render --initiative INIT-2026-0040            # writes features/INIT-2026-0040-decisions.html
specfuse pm decisions render --initiative INIT-2026-0040 --check    # exit 1 when that page is stale or missing
specfuse pm decisions render --initiative INIT-2026-0040 --out -    # the page on stdout
specfuse pm decisions render --initiative INIT-2026-0040 --out PATH # the page somewhere else
```

`render` writes one self-contained HTML page (the data is embedded, it opens offline) next to
the log, `features/<INIT>-decisions.html`, and prints its path. The page is **committed with
the log**, in the same change as the decisions it shows, so it can be opened from the
repository without running anything. The render is deterministic (no clock, no machine path:
the same files give the same bytes), so `--check` compares the committed page with a fresh
render and exits 1, naming the file, when they differ, or when the page is missing while the
log holds a decision. It writes nothing. A log with no decision yet needs no page.

The page lists the decisions no human saw first, least confident first, because those are
the ones worth a look; it filters by confidence, by who decided, by feature (a decision that
amends a feature's brief is listed under that feature too) and by status, and searches.
Decisions that fail `check` are left out and counted in a banner.

**In CI.** `specfuse pm validate-changes`, which the orchestration repo's managed
`specfuse-validate` workflow runs on every pull request, checks each decision log the pull
request touches (a file under `features/<INIT>-decisions/`, or the page): `check` on the
whole log, then `render --check`. An invalid decision (a `decided_by` outside the enum, a
broken supersede link, an unknown feature in `amends`) or a page not re-rendered fails the
pull request. Logs the pull request does not touch are not read. The review repo the page
embeds comes from the `origin` remote, which is the same GitHub repository locally and in
CI; pass the same `--review-repo` to both when it is not.

**Ask about this** on a decision drafts a clarify or change request. **Copy for the PM
session** puts it on the clipboard to paste into the PM session, which is where questions
usually arrive. **File a decision-review issue** opens a prefilled GitHub issue labelled
`decision-review` in the orchestration repo (its slug comes from the `origin` remote, or
`--review-repo`), the path for when no session is running.

`specfuse pm status --json` carries each initiative's counts (`decisions`: current, taken by
agents, low confidence, under review, failing the check) and, on each feature, the decisions
that amend its brief (`amended_by`); see [`status-json.md`](status-json.md).

## Decisions that amend a feature's brief

A feature's brief in the initiative plan (`features/<INIT>-plan.md`) is written at
decomposition. A later decision can change its premise (what the feature regenerates, which
contract it consumes, its shape), but the brief text stays as written, and an agent that
drafts or runs the feature from the brief gets the old premise. Such a decision lists the
features whose brief it changes in `amends` (`["F03"]`), and the brief is left alone: the
log is the single place the change is written.

```
specfuse pm decisions amending --initiative INIT-2026-0040 --feature F03          # text, for a prompt
specfuse pm decisions amending --initiative INIT-2026-0040 --feature F03 --json
```

`amending` lists the current decisions (valid, not superseded) that amend the feature, oldest
first, each with its question, the option chosen and the rationale. Every prompt that drafts
or dispatches the feature (the PM's decomposition and issue drafting, a feature-loop draft,
a dispatch) includes this output verbatim: where the brief and a decision disagree, the
decision holds. When a decision that amends a brief is superseded, the replacing decision
lists the feature in its own `amends` if it still changes the brief. `specfuse pm status`
marks each such feature "brief amended by D-0NN, ...", and the page shows `amends` on the
decision.

## What counts as a decision

Create an entry when someone chose between at least two options a reasonable team could have
taken differently, and the choice reaches beyond the unit that made it. It does at least one
of these:

- changes what a user sees or can do (wording, visibility, access, data kept or shown);
- sets a contract another feature or component relies on;
- departs from, or fills a gap in, the spec, the brief or the approved plan;
- changes scope, order, dependencies, release or cost, including the shape of a feature's gates;
- leaves something unverified.

Who decided does not matter: a human answer to an internal question does not qualify on its
own, and an agent's call that meets the test does.

Not entries: operational recoveries (a re-run, a flake), acknowledgements of tooling noise
(their reason lives in the unit's frontmatter), and code structure or test mechanics internal
to one unit.

## Who writes it, and when

The PM keeps the log ([`agents/pm/skills/decision-log/SKILL.md`](../agents/pm/skills/decision-log/SKILL.md)):

- **At plan approval** it starts the log with `specfuse pm decisions init --initiative ID`,
  which creates the folder and ensures the `decision-review` label on the orchestration repo,
  and records the decisions the planning settled.
- **When a decision is taken**, in the same change that records it anywhere else, never
  afterwards; the page is re-rendered in that change. A status change that also records
  decisions goes through `specfuse pm update --decision PATH` ([`pm-update.md`](pm-update.md)),
  which adds them, checks the log, renders the page and commits it all once. A component agent's calls live in its PLAN.md; the PM carries the qualifying
  ones over when it reviews or arms the gate.
- **When the human questions a decision**, however the question arrives (in the PM session,
  which is the usual way, or as a `decision-review` issue), the PM records a review, sets the
  decision `under-review`, answers with what each alternative would cost now and, for a
  change, acts only once the human confirms. A change supersedes the decision; nothing is
  edited in place.
- **Before the initiative closes**, every review is answered: the poller holds
  `in_progress → done` while a decision is `under-review`.

## Fields

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | `D-NNN`, the file name. Never reused, never renumbered. |
| `date` | yes | The day it was decided. |
| `scope` | yes | `initiative`, a feature (`F01`), a feature's gate (`F01/gate-2`) or a unit (`F01/T06`). |
| `topic` | yes | Short title, up to 120 characters. |
| `question` | yes | What had to be decided and why it mattered, in plain English. |
| `options[]` | yes, 2 or more | Every viable alternative that was open, each `{key, summary, pros, cons}`. Not a fixed number. |
| `recommended` | yes | Key of the option the agent recommended, or would have when asked. Gate-review files always carry a recommendation, so the log shows agreement versus override. |
| `chosen` | yes | Key of the option taken. |
| `decided_by` | yes | `human`, `pm`, `component-agent`, `qa-agent` or `specs-agent`. |
| `phase` | no | `planning` (before plan approval) or `delivery` (after). |
| `basis` | yes | `human-answer` (the human picked), `standing-authorization` (an agent took its own recommendation under the human's standing instruction), `agent-own-call` (an agent decided within its role without asking). The last two are the decisions no human saw. |
| `answer_ref` | no (a warning when missing on `human-answer` or `standing-authorization`) | The human's words the decision rests on: `<INIT>#needs_human/<id>` for `human-answer`, `<INIT>#standing/<id>` for `standing-authorization`. See "The human's words behind a decision". |
| `rationale` | yes | Why the pick beat each alternative. |
| `confidence`, `confidence_why` | when no human saw it | Required unless `basis` is `human-answer`; see below. |
| `reversible` | yes | `easy`, `costly` or `one-way`; see below. |
| `refs[]` | no | Issues, PRs, files: `owner/repo#N`, a URL or a path. |
| `status` | yes | `active`, `under-review` or `superseded`. |
| `supersedes`, `superseded_by` | with a change | A changed decision is never edited in place: it becomes `superseded` with `superseded_by`, and the new one `supersedes` it. Set both whenever a decision replaces another, whether the human asked for the change or a later finding forced it; `status: superseded` alone does not say what replaced it. |
| `amends` | no | Features of this initiative (`F03`) whose brief in the plan this decision changes. See "Decisions that amend a feature's brief". |
| `reviews[]` | no | Each time the human questions the decision; see below. |
| `options[].reconstructed`, `rationale_reconstructed` | no | `true` when the option or the reason was not recorded at the time and was rebuilt afterwards. Shown as such. |

**Options.** List every alternative that was really open; never invent one no source shows was
available. "Wait" or "keep things as they are" counts when it was one.

**Confidence** is how sure we are the chosen option is right. It is required only for decisions
no human saw, because a human answer is marked "you decided" instead (in the pilot nearly every
human answer was marked high, which said nothing):

- `high`: verified against the code or the spec, or cheap to reverse.
- `medium`: a judgment call between reasonable options.
- `low`: rests on missing information, a guess or an interpretation, or is costly to reverse.
  These are the first the human should look at.

**Reversible** is how hard it is to change course later:

- `easy`: a normal follow-up change undoes it, and nothing merged or released depends on it.
  Example: the wording of an internal log message; the order of two unstarted features.
- `costly`: undoing it means reworking merged work, a data migration, changing a contract
  another feature or component relies on, or changing what users already see. Examples: an API
  that now returns a field clients read; a release order with a temporary dual write path.
- `one-way`: it cannot be undone. Examples: data deleted or sent to a third party; a store
  release users already run; a message already delivered to users.

**Reviews.** When the human questions a logged decision, however the question arrives, the PM
adds a review: `opened`, `kind` (`clarify` or `change`), `channel` (`session` when asked in the
PM session, `issue` for a `decision-review` issue, which then names `issue`), `ask` (verbatim),
and `outcome`. While the outcome is `open` the decision is `under-review`. A closed review has
an `answer`, a `closed` date and an outcome: `explained` (a clarification), `kept` (the human,
having seen the cost of a change, keeps the decision) or `changed` (the decision is superseded
by a new one with `basis: human-answer`).

## Example

```json
{
  "id": "D-012",
  "date": "2026-12-18",
  "scope": "F02/gate-2",
  "topic": "Who can approve a banking change",
  "question": "A manager can request a change to an employee's banking details. Should the same manager be able to approve it?",
  "options": [
    {"key": "no-self", "summary": "Another manager or the owner approves", "pros": ["Two people see every change"], "cons": ["A one-manager restaurant needs the owner"]},
    {"key": "self", "summary": "The requester may approve", "pros": ["No waiting"], "cons": ["One person can redirect pay"]}
  ],
  "recommended": "no-self",
  "chosen": "no-self",
  "decided_by": "pm",
  "phase": "delivery",
  "basis": "standing-authorization",
  "rationale": "Redirecting pay is the fraud this feature exists to prevent; the wait only hits restaurants with one manager, and the owner can approve there.",
  "confidence": "high",
  "confidence_why": "The spec's threat model names this exact case.",
  "reversible": "costly",
  "refs": ["example-org/backend#42"],
  "status": "active"
}
```
