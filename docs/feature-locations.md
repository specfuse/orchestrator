# Where a dispatched feature runs

An initiative feature `INIT-YYYY-NNNN/FNN` is a single-repo feature that a
component repo's loop grinds. It runs in a **git worktree** of that component
repo, on the feature branch the loop's adopt step cuts:

```
feat/INIT-YYYY-NNNN-FNN-<slug>
```

The loop feature folder sits in that worktree at
`.specfuse/features/INIT-YYYY-NNNN-FNN-<slug>/`. Every worktree of the repo
carries a copy of every feature folder, but only the copy **on the feature's own
branch** is current. A reader must use that one.

## The runner's layout

`specfuse runner` resolves component checkouts under `--repos-root` (default: the
parent of the orchestration repo) and, per feature:

| Case | Where the loop runs |
|---|---|
| Feature adopted, branch not cut yet | the main checkout `<repos_root>/<repo>`, once (the loop cuts the branch) |
| Main checkout is on the feature branch | the main checkout |
| Otherwise | `<repos_root>/<repo>-wt/INIT-YYYY-NNNN-FNN`, created on the feature branch |
| Branch already checked out in another worktree | that worktree |

`<repo>` is the repo name without its owner (`acme/api` → `api`).

## Other layouts

Nothing forces the runner's layout. An operator or an agent can check a feature
branch out anywhere. The RestoManager workspace, for example, keeps runs under
`<root>/.runner/<Repo>-<NNNN>-<FNN>`. **`.runner/` is not an orchestrator layout**,
and readers must not depend on it or on any other path convention.

## Finding a feature's worktree

From the orchestration repo alone, offline, without globbing:

1. **`feature_dispatched` event.** When the runner starts a feature's loop it
   appends `feature_dispatched` to `events/<INIT>.jsonl`, with
   `correlation_id: INIT-YYYY-NNNN/FNN` and payload
   `{repo, worktree, branch, feature_dir?}` (absolute `worktree`, `feature_dir`
   relative to it). It does so again only when the place changes, so the latest
   event is the current place. If that worktree still exists, use it.
2. **`git worktree list --porcelain`** of the component checkout
   (`<repos_root>/<repo>`): the worktree whose branch starts with
   `feat/INIT-YYYY-NNNN-FNN-`. This finds hand-made worktrees such as `.runner/`
   ones too.
3. Otherwise, the last `feature_dispatched` event, marked as gone
   (`exists: false`).
4. Otherwise the feature has not been dispatched.

`specfuse.orchestrator.locate.feature_location()` implements this order, and
`specfuse pm status` (#153) reports its result per feature (`location`).
