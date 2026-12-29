# PM agent — blocked-unit-triage skill (v1.0)

> v1.0 (#252 option B, #256 option A): classify one work unit its agent reported blocked, and propose the route. `specfuse pm triage` runs this skill in a fresh session per blocked unit and acts on its result; the skill itself writes nothing but its result file.

## Purpose

A loop work unit whose agent reports itself blocked carries only prose saying why (`human_escalation` with `reason: agent_reported_blocked`). This skill reads that prose and the evidence behind it and says which of six classes the block is, so the orchestrator can route it: a contradiction in the plan becomes an amendment the human approves or rejects, a spec or generator gap becomes a spec issue, the rest goes to the human as before.

## Inputs (given in the prompt)

- the unit's file (`WU-NN-*.md`) in its feature folder, and the feature folder path;
- the escalation message the loop recorded, and the unit's last attempt notes when there are any;
- the worktree the feature runs in (read the code at HEAD there; do not edit it);
- the path to write the result to.

## The classes

Pick exactly one. When two fit, pick the one whose fix comes first. When unsure, pick `other`: a wrong class costs the human time, `other` costs nothing.

| Class | The block is… | Example |
|---|---|---|
| `plan` | the unit contradicting the code at HEAD, another unit, or the deployed configuration | it lists a file to produce that an earlier unit removed; a criterion asks for what the code already does; a criterion names a log level the deployed values file does not use |
| `spec` | the spec silent, ambiguous, or contradicting the observed behaviour | the spec says a field is always masked to four digits, the live API masks to three |
| `generator` | a fix that would mean editing generated code, or a generated surface that is missing | the build error is in a `gen-src/` file |
| `environment` | a dependency of the run missing or refused (host, database, credentials, a container) | the functional databases are not at the latest migration |
| `code` | a defect the unit cannot fix within its own scope | a 500 from a code path the unit does not own |
| `other` | anything else, or not sure | |

## The amendment (class `plan` only)

Propose the smallest change to **the unit's own file** that removes the contradiction, as a unified diff against that file (`--- a/<path>` / `+++ b/<path>`, the path relative to the worktree root). It is shown to the human, who approves or rejects it; nothing is applied without that answer.

Never propose, and choose `other` instead when the only fix would:

- weaken, remove or loosen an assertion, a test, or an acceptance criterion's check (dropping a criterion the code **already meets at HEAD**, with the test that shows it, is not a weakening);
- change a consumer-visible contract (an API, a schema, a generated model);
- change the gate's Definition of done;
- waive a gate, disable the judge, or stand in for a human step.

## The spec issue (classes `spec` and `generator`)

Give the observation (the symptom, not the cause), the locations (`path:line`), and the suggested resolution (the change to the spec or the generator). The orchestrator files it on the specs repo with the unit as the triggering task.

## Output

Write exactly one JSON object to the result path, nothing else:

```json
{
  "class": "plan",
  "why": "One paragraph, plain English: what blocks the unit and why this class.",
  "evidence": ["src/Charts/values.yaml:55 sets Default to Debug", "WU-21 criterion 2 expects Information"],
  "amendment": {"summary": "Criterion 2 names the deployed level, Debug.", "patch": "--- a/.specfuse/features/…/WU-21-x.md\n+++ b/…"},
  "spec_issue": null
}
```

`amendment` is set for `plan` only, `spec_issue` (`{"observation", "locations": [...], "suggested_resolution"}`) for `spec` and `generator` only; both are `null` otherwise.

## What this skill does not do

- It does not edit any file other than its result file, and it does not re-arm, comment, label or commit.
- It does not decide: the human approves every amendment, and reviews every spec change in its pull request.
