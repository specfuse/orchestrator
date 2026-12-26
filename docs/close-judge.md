# The terminal judge mode, settled at plan review

When a feature closes in the loop, a terminal judge re-runs the feature's oracle from its own
sandbox and writes the verdict. Two kinds of oracle defeat it: one that drives a **live local
host**, which the judge's sandbox cannot reach, and a **suite longer than the judge's
timeout**, such as an hour-long full run. The human then turns the judge off for that
feature, in their own words.

Nothing in planning asked that question, so it was settled at close time, after failed
closes. In one project it came up in four consecutive initiatives: one feature needed two
extra closes before the judge was disabled, and another close took four attempts over 8.5
hours and three human re-arms. The lesson was written down after the first occurrence and
still recurred.

The answer (#225): the mode is **proposed at decomposition**, on the graph entry;
**confirmed by the human at plan review**, through a `needs_human` item whose recorded answer
the entry cites; and **carried into the feature's brief**, so the loop feature is armed with
it from the start.

## The mode, on the graph entry

On an entry of `feature_graph` (or `task_graph`), in the registry and in the plan file's YAML
block:

```yaml
feature_graph:
  - id: F05
    type: qa_execution
    depends_on: [F02, F03]
    assigned_repo: acme/api
    preflight: [api-up]
    environment:
      host: {needs: "the API and the web app on the local HTTPS host", exists: true}
      auth: {needs: none}
      data: {needs: none}
    close_judge:
      mode: disabled
      reason: "the oracle drives the local HTTPS host, which the judge's sandbox cannot reach"
      answer_ref: "INIT-2026-0035#needs_human/close-judge-f05"
```

| Field | Meaning |
|---|---|
| `mode` | `default`: the judge runs as usual. `human-proof`: the judge runs, and the live proof moves to a human step. `disabled`: the loop's terminal judge is off for the feature. |
| `reason` | Why the judge cannot judge this close as usual. Required for a mode other than `default`. |
| `answer_ref` | The human's recorded answer confirming the mode, `<INIT>#needs_human/<id>`. Written at plan review, after `specfuse pm answer`; required for a mode other than `default` by the time the plan is approved. |

The field is optional and additive: an entry without it means `default`, and registries
without it validate as before. Two kinds of entry carry it:

- an entry whose `environment.host` is **needed** (anything but `needs: none`, see
  [`environment-and-preflight.md`](environment-and-preflight.md)) **must** carry it, even
  when the mode is `default`: a live-host feature always says how its close is judged;
- any other entry **may** carry it, for a suite longer than the judge's timeout. Nothing on
  the entry records a suite's duration, so no check can require the field there:
  `task-decomposition` Step 4b is where the question is asked.

Prefer `human-proof` to `disabled` when only part of the acceptance needs the host: the judge
still judges the rest.

## The human confirms it

A mode other than `default` is the human's decision. `task-decomposition` only proposes it.
At plan review:

1. **Phase A raises one `needs_human` item per entry** whose proposed mode is `human-proof`
   or `disabled`, with a stable id (`close-judge-f05`), `level: stops`, and the mode and
   reason in `what`.
2. **The human answers**, in chat, on an issue or in a review.
3. **The PM records the reply verbatim**:
   `specfuse pm answer --initiative <INIT> --id close-judge-f05 --via chat --text-file <file>`.
   The item moves to the registry's root `history.needs_human_answered`, and the command
   prints its reference ([`decision-log.md`](decision-log.md), [`pm-update.md`](pm-update.md)).
4. **The entry cites it**: the PM sets `close_judge.answer_ref` to
   `<INIT>#needs_human/close-judge-f05` in the plan's YAML block (and the mode and reason the
   human chose, when they differ from the proposal). Phase B re-ingests the edit.

**A standing authorization does not count.** Its one scope is re-arming a work unit after a
failure that is not the code's fault; waivers, disabling the judge and the evidence of a
human step always need the human's answer for that case. An `answer_ref` of the form
`<INIT>#standing/<id>` is refused, and the message says why.

