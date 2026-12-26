#
# Copyright 2026 Specfuse contributors.
#
"""Typed external blockers on `next_step.blocked_by` (#206).

An initiative's next step often waits for something outside its feature graph: a bug in
another repo, the pull request that fixes it, a release of a tool. `next_step.blocked_by`
names each one as `{ref, kind, until, note?, feature?}` (`feature`: the graph entry the blocker
is reported against, such as the regen entry a generator issue holds, #228):

- `kind: issue`, `ref: owner/repo#N`, `until: closed`;
- `kind: pr`, `ref: owner/repo#N`, `until: merged` (or `closed`: closed either way);
- `kind: release`, `ref: owner/repo@<version or glob>`, `until: published`.

This module evaluates them through the `gh` CLI. `specfuse pm status --github` shows the
result; the poller hands the step back to the PM once every one has cleared.

A release ref is matched with shell-glob rules (`fnmatch`, case-sensitive) against the tag
of each published release, then against the repo's git tags, with or without a leading
`v`: `acme/generator@0.32.*` matches a release tagged `v0.32.0` and a tag `0.32.1`. Drafts
and prereleases do not count, and neither does a tag with a prerelease suffix (`0.32.0-rc1`)
unless the pattern itself has a `-`.

Nothing here writes. A `gh` failure raises `BlockerError`; `evaluate` turns it into an
`error` result, so a caller can tell "still open" from "not known".
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import json
import re
import subprocess
from collections.abc import Callable, Iterable

OPEN = "open"
CLEARED = "cleared"
ERROR = "error"
UNCHECKED = "unchecked"

_ISSUE_REF = re.compile(r"^(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(?P<number>[1-9][0-9]*)$")
_RELEASE_REF = re.compile(r"^(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@(?P<pattern>\S+)$")
_GLOB_CHARS = "*?["

Gh = Callable[[list[str]], str]


class BlockerError(RuntimeError):
    """A blocker could not be evaluated (bad ref, `gh` failed, unreadable answer)."""


def gh(args: list[str]) -> str:
    """stdout of `gh <args>`; BlockerError when it cannot run or exits non-zero."""
    try:
        proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    except OSError as exc:
        raise BlockerError(f"gh not runnable: {exc}") from exc
    if proc.returncode != 0:
        raise BlockerError(f"gh {' '.join(args)} failed: {proc.stderr.strip() or proc.returncode}")
    return proc.stdout


def _json(text: str, what: str) -> object:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise BlockerError(f"{what}: unreadable gh output: {exc}") from exc


def _json_lines(text: str, what: str) -> list:
    return [_json(line, what) for line in text.splitlines() if line.strip()]


# --------------------------------------------------------------------------- #
# matching a release pattern
# --------------------------------------------------------------------------- #


def _is_prerelease_name(name: str) -> bool:
    return "-" in name.lstrip("vV")


def release_matches(pattern: str, tag: str) -> bool:
    """Whether *tag* satisfies the release *pattern* (see the module notes)."""
    if _is_prerelease_name(tag) and "-" not in pattern:
        return False
    candidates = {tag}
    if tag[:1] in ("v", "V") and tag[1:2].isdigit():
        candidates.add(tag[1:])
    return any(fnmatch.fnmatchcase(c, pattern) for c in candidates)


def _tag_prefixes(pattern: str) -> list[str]:
    """Literal prefixes to ask GitHub for tags starting with: the pattern up to its first glob
    character, and the same with a leading `v` (tags are commonly `v1.2.3`)."""
    cut = min((pattern.index(c) for c in _GLOB_CHARS if c in pattern), default=len(pattern))
    prefix = pattern[:cut]
    out = [prefix]
    if not prefix.lower().startswith("v"):
        out.append("v" + prefix)
    return out


# --------------------------------------------------------------------------- #
# evaluating one blocker
# --------------------------------------------------------------------------- #


def _issue_ref(ref: str) -> tuple[str, str]:
    m = _ISSUE_REF.match(ref or "")
    if not m:
        raise BlockerError(f"{ref!r} is not owner/repo#N")
    return m.group("repo"), m.group("number")


def _check_issue(blocker: dict, run: Gh) -> tuple[str, str | None]:
    repo, number = _issue_ref(blocker["ref"])
    data = _json(run(["issue", "view", number, "--repo", repo, "--json", "state,closedAt"]),
                 blocker["ref"])
    state = str((data or {}).get("state", "")).upper()
    if state == "CLOSED":
        return CLEARED, f"closed {data.get('closedAt') or ''}".strip()
    return OPEN, f"issue {state.lower() or 'state unknown'}"


def _check_pr(blocker: dict, run: Gh) -> tuple[str, str | None]:
    repo, number = _issue_ref(blocker["ref"])
    data = _json(run(["pr", "view", number, "--repo", repo, "--json", "state,mergedAt,closedAt"]),
                 blocker["ref"])
    state = str((data or {}).get("state", "")).upper()
    if state == "MERGED":
        return CLEARED, f"merged {data.get('mergedAt') or ''}".strip()
    if state == "CLOSED":
        if blocker.get("until") == "closed":
            return CLEARED, f"closed {data.get('closedAt') or ''}".strip()
        return OPEN, "closed without merging: it will not merge as it stands"
    return OPEN, f"pull request {state.lower() or 'state unknown'}"


def _check_release(blocker: dict, run: Gh) -> tuple[str, str | None]:
    m = _RELEASE_REF.match(blocker.get("ref") or "")
    if not m:
        raise BlockerError(f"{blocker.get('ref')!r} is not owner/repo@<version or glob>")
    repo, pattern = m.group("repo"), m.group("pattern")
    releases = _json_lines(run([
        "api", "--paginate", f"repos/{repo}/releases",
        "--jq", ".[] | {tag_name, draft, prerelease, published_at}",
    ]), blocker["ref"])
    for rel in releases:
        tag = str(rel.get("tag_name") or "")
        if rel.get("draft") or (rel.get("prerelease") and "-" not in pattern):
            continue
        if tag and release_matches(pattern, tag):
            return CLEARED, f"release {tag} published {rel.get('published_at') or ''}".strip()
    for prefix in _tag_prefixes(pattern):
        refs = _json_lines(run([
            "api", "--paginate", f"repos/{repo}/git/matching-refs/tags/{prefix}",
            "--jq", ".[].ref | @json",
        ]), blocker["ref"])
        for ref in refs:
            tag = str(ref).removeprefix("refs/tags/")
            if release_matches(pattern, tag):
                return CLEARED, f"tag {tag}"
    return OPEN, f"no published release or tag matches {pattern}"


_CHECKS = {"issue": _check_issue, "pr": _check_pr, "release": _check_release}


def check(blocker: dict, run: Gh = gh) -> tuple[str, str | None]:
    """(`open` | `cleared`, detail) for one blocker. Raises BlockerError when it cannot tell."""
    fn = _CHECKS.get(blocker.get("kind"))
    if fn is None:
        raise BlockerError(f"unknown kind {blocker.get('kind')!r}")
    return fn(blocker, run)


def declared(blocker: dict) -> dict:
    """The JSON-contract view of a blocker before evaluation (`status: unchecked`)."""
    return {"ref": blocker.get("ref"), "kind": blocker.get("kind"), "until": blocker.get("until"),
            "note": blocker.get("note"), "feature": blocker.get("feature"),
            "status": UNCHECKED, "detail": None}


def evaluate(blockers: Iterable[dict], run: Gh = gh) -> list[dict]:
    """Each blocker with `status` (`open`, `cleared` or `error`) and `detail`. Never raises
    for a blocker that cannot be evaluated: its status is `error` and `detail` says why."""
    out = []
    for blocker in blockers:
        view = declared(blocker)
        try:
            view["status"], view["detail"] = check(blocker, run)
        except BlockerError as exc:
            view["status"], view["detail"] = ERROR, str(exc)
        out.append(view)
    return out


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def describe(blocker: dict) -> str:
    """`acme/gen#4 (issue until closed)` — one line for a human."""
    return f"{blocker.get('ref')} ({blocker.get('kind')} until {blocker.get('until')})"
