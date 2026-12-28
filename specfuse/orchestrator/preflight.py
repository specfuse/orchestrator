#
# Copyright 2026 Specfuse contributors.
#
"""`specfuse pm preflight`: the project's checks, run before a feature that needs a host (#224).

A QA run was dispatched three times; the first two tested nothing (an expired local HTTPS
development certificate, then a stale password typed by hand), and each still cost a full
agent session. Whether the host is up, the certificate valid and the test users able to sign
in can be checked by a command in seconds, before anything is started.

The orchestration repo declares named checks in `project/preflight.yml` (seeded by
`specfuse pm init` / `upgrade` from `shared/templates/preflight.yml`):

    checks:
      dev-cert:
        description: The local HTTPS development certificate is valid for another day.
        command: "openssl x509 -checkend 86400 -noout -in certs/dev.pem"
        expected_exit: 0          # optional, default 0
        timeout_seconds: 30       # optional, default 60, at most 900

and a registry graph entry names the ones it needs:

    feature_graph:
      - id: F05
        type: qa_execution
        ...
        preflight: [dev-cert, test-users]

**Where it runs.** `specfuse runner` (before it runs an implementation feature's loop) and the
QA dispatcher (before it claims a QA issue and starts a session) run the feature's checks.
Every check runs, so one pass names everything that is wrong. When one fails the feature is
**not started** and the outcome is "could not run": the runner gives it the pass status
`could_not_run`, the QA dispatcher leaves the issue `state:ready`, both print the check's name
and output, and a record is written under `.specfuse-run/could-not-run/` (runtime state, never
committed; removed when the checks next pass). No loop attempt is made, no work unit is
blocked, and no `qa_execution_failed` is emitted: nothing was tested, so nothing failed.

**How a check runs.** `sh -c <command>`, from the orchestration repo's root, with the caller's
environment, standard input closed. It passes when its exit code equals `expected_exit`. A
check that cannot start, runs past its timeout, or is not declared in the file has failed.
Unlike a resource's `check` command (`resources.py`), a preflight check that cannot give an
answer **does** stop the dispatch: its whole purpose is to keep a session from starting
against an environment nobody confirmed.

**Remedies (#253).** A check may name one command that fixes what it finds, run once when the
check fails, after which the check runs again:

      db-migrated:
        command: "scripts/db-at-latest-migration.sh"
        remedy: "scripts/db-migrate-all.sh"
        remedy_timeout_seconds: 600   # optional, default 300, at most 900

Only the re-check decides: a remedy that exits 0 but leaves the check failing is a failed
check, and so is one that fails, cannot start or times out (the check is then not re-run).
The drivers (`specfuse runner`, the QA dispatcher) apply remedies; `specfuse pm preflight`
applies them only with `--remedy`. Each remedy's output is printed with the check's, and the
remedies a driver applied are kept in `.specfuse-run/remedied/<INIT>-<FNN>.json` (the latest
dispatch's; runtime state, never committed). A dry run runs neither.

**Secrets.** The command's output (standard output and error together, the last part of it)
is printed and kept in the "could not run" record. Environment values are never printed by
this module; a check must not echo a secret either (no `set -x`, no `curl -v` with an
authorization header, no printing of a token it fetched).

Usage:
    specfuse pm preflight                                  # every declared check
    specfuse pm preflight --initiative INIT-2026-0035 --feature F05
    specfuse pm preflight --check dev-cert --check test-users --json
    specfuse pm preflight --list                           # the declared checks; runs nothing
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from specfuse.orchestrator import paths, resources, status

PREFLIGHT_FILE = Path("project") / "preflight.yml"
FIELD = "preflight"
RECORDS_DIR = resources.RUN_DIR / "could-not-run"
COULD_NOT_RUN = "could_not_run"
DEFAULT_TIMEOUT = 60.0
MAX_TIMEOUT = 900.0
DEFAULT_REMEDY_TIMEOUT = 300.0
REMEDIED_DIR = resources.RUN_DIR / "remedied"
# The tail of a check's output that is printed and recorded.
MAX_OUTPUT_CHARS = 4000

_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")


# --------------------------------------------------------------------------- #
# configuration
# --------------------------------------------------------------------------- #


def load_config(state_root: Path) -> tuple[dict[str, dict], list[str]]:
    """(`{name: {description, command, expected_exit, timeout}}`, problems) from
    `project/preflight.yml`. No file, or no `checks` key, declares nothing. A check with a
    problem is left out of the map and named in the problems."""
    path = state_root / PREFLIGHT_FILE
    if not path.is_file():
        return {}, []
    where = PREFLIGHT_FILE.as_posix()
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return {}, [f"{where}: not valid YAML: {str(exc).splitlines()[0]}"]
    entries = doc.get("checks") if isinstance(doc, dict) else None
    if not entries:
        return {}, []
    if not isinstance(entries, dict):
        return {}, [f"{where}: `checks` must be a map of name -> "
                    "{command, description?, expected_exit?, timeout_seconds?}"]
    out: dict[str, dict] = {}
    problems: list[str] = []
    for name, spec in entries.items():
        name = str(name)
        spec = spec if isinstance(spec, dict) else {}
        if not _NAME.match(name):
            problems.append(f"{where}: check name {name!r} must be kebab-case (a-z, 0-9, -)")
            continue
        command = spec.get("command")
        if not isinstance(command, str) or not command.strip():
            problems.append(f"{where}: {name}.command must be a shell command")
            continue
        expected = spec.get("expected_exit", 0)
        if isinstance(expected, bool) or not isinstance(expected, int) or not 0 <= expected <= 255:
            problems.append(f"{where}: {name}.expected_exit must be an exit code (0 to 255)")
            continue
        timeout = spec.get("timeout_seconds", DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            problems.append(f"{where}: {name}.timeout_seconds must be a positive number")
            continue
        remedy = spec.get("remedy")
        if remedy is not None and (not isinstance(remedy, str) or not remedy.strip()):
            problems.append(f"{where}: {name}.remedy must be a shell command")
            continue
        remedy_timeout = spec.get("remedy_timeout_seconds", DEFAULT_REMEDY_TIMEOUT)
        if isinstance(remedy_timeout, bool) or not isinstance(remedy_timeout, (int, float)) \
                or remedy_timeout <= 0:
            problems.append(f"{where}: {name}.remedy_timeout_seconds must be a positive number")
            continue
        description = spec.get("description")
        out[name] = {
            "description": str(description).strip() if description else None,
            "command": command,
            "expected_exit": expected,
            "timeout": min(float(timeout), MAX_TIMEOUT),
        }
        if remedy is not None:
            out[name]["remedy"] = remedy
            out[name]["remedy_timeout"] = min(float(remedy_timeout), MAX_TIMEOUT)
    return out, problems


def feature_checks(entry: dict) -> list[str]:
    """The check names a registry graph entry declares (`preflight: [...]`), each once, in
    declared order."""
    names = entry.get(FIELD) if isinstance(entry, dict) else None
    if not isinstance(names, list):
        return []
    return list(dict.fromkeys(str(n) for n in names if isinstance(n, str) and n))


# --------------------------------------------------------------------------- #
# running
# --------------------------------------------------------------------------- #


def _tail(text: str) -> tuple[str, bool]:
    text = text.strip()
    if len(text) <= MAX_OUTPUT_CHARS:
        return text, False
    cut = text[-MAX_OUTPUT_CHARS:]
    # Start at a line boundary when there is one.
    newline = cut.find("\n")
    if 0 <= newline < len(cut) - 1:
        cut = cut[newline + 1:]
    return cut, True


def run_check(name: str, spec: dict, state_root: Path) -> dict:
    """Run one declared check. `{name, description, ok, exit_code, expected_exit, seconds,
    output, output_truncated, error}`; `error` is set when it could not give an exit code."""
    result = {"name": name, "description": spec.get("description"), "ok": False, "exit_code": None,
              "expected_exit": spec.get("expected_exit", 0), "seconds": 0.0, "output": "",
              "output_truncated": False, "error": None}
    timeout = spec.get("timeout", DEFAULT_TIMEOUT)
    started = time.monotonic()
    try:
        # Its own session, so a timeout can stop what the shell started as well as the shell.
        proc = subprocess.Popen(["sh", "-c", spec["command"]], cwd=str(state_root),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors="replace",
                                start_new_session=True)
    except OSError as exc:
        result["error"] = f"could not start: {exc}"
        return result
    try:
        output, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError, AttributeError):
            os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(OSError):
            proc.kill()
        try:
            output, _ = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            output = ""
        result["error"] = f"timed out after {timeout:g}s"
    result["seconds"] = round(time.monotonic() - started, 2)
    result["output"], result["output_truncated"] = _tail(output or "")
    if result["error"] is None:
        result["exit_code"] = proc.returncode
        result["ok"] = proc.returncode == result["expected_exit"]
    return result


def run_with_remedy(name: str, spec: dict, state_root: Path) -> dict:
    """Run a check; when it fails and declares a `remedy`, run the remedy once and the check
    again. The result is the re-check's (the first run's when the remedy did not succeed),
    with `remedy`: `{ok, exit_code, seconds, output, output_truncated, error}` and
    `remedied`: whether the re-check passed. Only the re-check decides."""
    first = run_check(name, spec, state_root)
    if first["ok"] or not spec.get("remedy"):
        return first
    fix = run_check(name, {"command": spec["remedy"], "expected_exit": 0,
                           "timeout": spec.get("remedy_timeout", DEFAULT_REMEDY_TIMEOUT)},
                    state_root)
    remedy = {k: fix[k] for k in ("ok", "exit_code", "seconds", "output", "output_truncated",
                                  "error")}
    result = run_check(name, spec, state_root) if fix["ok"] else first
    return {**result, "remedy": remedy, "remedied": bool(fix["ok"] and result["ok"])}


def _why(result: dict) -> str:
    remedy = result.get("remedy")
    if remedy and not remedy["ok"]:
        failed = remedy["error"] or f"exited {remedy['exit_code']}"
        return f"{_check_why(result)}; its remedy failed ({failed})"
    if remedy:
        return f"{_check_why(result)} after its remedy"
    return _check_why(result)


def _check_why(result: dict) -> str:
    if result["error"]:
        return result["error"]
    return f"exited {result['exit_code']}, expected {result['expected_exit']}"


@dataclass
class Report:
    """The outcome of running a set of checks: `ok` only when every one passed."""

    results: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and all(r["ok"] for r in self.results)

    def failed(self) -> list[str]:
        return [r["name"] for r in self.results if not r["ok"]]

    def passed_line(self) -> str:
        return ", ".join(f"{r['name']} ok" + (" (remedied)" if r.get("remedied") else "")
                         for r in self.results)

    def remedied(self) -> list[str]:
        return [r["name"] for r in self.results if r.get("remedied")]

    def summary(self) -> str:
        """One line naming each failed check and why, without its output."""
        parts = [f"preflight check {r['name']} failed ({_why(r)})"
                 for r in self.results if not r["ok"]]
        return "; ".join([*parts, *self.problems])

    def message(self) -> str:
        """Each failed check, why, and its output."""
        lines = []
        for r in self.results:
            if r["ok"]:
                continue
            lines.append(f"preflight check {r['name']} failed: {_why(r)}")
            if r["output"]:
                if r["output_truncated"]:
                    lines.append("    | (earlier output cut)")
                lines.extend(f"    | {line}" for line in r["output"].splitlines())
            remedy = r.get("remedy")
            if remedy and remedy["output"]:
                lines.append("    remedy output:")
                if remedy["output_truncated"]:
                    lines.append("    | (earlier output cut)")
                lines.extend(f"    | {line}" for line in remedy["output"].splitlines())
        lines.extend(self.problems)
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {"ok": self.ok, "failed": self.failed(), "results": self.results,
                "problems": self.problems}


def run(state_root: Path, names: list[str], config: dict[str, dict] | None = None, *,
        remedy: bool = False) -> Report:
    """Run the checks named, in order, all of them. A name `project/preflight.yml` does not
    declare is a failed check; so is every check when the file is malformed. No names runs
    nothing and is ok. With *remedy*, a failing check's remedy runs once before the check
    is final (`run_with_remedy`)."""
    names = list(dict.fromkeys(names))
    if not names:
        return Report()
    problems: list[str] = []
    if config is None:
        config, problems = load_config(state_root)
    report = Report(problems=list(problems))
    for name in names:
        spec = config.get(name)
        if spec is None:
            report.results.append({
                "name": name, "description": None, "ok": False, "exit_code": None,
                "expected_exit": None, "seconds": 0.0, "output": "", "output_truncated": False,
                "error": f"not declared in {PREFLIGHT_FILE.as_posix()}"})
            continue
        report.results.append(run_with_remedy(name, spec, state_root) if remedy
                              else run_check(name, spec, state_root))
    return report


# --------------------------------------------------------------------------- #
# "could not run" records
# --------------------------------------------------------------------------- #


def _record_path(state_root: Path, initiative: str, fid: str) -> Path:
    return state_root / RECORDS_DIR / f"{initiative}-{fid}.json"


def record_could_not_run(state_root: Path, initiative: str, fid: str, report: Report) -> Path:
    """Write the "could not run" record of a dispatch a failed check stopped. One file per
    feature (the latest stop), under `.specfuse-run/` (runtime state, never committed)."""
    resources.ensure_run_root(state_root)
    path = _record_path(state_root, initiative, fid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "feature": f"{initiative}/{fid}", "initiative": initiative, "id": fid,
        "outcome": COULD_NOT_RUN, "failed": report.failed(), "problems": report.problems,
        "results": [r for r in report.results if not r["ok"]],
        "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }, indent=2) + "\n", encoding="utf-8")
    return path


def record_remedied(state_root: Path, initiative: str, fid: str, report: Report) -> Path | None:
    """Keep the remedies a driver applied for a feature's latest dispatch (#253), or remove
    the record when none was needed. Runtime state under `.specfuse-run/`, never committed."""
    path = state_root / REMEDIED_DIR / f"{initiative}-{fid}.json"
    applied = [r for r in report.results if r.get("remedy")]
    if not applied:
        with contextlib.suppress(OSError):
            path.unlink()
        return None
    resources.ensure_run_root(state_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "feature": f"{initiative}/{fid}", "ok": report.ok,
        "remedies": [{"check": r["name"], "remedied": r.get("remedied", False), **r["remedy"]}
                     for r in applied],
        "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }, indent=2) + "\n", encoding="utf-8")
    return path


def clear_could_not_run(state_root: Path, initiative: str, fid: str) -> None:
    with contextlib.suppress(OSError):
        _record_path(state_root, initiative, fid).unlink()


def read_could_not_run(state_root: Path) -> list[dict]:
    """Every "could not run" record of this orchestration repo, ordered by feature."""
    folder = state_root / RECORDS_DIR
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(record, dict) and record.get("feature"):
            out.append(record)
    return out


def guard(state_root: Path, initiative: str, fid: str, entry: dict | None, *,
          dry_run: bool = False) -> Report | None:
    """Run a feature's checks for a driver about to start it.

    Returns None when the feature declares none or in a dry run (no command is run: a dry
    run starts nothing). Otherwise the report; when it is not ok the "could not run" record
    is written, and when it is ok a record left by an earlier stop is removed.
    """
    names = feature_checks(entry or {})
    if not names:
        return None
    if dry_run:
        print(f"    [dry] {initiative}/{fid}: would run preflight checks: {', '.join(names)}")
        return None
    report = run(state_root, names, remedy=True)
    record_remedied(state_root, initiative, fid, report)
    for r in report.results:
        if r.get("remedied"):
            print(f"    [remedied] {initiative}/{fid}: preflight check {r['name']} failed, its "
                  f"remedy ran ({r['remedy']['seconds']:g}s) and the check now passes")
    if report.ok:
        clear_could_not_run(state_root, initiative, fid)
    else:
        record_could_not_run(state_root, initiative, fid, report)
    return report


# --------------------------------------------------------------------------- #
# the command
# --------------------------------------------------------------------------- #


def _render(report: Report, title: str) -> str:
    lines = [title]
    width = max((len(r["name"]) for r in report.results), default=0)
    for r in report.results:
        mark = "ok" if r["ok"] else "FAILED"
        detail = (f"({r['seconds']:g}s{', remedied' if r.get('remedied') else ''})" if r["ok"]
                  else _why(r))
        described = f"  {r['description']}" if r["description"] else ""
        lines.append(f"  {r['name']:{width}}  {mark:6}  {detail}{described}")
    return "\n".join(lines) + "\n"


def _render_list(config: dict[str, dict]) -> str:
    if not config:
        return f"{PREFLIGHT_FILE.as_posix()} declares no check\n"
    width = max(len(n) for n in config)
    return "".join(
        f"{name:{width}}  expects exit {spec['expected_exit']}, timeout {spec['timeout']:g}s"
        f"{', has a remedy' if spec.get('remedy') else ''}"
        f"{'  ' + spec['description'] if spec['description'] else ''}\n"
        for name, spec in config.items())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm preflight",
        description="Run the project's preflight checks (project/preflight.yml): those a feature "
                    "declares (`preflight: [...]` on its graph entry), those named, or all of "
                    "them. Exit 0 when every check passed, 1 when one failed (the feature could "
                    "not run), 2 on a usage or configuration error. Commands run from the "
                    "orchestration repo root with your environment; their output is printed, so "
                    "a check must not echo a secret.",
    )
    ap.add_argument("--initiative", metavar="ID", help="INIT-YYYY-NNNN or FEAT-YYYY-NNNN")
    ap.add_argument("--feature", metavar="FNN",
                    help="with --initiative: run the checks this feature declares "
                         "(without it: those of every feature of the initiative)")
    ap.add_argument("--check", metavar="NAME", action="append", default=[],
                    help="run this declared check (repeatable)")
    ap.add_argument("--remedy", action="store_true",
                    help="run a failing check's `remedy` once, then the check again (#253); "
                         "the drivers always do")
    ap.add_argument("--list", action="store_true", help="print the declared checks and run nothing")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    args = ap.parse_args(argv)
    try:
        state_root = paths.state_root(args.state_root)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if args.feature and not args.initiative:
        sys.stderr.write("error: --feature needs --initiative\n")
        return 2
    if args.check and args.initiative:
        sys.stderr.write("error: give --initiative [--feature] or --check, not both\n")
        return 2

    config, problems = load_config(state_root)
    if problems:
        for problem in problems:
            sys.stderr.write(f"error: {problem}\n")
        return 2
    if args.list:
        sys.stdout.write(json.dumps({"checks": config}, indent=2) + "\n" if args.json
                         else _render_list(config))
        return 0

    subject = None
    if args.initiative:
        registry = state_root / "features" / f"{args.initiative}.md"
        if not registry.is_file():
            sys.stderr.write(f"error: no registry features/{args.initiative}.md\n")
            return 2
        try:
            fm, _body = status.read_registry(registry)
        except (ValueError, yaml.YAMLError) as exc:
            sys.stderr.write(f"error: features/{args.initiative}.md: {exc}\n")
            return 2
        graph = [e for e in (fm.get("feature_graph") or fm.get("task_graph") or [])
                 if isinstance(e, dict) and e.get("id")]
        if args.feature:
            entries = [e for e in graph if e["id"] == args.feature]
            if not entries:
                sys.stderr.write(f"error: {args.initiative} has no feature {args.feature}\n")
                return 2
            subject = f"{args.initiative}/{args.feature}"
        else:
            entries = graph
            subject = args.initiative
        names = [n for e in entries for n in feature_checks(e)]
        if not names:
            if args.json:
                sys.stdout.write(json.dumps({"feature": subject, **Report().as_dict()}, indent=2) + "\n")
            else:
                sys.stdout.write(f"{subject} declares no preflight check\n")
            return 0
    else:
        names = args.check or list(config)
        if not names:
            if args.json:
                sys.stdout.write(json.dumps({"feature": None, **Report().as_dict()}, indent=2) + "\n")
            else:
                sys.stdout.write(_render_list(config))
            return 0

    report = run(state_root, names, config, remedy=args.remedy)
    if args.json:
        sys.stdout.write(json.dumps({"feature": subject, **report.as_dict()}, indent=2) + "\n")
    else:
        sys.stdout.write(_render(report, f"{subject or 'preflight'}  "
                                         f"{len(report.results)} check(s), run in {state_root}"))
    if not report.ok:
        who = f"{subject} " if subject else ""
        sys.stderr.write(f"error: {who}could not run:\n")
        for line in report.message().splitlines():
            sys.stderr.write(f"  {line}\n")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