## The check

It is part of `specfuse pm evidence` ([`default-branch-evidence.md`](default-branch-evidence.md)),
which plan-review already runs at each of its points:

- `--check` exits `1`, while the plan is not approved (registry state `planning` or
  `plan_review`), naming the feature and its repo, on:
  - an entry whose `environment.host` is needed and that has no `close_judge`;
  - a `close_judge` that is not a mapping, or whose `mode` is not one of the three;
  - a mode other than `default` without a `reason`;
  - an `answer_ref` that is not a reference, is a standing authorization, names another
    initiative, or does not resolve to an **answered** `needs_human` item of this
    initiative's registry.
- A mode other than `default` with no `answer_ref` is a **warning**: the human has been
  asked and has not answered yet.
- `--approval` (with `--check`) turns that warning into a refusal. The PM runs
  `specfuse pm evidence --initiative <INIT> --check --from-plan --approval` just before the
  human approves the plan, with the readiness check.
- `--from-plan` reads the graph from the plan file and requires the plan's "Close judge"
  section to exist and to name each such feature (only when the graph has one). The
  `answer_ref` is still resolved in the registry, where the answers are kept.
- `--markdown` prints the plan's generated sections: "How the graph was derived",
  "Environment", "Close judge", then "Feature size" ([`feature-size.md`](feature-size.md)).
  `--approval` also refuses an implementation feature above the project's size bound that
  the human has not accepted (#226).
- `--json` adds `approval` and `close_judge`: one row per entry that needs a live host or
  names a mode, `{id, type, assigned_repo, host_needed, recorded, mode, reason, answer_ref,
  confirmed}`; `confirmed` is true when the `answer_ref` resolves.

As for the other two checks, a plan approved earlier is reported and exits `0`, unless
`--strict`.

| Where | On a finding |
|---|---|
| `task-decomposition` Step 4b records the proposal, Step 7 checks it | The graph is not written. |
| `plan-review` Phase A, before emission | No plan file, no state flip, no `plan_ready`. |
| `plan-review` Phase B, re-ingest (`--from-plan`) | No write to the registry; `spec_level_blocker`. |
| `plan-review`, before approval (`--from-plan --approval`) | The plan is not put forward for approval. |

## The plan's "Close judge"

The plan file shows the mode per feature after "Environment" and before its graph block:

```markdown
## Close judge

How the close of each feature that needs a live host, or whose suite outlasts the judge's
timeout, is judged (#225). A mode other than default is the human's decision: it is proposed
here and cites the recorded answer once given.

- **F05** (`acme/api`, qa_execution): disabled: the terminal judge is off for this feature — the oracle drives the local HTTPS host, which the judge's sandbox cannot reach. The human's answer: `INIT-2026-0035#needs_human/close-judge-f05`.
- **F06** (`acme/web`, implementation): human-proof: the terminal judge runs and the live proof is a human step — the sign-in journey needs the consent screen. Proposed; the human's confirmation is owed.
```

The fields are canonical; the section is their rendering.

## The feature brief

`issue-drafting` copies the mode into the feature's issue body, in `## Verification`: the
mode, the reason, the `answer_ref` and the human's answer exactly as
`specfuse pm answer show --ref <answer_ref> --text-only` prints it. For `disabled` the brief
names the loop fields to arm the feature with, `judge_disabled` and `judge_disabled_reason`,
the second in the human's own words with the reference (the loop-side lint for it is
specfuse/loop#3869). For `human-proof` it names the acceptance criteria that are the human
step. It drafts no body for a changed mode that has no resolving `answer_ref`.

The orchestrator writes nothing into the component repo's loop feature: the brief is what
the feature is adopted from.

Code: `specfuse/orchestrator/close_judge.py` (the check and the plan section, called by
`evidence.py`). Skills: `agents/pm/skills/task-decomposition` (Step 4b),
`agents/pm/skills/plan-review` (§"Close judge") and `agents/pm/skills/issue-drafting`
(Step 3).
