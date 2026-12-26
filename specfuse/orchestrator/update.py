# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""`specfuse pm update`: one command for a PM status change (#210).

A visible status change on an initiative used to touch four files by hand, each in its own
pull request: the registry's `next_step`, the plan's progress log, the decision log and its
rendered page. This command writes all of them and makes one commit:

    specfuse pm update --initiative INIT-2026-0040 --summary "Arm F03 gate 2" --owner pm-agent \\
        [--owner-repo OWNER/REPO] [--blocking-on TEXT] [--progress LINE] [--decision PATH ...] \\
        [--state-root PATH] [--no-commit] [--dry-run]

1. `next_step` in `features/<INIT>.md`: `summary`, `owner`, `owner_repo` (kept or set when the
   owner is repo-scoped, removed otherwise), `blocking_on` (removed when not given) and
   `updated` (today, UTC). The block is edited as text: the rest of the frontmatter, its
   comments and key order, the body, and every other key inside `next_step` (`needs_human`
   and any key this command does not know) are left byte for byte.
2. `--progress`: one line, `- YYYY-MM-DD: LINE`, appended to the last `## Progress…` section
   of `features/<INIT>-plan.md` (`## Progress log` is added at the end when there is none).
3. `--decision`: each file is copied into `features/<INIT>-decisions/` unless it is already
   there; then `specfuse pm decisions check` runs on the log.
4. The decision page `features/<INIT>-decisions.html` is rendered in place.
5. The registry frontmatter is validated (`validate_frontmatter`).
6. One commit, `chore(<INIT>): <summary>`, of exactly the files written (and of the given
   decision files already in the log), unless --no-commit.

Every check runs on the new content before anything is written: when one fails, nothing is.
Exit codes: 0 done (or, with --dry-run, would be done); 1 a check failed, or the commit did;
2 usage error (no state root, no registry, no plan, no decision log).
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import difflib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

from specfuse.orchestrator import decisions, paths, validate_frontmatter

_PROG = "specfuse pm update"
_FM = re.compile(r"\A(---\n)(.*?\n)(---(?:\n|\Z))", re.DOTALL)
_TOP_KEY = re.compile(r"^([A-Za-z_][\w-]*)\s*:")
_NEXT_STEP = re.compile(r"^next_step\s*:\s*(#.*)?$")
_PROGRESS = re.compile(r"^## Progress\b")
# The keys this command writes, in the order a new block lists them.
MANAGED = ("summary", "owner", "owner_repo", "blocking_on", "updated")
REPO_SCOPED_OWNERS = ("component-loop", "qa-agent")
PROGRESS_HEADING = "## Progress log"


class UpdateError(Exception):
    """A problem with the inputs or the files; nothing has been written."""


def _today() -> str:
    return dt.datetime.now(dt.timezone.utc).date().isoformat()


def owners() -> list[str]:
    """`next_step.owner`'s enum, read from the shipped feature-frontmatter schema."""
    schema = json.loads(paths.substrate("schemas", "feature-frontmatter.schema.json").read_text())
    return list(schema["properties"]["next_step"]["properties"]["owner"]["enum"])


# --------------------------------------------------------------------------- #
# next_step, edited as text
# --------------------------------------------------------------------------- #


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _chunks(lines: list[str], indent: int) -> list[tuple[str | None, list[str]]]:
    """Split a block's child lines into (key, lines): a chunk starts at a `key:` line at the
    child indent and runs to the next one; lines before the first key form a keyless chunk."""
    out: list[tuple[str | None, list[str]]] = []
    for line in lines:
        m = _TOP_KEY.match(line[indent:]) if line.strip() and _indent(line) == indent else None
        if m:
            out.append((m.group(1), [line]))
        elif out:
            out[-1][1].append(line)
        else:
            out.append((None, [line]))
    return out


def _trailer(lines: list[str], indent: int) -> list[str]:
    """The blank and comment lines that end a chunk, kept when the chunk's value is replaced."""
    kept: list[str] = []
    for line in reversed(lines[1:]):
        if not line.strip() or (line.lstrip().startswith("#") and _indent(line) <= indent):
            kept.insert(0, line)
        else:
            break
    return kept


_PLAIN = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*(/[A-Za-z0-9_.-]+)?$")
_YAML_WORDS = {"y", "n", "yes", "no", "on", "off", "true", "false", "null"}


def _scalar(value: str, key: str = "") -> str:
    """`owner` and `owner_repo` stay plain, as registries write them; everything else is
    double-quoted (a JSON string is a valid YAML double-quoted scalar), so `updated` stays a
    string and prose needs no escaping rules of its own."""
    if key in ("owner", "owner_repo") and _PLAIN.match(value) and value.lower() not in _YAML_WORDS:
        return value
    return json.dumps(value, ensure_ascii=False)


