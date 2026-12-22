# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""`specfuse pm drift check`: which generated groups are behind the specs.

The Specfuse generator stamps every group it writes into a component repo with what it was
built from: `specfuse-stamp.<Group>.json` at the group's output root (`<dir>/gen-src/` in a
.NET repo, `lib/<layer>/` in a Flutter package), holding `generatorVersion`, `group` and
`specsCommit`. Targeted regeneration happens inside initiatives, but most spec changes
land outside them, and nothing else tells a component repo its generated code is behind.

For each component repo this reads every stamp and compares it with the specs repo:

- **behind** — `git diff --name-only <specsCommit> <specs-ref> -- <inputs>` in the specs repo
  is non-empty (the generator's inputs changed since the group was generated), or
  `--generator-version` is given and differs from the stamp's `generatorVersion`;
- **unknown** — the stamp's `specsCommit` is not in the specs clone (fetch it), or the stamp
  is unreadable;
- **covered** — behind, but the repo has an open pull request that changes a stamp
  (`--covered-by-open-prs`): regeneration is already in flight;
- **current** — none of the above.

Stamps are read from the component repo's `origin/main` when that ref exists, else `HEAD`,
through `git ls-tree` / `git show`: never the working tree, so a dirty checkout cannot lie.

Read only and local: it never fetches and never writes, in any repo. Fetch the clones first
to measure against the remote. Only `--covered-by-open-prs` reaches the network, and only to
read (`gh pr list`). Exit 0 when every group is current or covered, 1 when any is behind or
unknown, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

_STAMP = re.compile(r"(?:^|/)specfuse-stamp\.([^/]+)\.json$")
_GITHUB = re.compile(r"github\.com[:/]+([^/]+)/([^/]+?)(?:\.git)?/?$")
SAMPLE = 5  # changed input files shown per group

CURRENT, BEHIND, UNKNOWN, COVERED = "current", "behind", "unknown", "covered"

# owner/repo -> open PRs as `gh pr list --json number,title,files` returns them.
# Raises GhError when GitHub cannot be asked.
ListOpenPrs = Callable[[str], list[dict]]


class GhError(RuntimeError):
    pass


class UsageError(ValueError):
    pass


@dataclass
class Group:
    group: str
    stamp: str
    generator_version: str | None = None
    specs_commit: str | None = None
    status: str = CURRENT
    reasons: list[str] = field(default_factory=list)
    changed_inputs: int = 0
    changed_sample: list[str] = field(default_factory=list)
    covered_by: int | None = None


@dataclass
class Repo:
    repo: str
    ref: str
    github: str | None = None
    groups: list[Group] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# git
# --------------------------------------------------------------------------- #


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],  # noqa: S603,S607 — fixed argv
                          capture_output=True, text=True, check=False)


def _has_commit(repo: Path, rev: str) -> bool:
    return _git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}").returncode == 0


def _is_repo(path: Path) -> bool:
    return path.is_dir() and _git(path, "rev-parse", "--git-dir").returncode == 0


def stamp_ref(repo: Path) -> str:
    """Where a component repo's stamps are read from: `origin/main` when fetched, else HEAD."""
    return "origin/main" if _has_commit(repo, "origin/main") else "HEAD"


def github_slug(repo: Path) -> str | None:
    """`owner/repo` from the clone's `origin` URL, when it points at GitHub."""
    r = _git(repo, "remote", "get-url", "origin")
    if r.returncode != 0:
        return None
    m = _GITHUB.search(r.stdout.strip())
    return f"{m.group(1)}/{m.group(2)}" if m else None


def read_stamps(repo: Path, ref: str) -> list[Group]:
    """Every `specfuse-stamp.<Group>.json` committed at `ref`, at any depth."""
    r = _git(repo, "ls-tree", "-r", "--name-only", "-z", ref)
    if r.returncode != 0:
        raise UsageError(f"cannot list {ref} in {repo}: {r.stderr.strip()}")
    groups: list[Group] = []
    for path in sorted(p for p in r.stdout.split("\0") if p):
        m = _STAMP.search(path)
        if not m:
            continue
        g = Group(group=m.group(1), stamp=path)
        shown = _git(repo, "show", f"{ref}:{path}")
        try:
            data = json.loads(shown.stdout) if shown.returncode == 0 else None
        except json.JSONDecodeError:
            data = None
        if not isinstance(data, dict):
            g.status = UNKNOWN
            g.reasons.append(f"{path} is not a JSON object")
        else:
            g.group = str(data.get("group") or g.group)
            g.generator_version = data.get("generatorVersion")
            g.specs_commit = data.get("specsCommit")
        groups.append(g)
    return groups


# --------------------------------------------------------------------------- #
# the comparison
# --------------------------------------------------------------------------- #


