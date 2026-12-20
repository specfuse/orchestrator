#
# Copyright 2026 Specfuse contributors.
#
"""Where a dispatched initiative feature runs (#154).

A feature `INIT-YYYY-NNNN/FNN` runs in a git worktree of its component repo, on
the branch `feat/INIT-YYYY-NNNN-FNN-<slug>` that the loop's adopt step cuts. The
runner creates `<repos_root>/<repo>-wt/INIT-YYYY-NNNN-FNN`, but nothing forces
that layout: an operator or an agent can check the branch out anywhere (for
example `<root>/.runner/<Repo>-0036-F02`). See `docs/feature-locations.md`.

Resolution, offline and without globbing:

1. the latest `feature_dispatched` event for the feature, when its worktree still
   exists (`source: "event"`);
2. else `git worktree list --porcelain` of the component checkout, matching the
   feature's branch (`source: "git_worktree"`);
3. else the latest `feature_dispatched` event even though its worktree is gone
   (`exists: false`), so a reader still learns where it last ran;
4. else `None`: the feature has not been dispatched.

Every worktree of a component repo carries a copy of every feature folder; only
the copy on the feature's own branch is current, which is the one this module
returns.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

FEATURE_DISPATCHED = "feature_dispatched"


def branch_prefix(initiative: str, fid: str) -> str:
    """`feat/INIT-YYYY-NNNN-FNN-`: the loop's branch name for a feature, minus its slug."""
    return f"feat/{initiative}-{fid}-"


def checkout_path(repos_root: Path, repo_slug: str) -> Path:
    """The component repo's main checkout: `<repos_root>/<repo name>`."""
    return repos_root / repo_slug.split("/")[-1]


def parse_worktree_porcelain(text: str) -> list[dict]:
    """`git worktree list --porcelain` output -> `[{"path", "branch"}]`.

    `branch` is the short name (`refs/heads/` stripped), or None for a detached
    or bare worktree.
    """
    out: list[dict] = []
    current: dict | None = None
    for line in text.splitlines():
        if line.startswith("worktree "):
            current = {"path": line[len("worktree "):], "branch": None}
            out.append(current)
        elif current is not None and line.startswith("branch "):
            ref = line[len("branch "):]
            current["branch"] = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
    return out


def git_worktrees(checkout: Path) -> list[dict]:
    """Every worktree of the repo at *checkout*; empty when it is not a git repo."""
    if not checkout.exists():
        return []
    r = subprocess.run(
        ["git", "-C", str(checkout), "worktree", "list", "--porcelain"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        return []
    return parse_worktree_porcelain(r.stdout)


def last_dispatch(events: list[dict], initiative: str, fid: str) -> dict | None:
    """The payload of the latest `feature_dispatched` event for `initiative/fid`, with its
    timestamp under `"timestamp"`; None when there is none."""
    cid = f"{initiative}/{fid}"
    found: dict | None = None
    for ev in events:
        if ev.get("event_type") != FEATURE_DISPATCHED or ev.get("correlation_id") != cid:
            continue
        if found is None or str(ev.get("timestamp", "")) >= str(found.get("timestamp", "")):
            found = {**ev.get("payload", {}), "timestamp": ev.get("timestamp")}
    return found


def feature_location(events: list[dict], repos_root: Path, repo_slug: str,
                     initiative: str, fid: str) -> dict | None:
    """Where `initiative/fid` runs: `{repo, worktree, branch, source, exists}`, or None.

    See the module docstring for the resolution order.
    """
    ev = last_dispatch(events, initiative, fid)
    if ev and Path(ev["worktree"]).is_dir():
        return {"repo": ev.get("repo", repo_slug), "worktree": ev["worktree"],
                "branch": ev["branch"], "source": "event", "exists": True}
    prefix = branch_prefix(initiative, fid)
    for wt in git_worktrees(checkout_path(repos_root, repo_slug)):
        if wt["branch"] and wt["branch"].startswith(prefix):
            return {"repo": repo_slug, "worktree": wt["path"], "branch": wt["branch"],
                    "source": "git_worktree", "exists": Path(wt["path"]).is_dir()}
    if ev:
        return {"repo": ev.get("repo", repo_slug), "worktree": ev["worktree"],
                "branch": ev["branch"], "source": "event", "exists": False}
    return None


def feature_dir(worktree: Path, initiative: str, fid: str) -> Path | None:
    """The loop feature folder `.specfuse/features/INIT-YYYY-NNNN-FNN-<slug>` in *worktree*."""
    feats = worktree / ".specfuse" / "features"
    if not feats.is_dir():
        return None
    prefix = f"{initiative}-{fid}-"
    for d in sorted(feats.iterdir()):
        if d.is_dir() and d.name.startswith(prefix):
            return d
    return None


def dispatch_payload(repo_slug: str, worktree: Path, branch: str,
                     loop_feature_dir: Path | None) -> dict:
    """The `feature_dispatched` payload for a feature about to run in *worktree*."""
    payload = {"repo": repo_slug, "worktree": str(worktree.resolve()), "branch": branch}
    if loop_feature_dir is not None:
        payload["feature_dir"] = str(loop_feature_dir.resolve().relative_to(worktree.resolve()))
    return payload


def needs_dispatch_event(events: list[dict], initiative: str, fid: str, payload: dict) -> bool:
    """True unless the latest `feature_dispatched` for the feature already says *payload*.

    The runner re-enters a feature on every pass; recording only changes keeps the log
    to one event per place a feature ran.
    """
    last = last_dispatch(events, initiative, fid)
    if last is None:
        return True
    return any(last.get(k) != v for k, v in payload.items())