def set_next_step(text: str, values: dict[str, str | None]) -> str:
    """`text` (a registry file) with `next_step`'s keys in `values` set, or removed where the
    value is None. Nothing else in the file changes."""
    m = _FM.match(text)
    if not m:
        raise UpdateError("no YAML frontmatter (the file must start with a `---` line)")
    lines = m.group(2).splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if _NEXT_STEP.match(line)), None)
    if start is None:
        if any(line.startswith("next_step:") for line in lines):
            raise UpdateError("next_step is written inline (flow style); write it as a block first")
        state = next((i for i, line in enumerate(lines) if line.startswith("state:")), len(lines) - 1)
        block = ["next_step:\n"] + [f"  {k}: {_scalar(values[k], k)}\n" for k in MANAGED
                                    if values.get(k) is not None]
        lines[state + 1:state + 1] = block
        return m.group(1) + "".join(lines) + m.group(3) + text[m.end():]
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end][0] in " \t"):
        end += 1
    children = lines[start + 1:end]
    keyed = [line for line in children if line.strip() and not line.lstrip().startswith("#")]
    indent = _indent(keyed[0]) if keyed else 2
    if any("\t" in line[:_indent(line) + 1] for line in keyed):
        raise UpdateError("next_step is indented with tabs; YAML does not allow them")
    chunks = _chunks(children, indent)
    for key in MANAGED:
        value = values.get(key, ...)
        if value is ...:
            continue
        pos = next((i for i, (k, _) in enumerate(chunks) if k == key), None)
        if value is None:
            if pos is not None:
                trailer = _trailer(chunks[pos][1], indent)
                if trailer and pos > 0:
                    chunks[pos - 1][1].extend(trailer)
                del chunks[pos]
            continue
        line = f"{' ' * indent}{key}: {_scalar(value, key)}\n"
        if pos is not None:
            chunks[pos] = (key, [line] + _trailer(chunks[pos][1], indent))
            continue
        before = MANAGED[:MANAGED.index(key)]
        anchors = [i for i, (k, _) in enumerate(chunks) if k in before]
        at = anchors[-1] + 1 if anchors else (1 if chunks and chunks[0][0] is None else 0)
        chunks.insert(at, (key, [line]))
    body = [line for _, chunk in chunks for line in chunk]
    if body and not body[-1].endswith("\n"):
        body[-1] += "\n"
    lines[start + 1:end] = body
    return m.group(1) + "".join(lines) + m.group(3) + text[m.end():]


def _frontmatter(text: str) -> dict:
    m = _FM.match(text)
    if not m:
        raise UpdateError("no YAML frontmatter")
    try:
        data = yaml.safe_load(m.group(2))
    except yaml.YAMLError as exc:
        raise UpdateError(f"frontmatter is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise UpdateError("frontmatter is not a mapping")
    return data


def _verify_edit(old: str, new: str, values: dict[str, str | None]) -> None:
    """The edit changed exactly the `next_step` keys it was asked to, and the body not at all."""
    before, after = _frontmatter(old), _frontmatter(new)
    expected = copy.deepcopy(before)
    step = expected.get("next_step") if isinstance(expected.get("next_step"), dict) else {}
    for key, value in values.items():
        if value is None:
            step.pop(key, None)
        else:
            step[key] = value
    expected["next_step"] = step
    if after != expected or old[_FM.match(old).end():] != new[_FM.match(new).end():]:
        raise UpdateError("the next_step edit would change more than next_step; edit the registry by hand")


# --------------------------------------------------------------------------- #
# the plan's progress log
# --------------------------------------------------------------------------- #


def append_progress(text: str, line: str, today: str) -> str:
    """`text` (a plan file) with `- <today>: <line>` at the end of its last `## Progress…`
    section, or under a new `## Progress log` at the end of the file. Headings inside fenced
    code blocks do not count."""
    entry = f"- {today}: {line.strip()}\n"
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    fence = False
    headings: list[int] = []
    progress = None
    for i, raw in enumerate(lines):
        if raw.lstrip().startswith("```"):
            fence = not fence
        elif not fence and raw.startswith("## "):
            headings.append(i)
            if _PROGRESS.match(raw):
                progress = i
    if progress is None:
        sep = [] if not lines or lines[-1] == "\n" else ["\n"]
        return "".join(lines + sep + [f"{PROGRESS_HEADING}\n", "\n", entry])
    end = next((h for h in headings if h > progress), len(lines))
    k = end
    while k > progress + 1 and not lines[k - 1].strip():
        k -= 1
    lines[k:k] = ["\n", entry] if k == progress + 1 else [entry]
    return "".join(lines)


# --------------------------------------------------------------------------- #
# the command
# --------------------------------------------------------------------------- #


def _diff(rel: str, old: str, new: str) -> str:
    return "".join(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                        f"a/{rel}", f"b/{rel}"))


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def commit_message(initiative: str, summary: str, progress: str | None, added: list[str]) -> tuple[str, str]:
    """(subject, body). The subject is `chore(<INIT>): <summary>`, cut at a word near 100
    characters; the body carries the full summary when it was cut, the progress line and the
    decisions added."""
    head = f"chore({initiative}): "
    one_line = " ".join(summary.split())
    subject = head + one_line
    body: list[str] = []
    if len(subject) > 100:
        cut = one_line[:100 - len(head) - 3].rsplit(" ", 1)[0]
        subject = f"{head}{cut}..."
        body.append(one_line)
    if progress:
        body.append(f"Progress: {progress.strip()}")
    if added:
        body.append(f"Decisions: {', '.join(added)}")
    return subject, "\n\n".join(body)


