# `specfuse pm learnings`

Lessons that recur across component repos, and where to promote them (#230). Each component
repo keeps its own loop `.specfuse/LEARNINGS.md`; the orchestration repo keeps a
cross-component `LEARNINGS.md` that the PM maintains by hand. Nothing else reads across the
component logs, so the same lesson gets learned separately in each repo, months apart, and a
failure one repo already wrote a rule about comes back in the next one.

The command reads the logs together and reports three things:

1. **lessons recorded in `--min-repos` or more repos**, with the repos and the dates;
2. **failures that recurred** in one repo after another repo had already recorded the
   matching lesson;
3. **a proposed destination** for each reported lesson. It is a proposal: the PM decides.

It is **read only**: it never writes, never fetches and makes no network call, in any repo.
It calls no model; the same inputs always give the same report.

```
specfuse pm learnings --repo PATH [--repo PATH ...] [--state-root PATH] [--min-repos 2] [--json]
```

| Flag | Effect |
|---|---|
| `--repo PATH` | A local clone of a component repo; repeat for each. It is read at `origin/<default branch>` through git, so the branch checked out does not matter: fetch it first to measure against the remote. |
| `--state-root PATH` | The orchestration repo. A reported lesson its `LEARNINGS.md` already holds is marked, and does not count as left to promote. Default: `$SPECFUSE_ORCH_STATE`, else the nearest ancestor of the working directory holding `project/` and `features/`; if neither resolves, nothing is marked. |
| `--min-repos N` | Report lessons recorded in at least N repos. Default 2. |
| `--json` | Print the contract below instead of the human view. |

Exit `0` when no reported lesson is left to promote and nothing recurred, `1` otherwise, `2`
on a usage error (a `--repo` or `--state-root` that is not a directory, `--min-repos` below 1,
the same repo twice). A repo without `.specfuse/LEARNINGS.md` or feature folder is a
note in the report, not an error.

The PM runs it when an initiative closes, over the initiative's component repos, and uses the
report in the cross-component retro (`agents/pm/CLAUDE.md`).

## What it reads

Each clone is read at `origin/<default branch>` through git: what `origin/HEAD` points at,
else `origin/main`, else `origin/master`. That is committed content, as `pm drift check`
reads its stamps, so a clone left on a feature branch or with uncommitted edits is still
measured at the default branch. When the path is not the root of a clone or has none of those
refs, its working tree is read instead and the report carries a warning. Per component repo:

- **`.specfuse/LEARNINGS.md`**, and `.specfuse/LEARNINGS-archive.md` when the loop's curation
  has retired entries into it (a retired lesson was still recorded). An entry is any of:
  - a `## YYYY-MM-DD — rule` heading with its `Why` / `How to apply` / `Source` blocks;
  - a sub-heading under a dated section heading (`## YYYY-MM-DD — Gate 1 (…)` then
    `### L01 — rule`): it takes the section's date;
  - a tagged bullet, `- [FEAT-YYYY-NNNN/G1] rule…`;
  - any other heading of level 2 or deeper that has prose under it and no sub-heading.

  Fenced code and HTML comments are skipped, so the format example at the top of a log is
  not a lesson. The **rule line** is the heading text without its date and `L01 —` label, or
  the first sentence of a bullet.
- **`.specfuse/features/*/events.jsonl`**: every `attempt_outcome` event whose `outcome` is
  not `passed`. `outcome`, `failure_class` and `failure_signature` are read from `payload`,
  else from the event itself. A line that is not a JSON object, an attempt without an
  `outcome` and an attempt without a timestamp are counted per repo and reported, never
  fatal; an attempt without a timestamp cannot be a recurrence.

**Dates.** An entry with a date in its heading, its section heading or its tag has that date
(`date_source: heading`). Any other entry takes the earlier of the day its first line was
committed (`git-blame`) and the day of the last event of the feature it names, in its tag,
headings or body (`feature-events`). A commit that reformats the log makes the first late; a
lesson added long after its feature closed makes the second early; lessons are written at a
gate's close, so the earlier of the two is the closer. An entry with neither is undated: it
still clusters, but nothing is said to have recurred after it.

## Method

Deterministic token overlap, no model and no dependency:

1. **Tokens.** The rule line is lower-cased and split on everything that is not a letter or a
   digit. Stop words (a fixed English list in `specfuse/orchestrator/learnings.py`), tokens
   shorter than three characters and numbers are dropped; a final `s` is removed from a token
   longer than three characters that does not end in `ss`.
2. **Weights.** A token weighs `ln((N + 1) / (n + 1)) + 1`, N being the number of lessons
   read and n the number whose rule line holds the token: a word every lesson uses counts for
   little, a rare one for much.
3. **Failure signatures.** The signatures are the snake_case names (`[a-z0-9]` words joined
   by `_`) found as an `outcome`, `failure_class` or `failure_signature` of a non-passing
   attempt in any scanned repo. A lesson *names* a signature when its text contains it.
4. **Match.** Two lessons match when the weighted Jaccard overlap of their token sets (weight
   of the shared tokens over weight of all their tokens) is at least **0.18** and they share
   at least **4** tokens. When both name the same failure signature the bars are **0.1** and
   **2** tokens.
5. **Clusters.** Lessons are taken oldest first (undated last; ties by repo, then line). Each
   joins the cluster whose first lesson it matches best, else starts a cluster. Matching
   only against a cluster's first lesson keeps one loosely worded entry from chaining
   unrelated lessons together.
6. **Distributed, not relearned.** A cluster whose rule lines are all identical, in two or
   more repos, was copied (a scaffold seed, a rule distributed by hand). It is counted under
   `identical` and left out of the report, unless its failure recurred.
7. **Recurrences.** A non-passing attempt in repo R recurs a cluster's lesson when it is dated
   after the earliest dated entry of that cluster in *another* repo, and either carries a
   signature the cluster names (`matched_by: signature`), or its `failure_class` and
   `failure_signature`, tokenised as above, hold at least **3** of the cluster's keywords
   (`matched_by: keywords`). Keywords are the tokens two or more of the cluster's rule lines
   share, the eight most shared (rarest first on a tie). When several clusters name one
   signature, its failures in R are reported once, against the cluster that named it first
   outside R. A lesson recorded in a single repo is reported too when its failure recurred
   elsewhere.

The thresholds are constants in the module and are echoed under `method` in the JSON. The
match is lexical: lessons worded without a word in common are not found, and two lessons
about the same tool can match without saying the same thing. Read each cluster before
promoting it.

## Proposed destination

First rule that applies:

| Destination | When |
|---|---|
| `upstream-issue` | The cluster names a failure signature (the loop already detects the failure, so a lint or driver change can refuse it before the attempt), or the rule line of at least half its entries is about tooling: it holds one of `lint`, `linter`, `driver`, `validator`, `hook`, `preflight`, `schema`, `scaffold`, `harness`. |
| `shared-rule` | Its failure recurred after another repo had recorded it, or it is recorded in three or more repos: a `shared/rules/` rule distributed to every component. |
| `orchestration-learnings` | Otherwise: record it once in the orchestration `LEARNINGS.md`. |

`reason` says which rule applied. The PM decides; a `shared/rules/` change goes through the
human.

## JSON contract

| Field | Meaning |
|---|---|
| `ok` | `true` when every reported cluster is already in the orchestration `LEARNINGS.md` and there is no recurrence. The exit code follows it. |
| `min_repos`, `state_root` | The arguments as used; `state_root` is `null` when none resolved. |
| `method` | `similarity` (`weighted-jaccard`), `threshold`, `threshold_with_shared_signature`, `min_shared_tokens`, `min_shared_tokens_with_shared_signature`, `token_weight`, `keyword_hits`. |
| `summary` | `entries` read, `clusters` recorded in `min_repos` or more repos, `recurrences`, `identical` clusters. |
| `warnings` | One line per repo whose working tree was read because it has no `origin/<default branch>`. |
| `repos[]` | Per repo: `repo` (its directory name, longer when two share one), `path`, `ref` (`origin/main`, or `working tree`), `learnings_file`, `entries`, `undated_entries`, `feature_folders`, `event_files`, `attempts`, `non_passing_attempts`, `malformed_lines`, `attempts_without_outcome`, `attempts_without_timestamp`, `notes`. |
| `clusters[]` | `id` (`C01`…, oldest first), `rule` (the first lesson's), `repos`, `first_recorded`, `keywords`, `signatures`, `identical`, `in_orchestration_learnings`, `destination`, `reason`, and `entries[]`: `repo`, `date`, `date_source` (`heading`, `git-blame`, `feature-events` or `null`), `tag`, `file`, `line`, `rule`. A cluster in fewer than `min_repos` repos is listed because its failure recurred. |
| `recurrences[]` | `cluster`, `repo` (where it failed), `lesson_repo` and `lesson_date` (the earliest record elsewhere), `own_lesson_date` (when the failing repo recorded it itself, or `null`), `attempts`, `first`, `last`, `matched_by` (`signature` or `keywords`), `signatures`, `sample` (up to five correlation ids). |
| `identical[]` | `rule`, `repos` of each cluster left out as distributed. |
