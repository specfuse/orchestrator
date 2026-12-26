"""Validate what a change adds to an orchestration repo (#191).

    specfuse pm validate-changes --base REF [--head REF] [--repo DIR]
    python -m specfuse.orchestrator.validate_changes --base REF [--head REF] [--repo DIR]

Compares `--head` (default `HEAD`) with its merge base with `--base`, the way a pull
request does, and checks three things:

- every line the change adds to an event log, `events/<ID>.jsonl`, against
  `event.schema.json` and the per-type payload schemas (`validate_event.validate_line`).
  Lines already in the log at the base are not read, so history that predates the
  check never fails it;
- the frontmatter of every registry file the change adds or modifies,
  `features/<ID>.md` with `<ID>` an initiative or feature ID, against
  `feature-frontmatter.schema.json` and the project's tracks and themes
  (`validate_frontmatter`). Companions such as `INIT-2026-0001-plan.md` are not
  registries and are skipped, as `status.registries()` skips them;
- the decision log of every initiative whose log the change touches,
  `features/<INIT>-decisions/` or its page `features/<INIT>-decisions.html` (#210):
  `specfuse pm decisions check` on the whole log, and the committed page against a fresh
  render (`specfuse pm decisions render --check`), so an invalid decision or a stale page
  fails the pull request. Logs the change does not touch are not read.

Event lines, registry content and touched decision logs are read from git at `--head`; the declared tracks and
themes (`project/tracks.yml`, `project/themes.yml`) from the working tree. The orchestration
repo's `specfuse-validate` workflow (`shared/ci/orchestration/`) runs this on every pull
request with `--base HEAD^1` on GitHub's merge commit.

Paths are relative to `--repo`, which may be a subdirectory of its git repository.

Exit codes: 0 everything validated; 1 at least one error (on stderr, and as GitHub
annotations when run in Actions); 2 setup error (not a git repo, unknown ref).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from specfuse.orchestrator import decisions, validate_event, validate_frontmatter
from specfuse.orchestrator.ids import ROOT_ID

_PROG = "specfuse pm validate-changes"

EVENT_LOG = re.compile(r"events/[^/]+\.jsonl")
REGISTRY = re.compile(rf"features/{ROOT_ID}\.md")
DECISION_PATH = re.compile(r"features/(INIT-\d{4}-\d{4})-decisions(?:/.+|\.html)")

_HUNK = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


class GitError(RuntimeError):
    pass


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotePath=false", *args],
        capture_output=True, text=True, encoding="utf-8",
    )
    if result.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def added_lines(diff: str) -> dict[str, list[tuple[int, str]]]:
    """{path: [(line number in the new file, text)]} for every `+` line of a unified diff.

    Expects `git diff` output with `a/` / `b/` prefixes. A deleted file contributes
    nothing. Split on `\\n` only: a JSON string may hold U+2028, which `splitlines` breaks.
    """
    out: dict[str, list[tuple[int, str]]] = {}
    current: str | None = None
    in_header = False
    lineno = 0
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            current, in_header = None, True
        elif in_header:
            if line.startswith("+++ "):
                target = line[4:]
                current = None if target == "/dev/null" else target.removeprefix("b/")
            elif line.startswith("@@"):
                in_header = False
                lineno = int(_HUNK.match(line).group(1))
        elif line.startswith("@@"):
            lineno = int(_HUNK.match(line).group(1))
        elif line.startswith("+"):
            if current is not None:
                out.setdefault(current, []).append((lineno, line[1:]))
            lineno += 1
        elif line.startswith(" "):
            lineno += 1
    return out


def added_event_lines(repo: Path, base: str, head: str) -> dict[str, list[tuple[int, str]]]:
    """The lines `head` adds to `events/*.jsonl` since its merge base with `base`."""
    diff = _git(repo, "diff", "--unified=0", "--no-color", "--no-ext-diff", "--no-textconv",
                "-M", "--relative", "--src-prefix=a/", "--dst-prefix=b/", f"{base}...{head}", "--", "events")
    return {path: lines for path, lines in added_lines(diff).items() if EVENT_LOG.fullmatch(path)}


def changed_registries(repo: Path, base: str, head: str) -> list[str]:
    """Registry files (`features/<ID>.md`) `head` adds or modifies since its merge base with `base`."""
    names = _git(repo, "diff", "--name-only", "--relative", "--diff-filter=d", "-M", "--no-ext-diff",
                 f"{base}...{head}", "--", "features")
    return [p for p in names.splitlines() if REGISTRY.fullmatch(p)]


def changed_decision_logs(repo: Path, base: str, head: str) -> list[str]:
    """Initiatives whose decision log or page `head` adds, modifies or deletes since its merge
    base with `base`."""
    names = _git(repo, "diff", "--name-only", "--relative", "--no-renames", "--no-ext-diff",
                 f"{base}...{head}", "--", "features")
    return sorted({m.group(1) for p in names.splitlines() if (m := DECISION_PATH.fullmatch(p))})


def _materialize_log(repo: Path, head: str, initiative: str, dest: Path) -> None:
    """Write the initiative's registry, decision files and page as they are at `head` under
    `dest`, laid out like a state root."""
    listed = _git(repo, "ls-tree", "-r", "--name-only", head, "--", f"features/{initiative}.md",
                  f"features/{initiative}-decisions.html", f"features/{initiative}-decisions/")
    (dest / "features").mkdir(parents=True, exist_ok=True)
    for rel in filter(None, listed.splitlines()):
        result = subprocess.run(["git", "-C", str(repo), "show", f"{head}:./{rel}"], capture_output=True)
        if result.returncode != 0:
            raise GitError(f"git show {head}:./{rel}: {result.stderr.decode(errors='replace').strip()}")
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        (dest / rel).write_bytes(result.stdout)


def decision_log_errors(repo: Path, head: str, initiatives: list[str],
                        warnings: list[str] | None = None) -> list[tuple[str, int, str]]:
    """`decisions check` and `render --check` for each initiative's log as it is at `head`.
    The check's warnings (a decision without `answer_ref`) go to *warnings* when given."""
    errors: list[tuple[str, int, str]] = []
    review = decisions.review_repo(repo)
    with tempfile.TemporaryDirectory(prefix="specfuse-decisions-") as tmp:
        for initiative in initiatives:
            root = Path(tmp) / initiative
            _materialize_log(repo, head, initiative, root)
            _, findings, log_warnings = decisions.check_all(root, initiative)
            errors += [(f["file"], 0, f"{f['file']}: {f['message']}") for f in findings]
            if warnings is not None:
                warnings += [f"{w['file']}: {w['message']}" for w in log_warnings]
            problem = decisions.check_page(root, initiative, review, origin_from=repo)
            if problem:
                errors.append((f"features/{initiative}-decisions.html", 0, problem))
    return errors


