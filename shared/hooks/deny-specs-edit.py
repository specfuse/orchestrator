#!/usr/bin/env python3
# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""PreToolUse hook: keep an orchestration-repo session out of the product specs.

Wired by `specfuse pm init` / `specfuse pm upgrade` into the orchestration repo's
`.claude/settings.json` for Edit|Write|MultiEdit|NotebookEdit, and shipped in the
substrate (`shared/hooks/`), so it is pinned to the installed wheel like the rules.

The specs agent owns `/product/` in the product specs repo
(docs/orchestrator-architecture.md; agents/qa/CLAUDE.md anti-pattern 9). A session
started in the orchestration repo reaches sibling repos, so this hook refuses a
write to any file under `<repo>/product/`, where `<repo>` is a git repository root
outside the orchestration repo, with one carve-out: `<repo>/product/test-plans/`,
which the QA agent writes (agents/qa/CLAUDE.md). A spec that needs changing goes
through a spec issue (`specfuse.orchestrator.raise_spec_issue`); the specs agent
edits `/product/` from a session in the specs repo itself, where this hook is not
wired.

Everything else is allowed, including every path inside the orchestration repo.
The hook fails open: input it cannot read, or a tool call without a path, is
allowed. Exit 2 blocks the call and its stderr is shown to the agent.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_PRODUCT_DIR = "product"
_ALLOWED_SUBDIR = "test-plans"


def _target_path(payload: dict) -> str | None:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    for key in ("file_path", "notebook_path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def refusal(payload: dict, project_dir: str | None) -> str | None:
    """The reason to refuse this tool call, or None to allow it."""
    raw = _target_path(payload)
    if raw is None:
        return None
    base = Path(payload.get("cwd") or project_dir or os.getcwd())
    path = (base / raw).resolve() if not Path(raw).is_absolute() else Path(raw).resolve()

    if project_dir and _is_within(path, Path(project_dir).resolve()):
        return None

    for ancestor in path.parents:
        if ancestor.name != _PRODUCT_DIR or not (ancestor.parent / ".git").exists():
            continue
        rel = path.relative_to(ancestor)
        if rel.parts and rel.parts[0] == _ALLOWED_SUBDIR:
            return None
        return (
            f"deny-specs-edit: {path} is a product spec in {ancestor.parent}. "
            "From the orchestration repo, only /product/test-plans/ may be written; "
            "the specs agent owns the rest of /product/. Raise a spec issue instead "
            "(python3 -m specfuse.orchestrator.raise_spec_issue)."
        )
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        return 0
    if not isinstance(payload, dict):
        return 0
    try:
        reason = refusal(payload, os.environ.get("CLAUDE_PROJECT_DIR"))
    except (OSError, RuntimeError, ValueError):
        return 0
    if reason is None:
        return 0
    sys.stderr.write(reason + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
