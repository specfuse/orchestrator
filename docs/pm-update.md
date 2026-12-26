# `specfuse pm update`: one PM status change, one commit

A visible status change on an initiative touches several files: the registry's `next_step`,
the plan's progress log, the decision log and its rendered page. Written by hand, each landed
in its own pull request (one initiative produced about 18 such pull requests in two days),
and the page went stale when nobody re-rendered it. `specfuse pm update` writes them
together, checks them, and makes one commit (#210).

```
specfuse pm update --initiative INIT-2026-0040 --summary TEXT --owner OWNER
                   [--owner-repo OWNER/REPO] [--blocking-on TEXT] [--progress LINE]
                   [--decision PATH ...] [--state-root PATH] [--no-commit] [--dry-run]
```

| Flag | Effect |
|---|---|
| `--summary TEXT` | `next_step.summary`: the next concrete action, not a status report. |
| `--owner OWNER` | `next_step.owner`, one of the schema's values: `human`, `specs-agent`, `pm-agent`, `component-loop`, `qa-agent`, `qa-dispatcher`, `runner`, `merge-watcher`. Anything else is refused. |
| `--owner-repo OWNER/REPO` | `next_step.owner_repo`, required for `component-loop` and `qa-agent` (the current one is kept when the flag is left out); refused for other owners, and removed from the registry when the owner is not repo-scoped. |
| `--blocking-on TEXT` | `next_step.blocking_on`. Left out, any current `blocking_on` is **removed**: the new step is actionable now. |
| `--progress LINE` | One line appended to the plan's progress log (below). |
| `--decision PATH` | A decision file (`D-NNN.json`) to add to `features/<INIT>-decisions/`. Repeatable. A file already in the log is checked and committed as it is; one whose id is taken by a different decision is refused (take `specfuse pm decisions next-id`). |
| `--no-commit` | Write the files, do not commit. |
| `--dry-run` | Print the diffs and what would be added, rendered and committed; write nothing. |

## What it does

1. **Registry.** Rewrites `next_step` in `features/<INIT>.md`: `summary`, `owner`,
   `owner_repo`, `blocking_on`, and `updated` (today, UTC). The block is edited as text, not
   by loading and dumping the YAML: the rest of the frontmatter (its comments, key order and
   quoting), the body, and every other key inside `next_step` stay byte for byte. That
   includes `needs_human`, which the PM edits by hand, and keys this command does not know.
   The edit is verified by reading both versions back: only the keys it set may differ.
2. **Progress log.** Appends `- YYYY-MM-DD: LINE` to the end of the plan's progress log in
   `features/<INIT>-plan.md`. The progress log is the plan's last section whose heading
   starts with `## Progress` (`## Progress log`, or a dated `## Progress (2026-12-25)`);
   headings inside fenced code blocks do not count. A plan without one gets a
   `## Progress log` section at its end. The log is append-only: one dated line per status
   change, newest last, linking decisions by id (`D-014`) rather than restating them.
3. **Decisions.** Copies each `--decision` file into the log, then runs
   `specfuse pm decisions check` on the whole log (schema, the `decided_by` enum, supersede
   links, `amends` against the feature graph, `answer_ref` against the registry). Its
   warnings (a `human-answer` or `standing-authorization` decision without `answer_ref`) are
   printed and do not stop the write.
4. **Page.** Renders `features/<INIT>-decisions.html` in place when the log has a decision
   ([`decision-log.md`](decision-log.md)), so the committed page always matches the log.
5. **Validation.** Validates the new registry frontmatter as `specfuse validate-frontmatter`
   does (schema, tracks and themes); its warnings are printed.
6. **Commit.** One commit of exactly the files it wrote, `chore(<INIT>): <summary>` (a long
   summary is cut near 100 characters and given whole in the body, with the progress line
   and the decisions added). Other changes in the working tree are left alone.

Every check runs on the new content **before anything is written**. When one fails, the
command prints every problem, writes nothing, and exits 1.

Exit codes: `0` done (or, with `--dry-run`, would be); `1` a check failed, or the files were
written and the commit failed (the message says which); `2` usage error (no state root, no
registry, no plan for `--progress`, no decision log for `--decision`, not in a git work tree
without `--no-commit`).

## Downstream goal and status panels

A goal file in another repository, a status panel or a dashboard that shows where an
initiative stands is derived from the registry, through `specfuse pm status --json`
([`status-json.md`](status-json.md)), never hand-copied. `pm update` changes the registry;
the panel regenerates from it. A hand-kept copy needs its own pull request on every status
change and drifts; where they disagree, the registry wins.
