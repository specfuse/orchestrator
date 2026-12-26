# PM agent — readiness-check skill (v1.1)

## Purpose

Tell the human, before they commit to an initiative, what it will wait on. Run `specfuse pm readiness`, present its report, and record the human's call.

Idea readiness (the dossier), template coverage and the drift check each answer a narrower question. None of them says that the generator has announced a breaking change in the area the initiative needs, that the generator has open bugs there, that another feature is rewriting the same repo, that issues are already marked as blocking, or that the plan's human-only steps pile up at the end. Most of that is knowable before work starts, and an initiative picked without it can stall for weeks on things nobody looked at (#213).

## When it runs

- **At intake**, in [`../receive-handoff/SKILL.md`](../receive-handoff/SKILL.md), once the registry entry exists (Step 7).
- **At plan approval**, in [`../plan-review/SKILL.md`](../plan-review/SKILL.md), before the human signals `plan_review → generating`.

Both runs use `--stage plan`.

**Pick time happens on the specs side.** The human picks the next initiative from the specs repo's backlog, before any `INIT-` registry exists here. The backlog surfaces (`groom-backlog`, the initiative backlog) call `specfuse pm readiness --stage pick` themselves, against this repo with `--state-root`, and show the rating next to each candidate. This skill does not run at pick time.

## Scope

In scope: running the command, presenting the report, and recording the human's choice when they go ahead with risks.

Out of scope:

- **Fixing what the report finds.** A red toolchain is the generator's to fix; a blocking issue is its owner's. The skill reports and records; it does not act on the findings.
- **Deciding for the human.** `go-with-risks` and `wait` are recommendations. Whether to go ahead is the human's call.
- **Holding a transition.** The report does not gate `planning → plan_review` or `plan_review → generating` by itself. The human's choice does.

## Inputs

- `project/readiness.yml`: the generator repo and changelog, the repo its releases are published to when that is another one (`generator.releases_repo`), the labels that mark a generator issue as a bug, the areas, the component repos, the dormancy threshold for other initiatives and the blocking label ([`docs/readiness.md`](../../../../docs/readiness.md) §"Configuration"). Seeded by `specfuse pm init` / `upgrade`; a value still marked `TODO(project)` is unset, and what it gates is reported as not assessed.
- The registry `features/<INIT>.md` and, at plan approval, the plan file `features/<INIT>-plan.md`.
- The areas the initiative needs: from the manifest's operations, async surface and §9 groups (an MCP tool host, AsyncAPI workers, a Flutter client), named as `project/readiness.yml` names them. Propose them; the human confirms.

## Procedure

### Step 1 — Run the check

Fetch the component repos, the specs repo and the generator clone (`generator.path`) first: the command reads local clones at their origin default branch, whatever is checked out, and never fetches. Then:

```sh
specfuse pm readiness --stage plan --initiative <INIT> --area <area> [--area ...] --github --json
```

Pass `--repo PATH` for a clone that `project/readiness.yml` does not list, and `--specs-repo PATH` when the specs clone is not `specs.path`. Run it with `--github`: without it every GitHub-backed check is not assessed, and the recommendation can never be `go`.

### Step 2 — Present the report

Give the human, in plain English:

1. The recommendation first: `go`, `go-with-risks` or `wait`.
2. One line per dimension with its rating: toolchain, concurrent work, upstream blockers, resources, human load, spec readiness.
3. For every amber or red dimension, its evidence lines with their links (generator issues, changelog entries, active roadmap features, regeneration PRs, other initiatives, blocking issues, spec issues).
4. What was **not assessed** and why (a `TODO(project)` value, a missing clone, a `gh` failure, a generator clone behind its remote). Not assessed is not the same as fine: say so. When the gap says the generator clone is behind, fetch it and run the command again before presenting.
5. For `wait`, what to wait for (`recommendation.wait_for`), in the order given: the generator bugs that name one of the initiative's `required_templates` come first. For `go-with-risks`, the risks to accept (`recommendation.risks`).
6. The **context** of each dimension (`dimensions[].context`), as context: high-severity generator issues that are not bugs, the pin of a repo no feature targets, dormant initiatives on the same repos. They did not move a rating; do not present them as risks or blockers, and do not leave them out. If the human says one of them does block (a feature request the initiative needs), that is their call: treat it as a blocker and record it in Step 3.
7. The generator pin per repo, and which repos the features target (`repos[].generator_versions`, `repos[].targeted_by`).

An open regeneration PR in the concurrent work dimension is also input for the codegen step: [`../task-decomposition/SKILL.md`](../task-decomposition/SKILL.md) Step 6b decides whether the plan consumes it.

### Step 3 — Record the human's call

- **`go`**: nothing to record. Carry on.
- **`go-with-risks`, and the human goes ahead**: record the decision per [`../decision-log/SKILL.md`](../decision-log/SKILL.md), in the same change as the registry or plan change that follows. At intake, before the log exists, run `specfuse pm decisions init --initiative <INIT>` first. The decision:
  - `topic`: "Go ahead despite readiness risks (<stage point: intake | plan approval>)";
  - `question`: what the report found, in a sentence;
  - `options`: at least `go` (accept the risks) and `wait` (for the named items), each with pros and cons drawn from the report; add a reshaping option (drop or defer the risky feature) only when one was really open;
  - `recommended`: the report's recommendation translated (`go-with-risks` → `go`); `chosen`: the human's pick; `decided_by: human`, `basis: human-answer`; `phase: planning`;
  - `rationale`: the human's reason, and each accepted risk named one by one;
  - `refs`: the evidence links (issues, PRs, releases).
  Then `specfuse pm decisions check --initiative <INIT>` must exit `0`.
- **`wait`, or the human chooses to wait**: record it the same way (the human chose between going and waiting), and set the registry's `next_step` to what is being waited for: `owner: human` when the human watches for it, `blocking_on` naming it. Do not plan or advance the initiative until the human says go.
- **The human goes ahead on a `wait`**: record it as above, with every `wait_for` item listed as an accepted risk.

## Verification

- The report shown to the human is the command's output from this run, not an earlier one or a summary from memory. Re-run it when the human asks again later.
- Every not-assessed dimension in the report is named to the human as not assessed.
- A `go-with-risks` or overridden `wait` that the human accepted is in the decision log: re-read `features/<INIT>-decisions/` and confirm the file is there; `specfuse pm decisions check --initiative <INIT>` exits `0`.
- No file outside this repo was written; the command itself writes nothing.

## Anti-patterns

- **Reporting a not-assessed dimension as fine.** It is a risk the human accepts knowingly or not at all.
- **Promoting a context line to a blocker, or dropping it.** A high-severity feature request, an untargeted repo's old pin and a dormant initiative are shown as context; only the human makes one of them a reason to wait.
- **Running it without `--github` and calling the result final.** The GitHub checks are most of the toolchain and blocker signal.
- **Recording the decision afterwards.** It goes in the same change as the step that follows the human's go.
- **Acting on a finding.** Commenting on a generator issue, pinging a blocking issue's owner or moving a roadmap row belongs to someone else.