def assess(g: Group, specs: Path, specs_ref: str, inputs: list[str],
           generator_version: str | None) -> None:
    """Set `g.status` from its stamp against the specs repo."""
    if g.status == UNKNOWN:
        return
    if not g.specs_commit:
        g.status = UNKNOWN
        g.reasons.append("stamp has no specsCommit")
        return
    if not _has_commit(specs, g.specs_commit):
        g.status = UNKNOWN
        g.reasons.append(f"specsCommit {g.specs_commit[:12]} is not in the specs clone "
                         "(fetch it, or the group was generated from an unpublished commit)")
        return
    r = _git(specs, "diff", "--name-only", g.specs_commit, specs_ref, "--", *inputs)
    if r.returncode != 0:
        g.status = UNKNOWN
        g.reasons.append(r.stderr.strip() or "git diff failed")
        return
    changed = sorted(p for p in r.stdout.splitlines() if p.strip())
    if changed:
        g.status = BEHIND
        g.changed_inputs = len(changed)
        g.changed_sample = changed[:SAMPLE]
        more = f" and {len(changed) - SAMPLE} more" if len(changed) > SAMPLE else ""
        g.reasons.append(f"{len(changed)} input file(s) changed since {g.specs_commit[:12]}: "
                         + ", ".join(g.changed_sample) + more)
    if generator_version and g.generator_version != generator_version:
        g.status = BEHIND
        g.reasons.append(f"generated by {g.generator_version or '(no version)'}, "
                         f"pinned {generator_version}")