def run(state_root: Path, initiative: str, *, summary: str, owner: str, owner_repo: str | None = None,
        blocking_on: str | None = None, progress: str | None = None, decision_files: list[Path] = (),
        commit: bool = True, dry_run: bool = False, out=None) -> int:
    out = out or sys.stdout
    rel_registry = f"features/{initiative}.md"
    registry = state_root / rel_registry
    if not registry.is_file():
        raise UpdateError(f"no registry {rel_registry}", 2)
    old_registry = registry.read_text(encoding="utf-8")
    current = _frontmatter(old_registry).get("next_step")
    current = current if isinstance(current, dict) else {}

    if owner in REPO_SCOPED_OWNERS:
        owner_repo = owner_repo or current.get("owner_repo")
        if not owner_repo:
            raise UpdateError(f"owner {owner} acts in one repo: pass --owner-repo OWNER/REPO", 2)
    elif owner_repo:
        raise UpdateError(f"--owner-repo is only for a repo-scoped owner ({', '.join(REPO_SCOPED_OWNERS)})", 2)
    values = {"summary": summary, "owner": owner, "owner_repo": owner_repo,
              "blocking_on": blocking_on or None, "updated": _today()}
    new_registry = set_next_step(old_registry, values)
    _verify_edit(old_registry, new_registry, values)

    errors: list[str] = []
    validator = validate_frontmatter.load_validator()
    frontmatter = _frontmatter(new_registry)
    errors += validate_frontmatter.errors_for(validator, frontmatter, rel_registry)
    member_errors, warnings = validate_frontmatter.membership_findings(frontmatter, rel_registry, state_root)
    errors += member_errors
    warnings += validate_frontmatter.needs_human_findings(frontmatter, rel_registry)

    writes: dict[str, str | bytes] = {rel_registry: new_registry}
    diffs = [_diff(rel_registry, old_registry, new_registry)]

    if progress is not None:
        if "\n" in progress.strip() or not progress.strip():
            raise UpdateError("--progress takes one non-empty line", 2)
        rel_plan = f"features/{initiative}-plan.md"
        plan = state_root / rel_plan
        if not plan.is_file():
            raise UpdateError(f"no plan {rel_plan} for --progress", 2)
        old_plan = plan.read_text(encoding="utf-8")
        writes[rel_plan] = append_progress(old_plan, progress, _today())
        diffs.append(_diff(rel_plan, old_plan, writes[rel_plan]))

    folder = decisions.decision_dir(state_root, initiative)
    rel_folder = folder.relative_to(state_root).as_posix()
    added: list[str] = []
    in_log: list[str] = []  # decision files given that are already in the log: committed as they are
    if decision_files and not folder.is_dir():
        raise UpdateError(f"no decision log {rel_folder}/: start it with "
                          f"`specfuse pm decisions init --initiative {initiative}`", 2)
    for src in decision_files:
        src = Path(src)
        if not src.is_file():
            raise UpdateError(f"no decision file {src}", 2)
        if src.resolve().parent == folder.resolve():
            in_log.append(f"{rel_folder}/{src.name}")
            added.append(src.stem)
            continue
        target = folder / src.name
        data = src.read_bytes()
        if target.is_file():
            if target.read_bytes() != data:
                errors.append(f"{rel_folder}/{src.name} is already in the log with other content; give "
                              f"the new decision `specfuse pm decisions next-id --initiative {initiative}`")
            continue
        writes[f"{rel_folder}/{src.name}"] = data
        added.append(src.stem)

    page_rel = decisions.page_path(state_root, initiative).relative_to(state_root).as_posix()
    if folder.is_dir():
        with tempfile.TemporaryDirectory(prefix="specfuse-update-") as tmp:
            stage = Path(tmp)
            shutil.copytree(folder, stage / rel_folder)
            for rel, content in writes.items():
                (stage / rel).parent.mkdir(parents=True, exist_ok=True)
                (stage / rel).write_bytes(content if isinstance(content, bytes) else content.encode())
            _, findings, log_warnings = decisions.check_all(stage, initiative)
            errors += [f"{f['file']}: {f['message']}" for f in findings]
            warnings += [f"{w['file']}: {w['message']}" for w in log_warnings]
            existing = state_root / page_rel
            if decisions.has_decisions(stage / rel_folder) or existing.is_file():
                fresh = decisions.render(stage, initiative, origin_from=state_root)
                if not existing.is_file() or existing.read_text(encoding="utf-8") != fresh:
                    writes[page_rel] = fresh

    for w in warnings:
        sys.stderr.write(f"warning: {w}\n")
    if errors:
        for e in errors:
            sys.stderr.write(f"{e}\n")
        sys.stderr.write(f"\n{len(errors)} problem(s); nothing written.\n")
        return 1

    subject, body = commit_message(initiative, summary, progress, added)
    if commit and not dry_run and _git(state_root, "rev-parse", "--is-inside-work-tree").returncode != 0:
        raise UpdateError(f"{state_root} is not in a git work tree; pass --no-commit", 2)

    if dry_run:
        for d in diffs:
            out.write(d)
        for rel in writes:
            if rel.startswith(rel_folder + "/"):
                out.write(f"would add {rel}\n")
        if page_rel in writes:
            out.write(f"would render {page_rel}\n")
        if commit:
            out.write(f"would commit: {subject}\n")
        out.write("dry run: nothing written\n")
        return 0

    for rel, content in writes.items():
        target = state_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        out.write(f"wrote {rel}\n")
    if not commit:
        return 0
    rels = list(writes) + [rel for rel in in_log if rel not in writes]
    added_ = _git(state_root, "add", "--", *rels)
    message = ["-m", subject] + (["-m", body] if body else [])
    done = added_ if added_.returncode != 0 else _git(state_root, "commit", "--quiet", *message, "--", *rels)
    if done.returncode != 0:
        sys.stderr.write(f"error: the files are written but the commit failed: {done.stderr.strip()}\n")
        return 1
    sha = _git(state_root, "rev-parse", "--short", "HEAD").stdout.strip()
    out.write(f"committed {sha} {subject}\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog=_PROG,
        description="One PM status change: rewrite the registry's next_step, append to the plan's "
                    "progress log, add decisions and render their page, validate, and commit once.",
    )
    ap.add_argument("--initiative", metavar="ID", required=True, help="INIT-YYYY-NNNN")
    ap.add_argument("--summary", required=True, help="next_step.summary: the next concrete action")
    ap.add_argument("--owner", required=True, choices=owners(), help="next_step.owner")
    ap.add_argument("--owner-repo", metavar="OWNER/REPO",
                    help="next_step.owner_repo, for component-loop and qa-agent (default: the current one)")
    ap.add_argument("--blocking-on", metavar="TEXT",
                    help="next_step.blocking_on; without it, any current blocking_on is removed")
    ap.add_argument("--progress", metavar="LINE", help="one line for the plan's progress log")
    ap.add_argument("--decision", metavar="PATH", action="append", default=[], type=Path,
                    help="a decision file to add to the log (repeatable); one already there is just checked")
    ap.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    ap.add_argument("--no-commit", action="store_true", help="write the files, do not commit")
    ap.add_argument("--dry-run", action="store_true", help="print what would change; write nothing")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"INIT-\d{4}-\d{4}", args.initiative):
        sys.stderr.write(f"error: {args.initiative!r} is not an initiative id (INIT-YYYY-NNNN)\n")
        return 2
    try:
        state_root = paths.state_root(args.state_root)
        return run(state_root, args.initiative, summary=args.summary, owner=args.owner,
                   owner_repo=args.owner_repo, blocking_on=args.blocking_on, progress=args.progress,
                   decision_files=args.decision, commit=not args.no_commit, dry_run=args.dry_run)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    except UpdateError as exc:
        code = exc.args[1] if len(exc.args) > 1 else 1
        sys.stderr.write(f"error: {exc.args[0]}; nothing written\n")
        return code


if __name__ == "__main__":
    sys.exit(main())
