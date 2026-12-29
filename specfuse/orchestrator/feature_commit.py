#
# Copyright 2026 Specfuse contributors.
#
"""Commit the feature-folder edits a driver makes, so the loop will start on them (#265).

The loop refuses to start on tracked, uncommitted feature-folder changes
(specfuse/loop#74): its per-attempt `git reset --hard` would discard them. Every edit the
runner makes to a loop feature folder (arming a gate, a standing re-arm) is therefore
committed here, in the feature's own worktree, and only the folder's changed files.
"""

from __future__ import annotations

import subprocess
from pathlib import Path


def changed_files(feature_dir: Path) -> list[str]:
    """Paths under *feature_dir* with changes (tracked or new), relative to the repo root."""
    proc = subprocess.run(["git", "-C", str(feature_dir), "status", "--porcelain", "--", "."],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        return []
    root = subprocess.run(["git", "-C", str(feature_dir), "rev-parse", "--show-toplevel"],
                          capture_output=True, text=True).stdout.strip()
    out = []
    for line in proc.stdout.splitlines():
        path = line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        out.append(path)
    return out if root else []


def commit_folder(feature_dir: Path, message: str) -> bool:
    """Commit what changed under *feature_dir*. True when committed or nothing changed;
    False, with git's reason printed, when the commit failed."""
    files = changed_files(feature_dir)
    if not files:
        return True
    root = subprocess.run(["git", "-C", str(feature_dir), "rev-parse", "--show-toplevel"],
                          capture_output=True, text=True).stdout.strip()
    add = subprocess.run(["git", "-C", root, "add", "--", *files], capture_output=True, text=True)
    commit = add if add.returncode != 0 else subprocess.run(
        ["git", "-C", root, "commit", "-q", "-m", message, "--", *files],
        capture_output=True, text=True)
    if commit.returncode != 0:
        print(f"    [error] could not commit the feature-folder edits ({message}): "
              f"{(commit.stderr or commit.stdout).strip()[:300]}. The loop will not start on "
              f"uncommitted edits: commit them, then re-run.")
        return False
    return True
