#!/usr/bin/env python3
# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""PreToolUse hook: keep an orchestration-repo session out of the product specs.

Wired by `specfuse pm init` / `specfuse pm upgrade` into the orchestration repo's
`.claude/settings.json` for Edit|Write|MultiEdit|NotebookEdit, and shipped in the
substrate (`shared/hooks/`), so it is pinned to the installed wheel like the rules.

The specs agent owns the product specs (docs/orchestrator-architecture.md;
agents/qa/CLAUDE.md anti-pattern 9). A session started in the orchestration repo
reaches sibling repos, so this hook refuses a write into the specs repo, with one
carve-out: `<specs repo>/product/test-plans/`, which the QA agent writes
(agents/qa/CLAUDE.md). A spec that needs changing goes through a spec issue
(`specfuse.orchestrator.raise_spec_issue`); the specs agent edits the specs from a
session in the specs repo itself, where this hook is not wired.

Which repository is the specs repo comes from the project, not a constant: the
*Specs repo* row (`<owner>/<name>`) of the orchestration repo's
`project/specs-handoff-contract.md`, *Project parameters*. A git checkout is that
repo when its `origin` remote names `<owner>/<name>` or, failing that, when its
directory is called `<name>`; a worktree of it counts too. The whole checkout is
guarded, whatever its layout (`api/specs/`, `product/`, handbooks, seeds), because
every file in it is the specs agent's (#202).

Until that row is filled in, the hook falls back to the rule it had before: a
write under `<repo>/product/` at a git repository root outside the orchestration
repo is refused, `<repo>/product/test-plans/` excepted. `specfuse pm upgrade`
warns while the fallback is all there is (`scope_warning`).

Everything else is allowed, including every path inside the orchestration repo.
The hook fails open: input it cannot read, or a tool call without a path, is
allowed. Exit 2 blocks the call and its stderr is shown to the agent.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

_PRODUCT_DIR = "product"
_ALLOWED_SUBDIR = "test-plans"
_CONTRACT = Path("project") / "specs-handoff-contract.md"
_SPECS_REPO_ROW = re.compile(r"^\|\s*Specs repo\s*\|(.*)\|\s*$")
_TICKED = re.compile(r"`([^`]+)`")
_SLUG = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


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


def specs_repo(project_dir: str | Path | None) -> str | None:
    """The `<owner>/<name>` the contract's *Specs repo* row names, or None while it
    is missing, still `TODO(project)`, or not an `<owner>/<name>`."""
    if not project_dir:
        return None
    try:
        text = (Path(project_dir) / _CONTRACT).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        m = _SPECS_REPO_ROW.match(line)
        if not m or "TODO(project)" in m.group(1):
            continue
        ticked = _TICKED.findall(m.group(1))
        value = (ticked[0] if ticked else m.group(1)).strip()
        if _SLUG.match(value):
            return value
    return None


def _repo_root(path: Path) -> Path | None:
    for ancestor in path.parents:
        if (ancestor / ".git").exists():
            return ancestor
    return None


def _origin_url(root: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "config", "--get", "remote.origin.url"],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def _names_slug(url: str, slug: str) -> bool:
    url = url.rstrip("/").lower()
    if url.endswith(".git"):
        url = url[:-4]
    slug = slug.lower()
    return url == slug or url.endswith("/" + slug) or url.endswith(":" + slug)


def is_specs_checkout(root: Path, slug: str) -> bool:
    """True when the git checkout at `root` is the repository `slug` names."""
    url = _origin_url(root)
    if url is not None:
        return _names_slug(url, slug)
    return root.name.lower() == slug.split("/", 1)[1].lower()


def _in_test_plans(rel: Path) -> bool:
    return rel.parts[:2] == (_PRODUCT_DIR, _ALLOWED_SUBDIR) and len(rel.parts) > 2


def refusal(payload: dict, project_dir: str | None) -> str | None:
    """The reason to refuse this tool call, or None to allow it."""
    raw = _target_path(payload)
    if raw is None:
        return None
    base = Path(payload.get("cwd") or project_dir or os.getcwd())
    path = (base / raw).resolve() if not Path(raw).is_absolute() else Path(raw).resolve()

    if project_dir and _is_within(path, Path(project_dir).resolve()):
        return None

    slug = specs_repo(project_dir)
    root = _repo_root(path)
    if slug and root is not None and is_specs_checkout(root, slug):
        if _in_test_plans(path.relative_to(root)):
            return None
        return (
            f"deny-specs-edit: {path} is in the specs repo {slug} ({root}). "
            "From the orchestration repo, only product/test-plans/ there may be written; "
            "the specs agent owns the rest. Raise a spec issue instead "
            "(python3 -m specfuse.orchestrator.raise_spec_issue)."
        )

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


def scope_warning(project_dir: str | Path) -> str | None:
    """What `specfuse pm upgrade` prints while the guard is only the `product/`
    fallback, or None once the contract names the specs repo."""
    if specs_repo(project_dir) is not None:
        return None
    return (
        f"warning: deny-specs-edit: {_CONTRACT} names no Specs repo (`<owner>/<name>`), "
        "so the hook guards only a product/ directory at a repository root. A specs repo "
        "laid out by the authoring kit (api/specs/...) is not protected until that row "
        "is filled in."
    )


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
