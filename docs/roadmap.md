# The initiative roadmap, generated

`roadmap.md` at the root of the orchestration repo indexes its initiatives. Kept by hand, it
drifted from the registries in four ways: an initiative's state, a missing row, a row in the
wrong track's table, and a stale next-step block (#273). Its index is now generated from the
registries and the event log, so none of the four can happen.

```
specfuse pm roadmap            # print the generated part
specfuse pm roadmap --write    # write it into roadmap.md between its markers
specfuse pm roadmap --check    # exit 1 when roadmap.md's part differs from the registries
```

The generated part sits between two markers; everything outside them (the introduction, your
notes, the `## INIT-…` sections the poller projects next steps into) is left byte for byte:

```
<!-- specfuse:roadmap:begin -->
<!-- specfuse:roadmap:end -->
```

`--write` adds the markers at the end of the file when they are missing. A starter
`roadmap.md` from `specfuse pm init` already has them.

What it holds:

- **One table per track**, in the order `project/tracks.yml` declares, then "Unclassified" for
  an initiative with no `track` or one the file does not declare. Without `project/tracks.yml`,
  one table. Each row: the initiative (linked to its registry), its title (the registry's first
  `# ` heading; failing that, the title the initiative's row in `roadmap.md` already shows,
  so a hand-kept table's titles survive the first `--write`; an initiative with neither is
  named in a warning), its state, features done out of the graph's size (from the event log's last label
  per feature), and its repos.
- **Next steps**: for each initiative in `planning`, `plan_review`, `generating`,
  `in_progress` or `blocked`, its `next_step`: summary, owner, what it is blocked on, how many
  items are owed by a person, and when it was written.

Only files named `INIT-YYYY-NNNN.md` are initiatives; a sidecar beside one is not.

Run `--check` in CI, or after `specfuse pm transition` and `specfuse pm update`, to catch an
index that was not rewritten; `--write` and commit to bring it back in step.