def gh_list_open_prs(slug: str) -> list[dict]:
    """Open PRs of `slug` with their files, through `gh`."""
    try:
        r = subprocess.run(  # noqa: S603,S607 — fixed argv
            ["gh", "pr", "list", "-R", slug, "--state", "open", "--limit", "100",
             "--json", "number,title,files"],
            capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise GhError("gh is not installed") from exc
    if r.returncode != 0:
        raise GhError(r.stderr.strip() or f"gh pr list -R {slug} failed")
    try:
        prs = json.loads(r.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise GhError(f"gh pr list -R {slug} returned invalid JSON") from exc
    return prs if isinstance(prs, list) else []


def regeneration_pr(prs: list[dict]) -> dict | None:
    """The first open PR that changes a generator stamp."""
    for pr in sorted(prs, key=lambda p: p.get("number") or 0):
        for f in pr.get("files") or []:
            if _STAMP.search(f.get("path") or ""):
                return pr
    return None


def check(specs: Path, repos: list[Path], *, specs_ref: str = "origin/main",
          inputs: list[str] | None = None, generator_version: str | None = None,
          covered_by_open_prs: bool = False,
          list_open_prs: ListOpenPrs = gh_list_open_prs) -> tuple[list[Repo], list[str]]:
    """Every stamp of every repo, assessed. Returns the repos and any warnings.

    Raises UsageError when a path is not a git repo, `specs_ref` does not resolve, or an
    input path does not exist at `specs_ref`."""
    inputs = inputs or []
    warnings: list[str] = []
    if not _is_repo(specs):
        raise UsageError(f"{specs} is not a git repo")
    if not _has_commit(specs, specs_ref):
        raise UsageError(f"{specs_ref} is not a commit in {specs} (fetch it, or pass --specs-ref)")
    for p in inputs:
        if _git(specs, "cat-file", "-e", f"{specs_ref}:{p.rstrip('/')}").returncode != 0:
            raise UsageError(f"input {p} does not exist at {specs_ref} in {specs}")
    for path in repos:
        if not _is_repo(path):
            raise UsageError(f"{path} is not a git repo")

    out: list[Repo] = []
    for path in repos:
        ref = stamp_ref(path)
        repo = Repo(repo=str(path), ref=ref, github=github_slug(path))
        repo.groups = read_stamps(path, ref)
        if not repo.groups:
            repo.notes.append(f"no specfuse-stamp.*.json at {ref}")
        for g in repo.groups:
            assess(g, specs, specs_ref, inputs, generator_version)
        if covered_by_open_prs and any(g.status == BEHIND for g in repo.groups):
            _cover(repo, list_open_prs, warnings)
        out.append(repo)
    return out, warnings


def _cover(repo: Repo, list_open_prs: ListOpenPrs, warnings: list[str]) -> None:
    if repo.github is None:
        warnings.append(f"{repo.repo}: origin is not a GitHub URL; open PRs not checked")
        return
    try:
        pr = regeneration_pr(list_open_prs(repo.github))
    except GhError as exc:
        warnings.append(f"{repo.github}: could not list open PRs ({exc}); treated as not covered")
        return
    if pr is None:
        return
    for g in repo.groups:
        if g.status == BEHIND:
            g.status = COVERED
            g.covered_by = pr.get("number")
            g.reasons.append(f"regeneration in flight in #{pr.get('number')}"
                             + (f" ({pr['title']})" if pr.get("title") else ""))


def summary(repos: list[Repo]) -> dict[str, int]:
    counts = {CURRENT: 0, BEHIND: 0, UNKNOWN: 0, COVERED: 0}
    for repo in repos:
        for g in repo.groups:
            counts[g.status] += 1
    return counts


# --------------------------------------------------------------------------- #
# the command
# --------------------------------------------------------------------------- #


def _render(repos: list[Repo], warnings: list[str], info: dict) -> str:
    inputs = ", ".join(info["inputs"]) or "(whole repo)"
    lines = [f"specs: {info['specs_repo']} @ {info['specs_ref']} ({info['specs_head'][:12]})"
             f"  inputs: {inputs}"]
    for repo in repos:
        lines.append(f"{repo.repo}  ({repo.ref}{', ' + repo.github if repo.github else ''})")
        for note in repo.notes:
            lines.append(f"  note: {note}")
        width = max((len(g.group) for g in repo.groups), default=0)
        for g in repo.groups:
            stamp = f"{g.generator_version or '?'} @ {(g.specs_commit or '?')[:12]}"
            detail = "; ".join(g.reasons) or stamp
            lines.append(f"  {g.group:<{width}}  {g.status:<7}  {detail}")
    for w in warnings:
        lines.append(f"warning: {w}")
    c = info["summary"]
    if c[BEHIND] or c[UNKNOWN]:
        lines.append(f"{c[BEHIND]} group(s) behind, {c[UNKNOWN]} unknown"
                     + (f", {c[COVERED]} covered by an open PR" if c[COVERED] else "")
                     + ": regenerate the behind groups")
    else:
        lines.append("ok: every generated group is current"
                     + (f" or covered by an open PR ({c[COVERED]})" if c[COVERED] else ""))
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, list_open_prs: ListOpenPrs = gh_list_open_prs) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm drift",
        description="Generated code against the specs: which generated groups are behind "
                    "(read only, local clones; never fetches).",
    )
    sub = ap.add_subparsers(dest="command", required=True)
    chk = sub.add_parser(
        "check",
        help="compare every specfuse-stamp.<Group>.json with the specs repo",
        description="For each component repo, read every generator stamp "
                    "(specfuse-stamp.<Group>.json, at any depth) from its origin/main, else HEAD "
                    "(committed content, not the working tree), and report each group as "
                    "current, behind (the specs changed under the generator inputs since its "
                    "specsCommit, or its generatorVersion differs from --generator-version), "
                    "unknown (specsCommit not in the specs clone) or covered (an open PR "
                    "already regenerates it). Never fetches: fetch the clones first. "
                    "Exit 0 when nothing is behind or unknown, 1 otherwise, 2 on a usage error.",
    )
    chk.add_argument("--specs-repo", required=True, metavar="PATH",
                     help="a local clone of the specs repo")
    chk.add_argument("--specs-ref", default="origin/main", metavar="REF",
                     help="the specs revision to compare with (default: origin/main)")
    chk.add_argument("--repo", action="append", required=True, metavar="PATH", dest="repos",
                     help="a local clone of a component repo; repeat for each")
    chk.add_argument("--input", action="append", default=[], metavar="PATH", dest="inputs",
                     help="a generator input, relative to the specs repo root (e.g. "
                          "api/specs/v3, restomanager-project.json); repeat for each. The "
                          "project's handoff contract lists them (spec root, generator project "
                          "config) as the inputs its freshness check guards. Default: the "
                          "whole specs repo")
    chk.add_argument("--generator-version", metavar="X",
                     help="the pinned generator version; a stamp from another one is behind")
    chk.add_argument("--covered-by-open-prs", action="store_true",
                     help="ask GitHub (gh pr list) whether a repo with behind groups has an "
                          "open PR changing a stamp; if so its behind groups are covered and "
                          "do not fail the check")
    chk.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)

    specs = Path(args.specs_repo)
    try:
        repos, warnings = check(specs, [Path(r) for r in args.repos], specs_ref=args.specs_ref,
                                inputs=args.inputs, generator_version=args.generator_version,
                                covered_by_open_prs=args.covered_by_open_prs,
                                list_open_prs=list_open_prs)
    except UsageError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    head = _git(specs, "rev-parse", f"{args.specs_ref}^{{commit}}").stdout.strip()
    counts = summary(repos)
    ok = not (counts[BEHIND] or counts[UNKNOWN])
    info = {"specs_repo": str(specs), "specs_ref": args.specs_ref, "specs_head": head,
            "inputs": args.inputs, "generator_version": args.generator_version,
            "summary": counts}
    if args.json:
        print(json.dumps({**info, "ok": ok, "repos": [asdict(r) for r in repos],
                          "warnings": warnings}, indent=2))
    else:
        print(_render(repos, warnings, info))
    return 0 if ok else 1
