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
`supersedes` and `superseded_by` point at each other, and a decision is `under-review` exactly
when one of its reviews is `open`. It also reports a log whose registry is missing and any file
in the folder that is not `D-NNN.json`. It writes nothing.

The log is the single place decisions are written. The registry, the goal file and a feature's
PLAN.md link to a decision by id (`D-014`) instead of restating it; restated copies drifted in
the pilot.

## Reading it

```
specfuse pm decisions render --initiative INIT-2026-0040            # prints the page's path
specfuse pm decisions render --initiative INIT-2026-0040 --out -    # the page on stdout
```

`render` writes one self-contained HTML page (the data is embedded, it opens offline) to a
file in the temp directory, or to `--out`. It never writes into the orchestration repo: the
page is generated when someone opens it, not committed. By default it lists the decisions no
human saw first, least confident first, because those are the ones worth a look; it filters by
confidence, by who decided, by feature and by status, and searches. Decisions that fail
`check` are left out and counted in a banner.

**Ask about this** on a decision drafts a clarify or change request. **Copy for the PM
session** puts it on the clipboard to paste into the PM session, which is where questions
usually arrive. **File a decision-review issue** opens a prefilled GitHub issue labelled
`decision-review` in the orchestration repo (its slug comes from the `origin` remote, or
`--review-repo`), the path for when no session is running.

`specfuse pm status --json` carries each initiative's counts (`decisions`: current, taken by
agents, low confidence, under review, failing the check); see
[`status-json.md`](status-json.md).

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
  afterwards. A component agent's calls live in its PLAN.md; the PM carries the qualifying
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
| `rationale` | yes | Why the pick beat each alternative. |
| `confidence`, `confidence_why` | when no human saw it | Required unless `basis` is `human-answer`; see below. |
| `reversible` | yes | `easy`, `costly` or `one-way`; see below. |
| `refs[]` | no | Issues, PRs, files: `owner/repo#N`, a URL or a path. |
| `status` | yes | `active`, `under-review` or `superseded`. |
| `supersedes`, `superseded_by` | with a change | A changed decision is never edited in place: it becomes `superseded` with `superseded_by`, and the new one `supersedes` it. |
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