def check(repo: Path, base: str, head: str = "HEAD") -> tuple[list[tuple[str, int, str]], list[str], dict]:
    """(errors as (path, line, message), warnings, counts) for the change `base...head`.

    `line` is 0 when an error is about a whole file.
    """
    errors: list[tuple[str, int, str]] = []
    warnings: list[str] = []
    events = added_event_lines(repo, base, head)
    registries = changed_registries(repo, base, head)
    logs = changed_decision_logs(repo, base, head)

    checked_lines = 0
    if events:
        validator = validate_event.load_validator()
        for path, lines in sorted(events.items()):
            for lineno, raw in lines:
                if not raw.strip():
                    continue
                checked_lines += 1
                for msg in validate_event.validate_line(validator, path, lineno, raw.strip()):
                    errors.append((path, lineno, msg))

    if registries:
        validator = validate_frontmatter.load_validator()
        for path in registries:
            content = _git(repo, "show", f"{head}:./{path}")
            try:
                frontmatter = validate_frontmatter.extract_frontmatter(content, path)
            except SystemExit:  # extract_frontmatter has already said why on stderr
                errors.append((path, 0, f"{path}: no readable YAML frontmatter (see above)"))
                continue
            errors += [(path, 0, m) for m in validate_frontmatter.errors_for(validator, frontmatter, path)]
            member_errors, member_warnings = validate_frontmatter.membership_findings(
                frontmatter, path, repo)
            errors += [(path, 0, m) for m in member_errors]
            warnings += member_warnings + validate_frontmatter.needs_human_findings(frontmatter, path)

    if logs:
        errors += decision_log_errors(repo, head, logs, warnings)

    counts = {"event_lines": checked_lines, "event_logs": len(events), "registries": len(registries),
              "decision_logs": len(logs)}
    return errors, warnings, counts


def _annotation(level: str, path: str, line: int, message: str) -> str:
    where = f"file={path},line={line}" if line else f"file={path}"
    message = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::{level} {where}::{message}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=_PROG,
        description="Validate the event lines a change appends to events/*.jsonl, the "
                    "frontmatter of the registry files it adds or modifies, and the decision "
                    "logs it touches (each log checked, its committed page compared with a "
                    "fresh render). Lines already on the base are not checked.",
    )
    parser.add_argument("--base", required=True,
                        help="the branch or commit the change is compared with (its merge base)")
    parser.add_argument("--head", default="HEAD", help="the change's tip (default: HEAD)")
    parser.add_argument("--repo", type=Path, default=Path("."),
                        help="the orchestration repo (default: the current directory)")
    args = parser.parse_args(argv)

    try:
        errors, warnings, counts = check(args.repo, args.base, args.head)
    except GitError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2

    in_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    for warning in warnings:
        sys.stderr.write(f"warning: {warning}\n")
    for path, line, message in errors:
        sys.stderr.write(message + "\n")
        if in_actions:
            print(_annotation("error", path, line, message))

    summary = (f"{counts['event_lines']} added event line(s) in {counts['event_logs']} log(s), "
               f"{counts['registries']} registry file(s), {counts['decision_logs']} decision log(s)")
    if errors:
        sys.stderr.write(f"\n{len(errors)} validation error(s) across {summary}.\n")
        return 1
    print(f"ok: {summary} validated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
