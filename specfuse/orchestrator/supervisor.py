#
# Copyright 2026 Specfuse contributors.
#
"""`specfuse pm supervise`: one long-running driver over every approved initiative (#250).

Without it, an approved initiative makes progress only while someone drives it: the operator
starts `specfuse runner` by hand, one initiative per runner, and the QA dispatcher separately.
Most stops are a clean exit that a later pass resolves on its own (a resource held, a
regeneration not yet green), or that needs one answer from a person.

**A pass.** For every initiative whose registry `state` is `generating` or `in_progress` (the
plan is approved and the work is running), in registry order:

1. `specfuse runner --feature <registry> --summary-json <file>`: its poller pass, then the
   loop of each implementation feature that can run, under the resource guard and the limits
   of `project/limits.yml` (`limits.py`);
2. one pass of the QA dispatcher over the initiative's repos.

A `blocked` initiative is not driven: it is reported as needing a person. A stop on every
initiative (`specfuse pm stop`) skips the whole pass; the supervisor keeps running and
resumes when the stop is lifted. Nothing here holds state of its own beyond the files below:
every decision is re-read from the repos each pass, so a restart loses nothing and repeats no
dispatch (the drivers' own idempotence and the resource claims carry that).

**What is a stop for a person.** Each pass sorts what it saw:

- *needs a person*: a feature `awaiting_review` or `unarmed` (a gate to arm), `blocked` (a
  work unit escalated), `could_not_run` (a preflight check failed), `over_budget`, a loop or
  dispatch error, a `needs_human` item the registry owes, an initiative in `blocked`, a
  runner or QA dispatcher that exited with an error;
- *resolves on a later pass*: everything else (`waiting_resource`, `waiting_regen`,
  `pending`, `done`, a feature not adopted yet). A feature `stopped` by `specfuse pm stop`
  is the operator's own doing and is not reported.

**Notifications.** A stop for a person is reported once, when it first appears: printed, and
passed to `--notify-command` (or `$SPECFUSE_NOTIFY_COMMAND`), a shell command run with the
message on standard input and `SPECFUSE_NOTIFY_TITLE` / `SPECFUSE_NOTIFY_KEY` in its
environment (`osascript`, `ntfy`, a chat webhook script). A stop that clears and comes back
is reported again. Herdr shows each runner's line as before.

**Files** (under `.specfuse-run/supervisor/`, runtime state, never committed): `lock` (the
pid of the running supervisor: a second one refuses to start while that process lives),
`heartbeat.json` (`{pid, host, started, last_pass, passes, initiatives}`), `notified.json`
(the stops already reported).

Usage:
    specfuse pm supervise [--interval SECONDS] [--once] [--dry-run]
                          [--notify-command CMD] [--repos-root PATH] [--state-root PATH]

Exit codes: 0 after `--once` (or a signal), 3 when another supervisor holds the lock.
See `docs/supervisor.md` for running it under launchd or systemd.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from specfuse.orchestrator import handoff, herdr, limits, merge, paths, resources, triage

DIR = resources.RUN_DIR / "supervisor"
APPROVED_STATES = ("generating", "in_progress")
BLOCKED_STATE = "blocked"
DEFAULT_INTERVAL = 300
NOTIFY_ENV = "SPECFUSE_NOTIFY_COMMAND"
NOTIFY_TIMEOUT = 30

# Runner pass statuses that wait on a person. Everything else resolves on a later pass.
NEEDS_PERSON = {
    "awaiting_review": "a gate is awaiting your review",
    "awaiting_review_now": "a gate is awaiting your review",
    "unarmed": "the next gate's work units are drafted and not armed",
    "unarmed_now": "the next gate's work units are drafted and not armed",
    "blocked": "a work unit is blocked and needs you",
    "could_not_run": "a preflight check failed: the feature could not run",
    "over_budget": "the initiative reached a limit of project/limits.yml",
    "loop_error": "the loop crashed",
    "dispatch_failed": "the loop could not be dispatched",
    "loop_missing": "the loop is not installed in the component repo",
    "repo_missing": "the component repo checkout is missing",
    "unclear": "the loop exited in an unclear state",
}


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dir(state_root: Path) -> Path:
    resources.ensure_run_root(state_root)
    folder = state_root / DIR
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# --------------------------------------------------------------------------- #
# the lock and the heartbeat
# --------------------------------------------------------------------------- #


def acquire_lock(state_root: Path) -> Path | None:
    """Take the supervisor lock; None while another live supervisor holds it."""
    path = _dir(state_root) / "lock"
    for _attempt in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            try:
                held = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                held = {}
            if held.get("host") == socket.gethostname() and resources.pid_alive(int(held.get("pid") or 0)):
                return None
            with contextlib.suppress(OSError):
                path.unlink()  # stale: its process is gone
            continue
        with os.fdopen(fd, "w") as fh:
            json.dump({"pid": os.getpid(), "host": socket.gethostname(), "since": _now()}, fh)
        return path
    return None


def release_lock(path: Path | None) -> None:
    if path is not None:
        with contextlib.suppress(OSError):
            path.unlink()


def write_heartbeat(state_root: Path, started: str, passes: int, initiatives: list[str]) -> None:
    (_dir(state_root) / "heartbeat.json").write_text(json.dumps({
        "pid": os.getpid(), "host": socket.gethostname(), "started": started,
        "last_pass": _now(), "passes": passes, "initiatives": initiatives,
    }, indent=2) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- #
# what to drive
# --------------------------------------------------------------------------- #


def _frontmatter(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
        fm = yaml.safe_load(text[3:text.index("\n---", 3)]) if text.startswith("---") else {}
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    return fm if isinstance(fm, dict) else {}


def initiatives(state_root: Path) -> list[tuple[Path, dict]]:
    """`(registry, frontmatter)` of every initiative registry, in registry order."""
    folder = state_root / "features"
    out = []
    for path in sorted(folder.glob("INIT-*.md")) if folder.is_dir() else []:
        fm = _frontmatter(path)
        if fm.get("correlation_id"):
            out.append((path, fm))
    return out


# --------------------------------------------------------------------------- #
# a pass
# --------------------------------------------------------------------------- #


@dataclass
class Stop:
    key: str        # stable identity: the same stop seen on two passes has the same key
    title: str
    message: str


@dataclass
class PassResult:
    driven: list[str] = field(default_factory=list)
    stops: list[Stop] = field(default_factory=list)
    skipped: str | None = None


def runner_stops(initiative: str, summary: dict | None, rc: int) -> list[Stop]:
    """The stops for a person in one runner pass, from its `--summary-json`."""
    if summary is None:
        if rc == 0:
            return []
        return [Stop(f"{initiative}:runner:exit-{rc}", f"{initiative}: the runner exited {rc}",
                     f"`specfuse runner --feature features/{initiative}.md` exited {rc} without "
                     f"a pass summary (a poller or adoption error). Run it by hand to see why.")]
    out = []
    reasons = {**(summary.get("waits") or {}), **(summary.get("stops") or {}),
               **(summary.get("halts") or {})}
    for fid, status in sorted((summary.get("feature_status") or {}).items()):
        if status not in NEEDS_PERSON:
            continue
        detail = reasons.get(fid)
        out.append(Stop(f"{initiative}/{fid}:{status.removesuffix('_now')}",
                        f"{initiative}/{fid}: {NEEDS_PERSON[status]}",
                        f"{initiative}/{fid}: {NEEDS_PERSON[status]} ({status})"
                        + (f": {detail}" if detail else "")
                        + f". `specfuse runner --feature features/{initiative}.md` prints what to do."))
    return out


def owed_stops(initiative: str, fm: dict) -> list[Stop]:
    """The `needs_human` items the registry owes a person."""
    out = []
    for item in herdr.owed(fm.get("next_step") if isinstance(fm.get("next_step"), dict) else None):
        ident = item.get("id") or item.get("what") or "?"
        do = f" Do: {item['do']}" if item.get("do") else ""
        out.append(Stop(f"{initiative}:needs_human:{ident}", f"{initiative}: a question for you",
                        f"{initiative} needs you ({item.get('level') or 'stops'}): "
                        f"{item.get('what') or ident}.{do}"))
    return out


def run_pass(state_root: Path, repos_root: Path, *, dry_run: bool = False) -> PassResult:
    """Drive every approved initiative once; return what was driven and what waits on a person."""
    result = PassResult()
    every = limits.stopped(state_root, limits.ALL)
    if every is not None:
        result.skipped = limits.describe_stop(every)
        print(f"supervisor: {result.skipped}; nothing is driven until `specfuse pm resume`")
        return result
    for registry, fm in initiatives(state_root):
        initiative = fm["correlation_id"]
        state = fm.get("state")
        if state == BLOCKED_STATE:
            result.stops.append(Stop(f"{initiative}:blocked", f"{initiative} is blocked",
                                     f"{initiative} is blocked at initiative level: "
                                     f"`specfuse pm status --initiative {initiative}` says why."))
            continue
        if state not in APPROVED_STATES:
            continue
        result.driven.append(initiative)
        print(f"supervisor: {initiative} ({state})")
        with tempfile.TemporaryDirectory() as tmp:
            summary_path = Path(tmp) / "summary.json"
            cmd = [sys.executable, "-m", "specfuse.orchestrator.runner", "--feature", str(registry),
                   "--repos-root", str(repos_root), "--summary-json", str(summary_path)]
            if dry_run:
                cmd.append("--dry-run")
            rc = subprocess.run(cmd).returncode
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                summary = None
        result.stops += runner_stops(initiative, summary, rc)
        qa = [sys.executable, "-m", "specfuse.orchestrator.qa_dispatcher", "--feature", str(registry)]
        if dry_run:
            qa.append("--dry-run")
        qa_rc = subprocess.run(qa).returncode
        if qa_rc not in (0, limits.EXIT_HALTED):
            what = ("a QA feature could not run (a preflight check failed)" if qa_rc == 1
                    else f"the QA dispatcher exited {qa_rc}")
            result.stops.append(Stop(f"{initiative}:qa:exit-{qa_rc}", f"{initiative}: {what}",
                                     f"{initiative}: {what}. Run `python3 -m "
                                     f"specfuse.orchestrator.qa_dispatcher --feature "
                                     f"features/{initiative}.md` to see it."))
        # Blocked units (#252, #256): classify, propose or file, and act on answers.
        try:
            triage.run_initiative(state_root, repos_root, initiative, dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001 - triage never stops the pass
            print(f"  [warn] triage of {initiative} failed: {exc}")
        result.stops += owed_stops(initiative, _frontmatter(registry))
        # Merge-ready notices and auto-merge (#255): reported once each, like a stop.
        try:
            result.stops += [Stop(n.key, n.title, n.message)
                             for n in merge.review(state_root, repos_root, initiative, dry_run=dry_run)]
        except Exception as exc:  # noqa: BLE001 - a GitHub hiccup never stops the pass
            print(f"  [warn] merge review of {initiative} failed: {exc}")
    if result.driven:
        spec_issues(state_root, dry_run)
    return result


def spec_issues(state_root: Path, dry_run: bool) -> None:
    """One `spec_issue_dispatcher` pass, when the specs repo and its local clone are known:
    the specs agent triages the spec issues triage filed (#256)."""
    specs = handoff.load_contract(state_root).specs_repo
    try:
        readiness = yaml.safe_load((state_root / "project" / "readiness.yml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        readiness = {}
    clone = ((readiness.get("specs") or {}) if isinstance(readiness, dict) else {}).get("path")
    if not specs or not clone:
        return
    cmd = [sys.executable, "-m", "specfuse.orchestrator.spec_issue_dispatcher", "--specs-repo", specs,
           "--specs-path", str((state_root / clone).resolve() if not Path(clone).is_absolute() else clone)]
    if dry_run:
        cmd.append("--dry-run")
    subprocess.run(cmd)


# --------------------------------------------------------------------------- #
# notifications: once per stop
# --------------------------------------------------------------------------- #


def _notified_path(state_root: Path) -> Path:
    return _dir(state_root) / "notified.json"


def new_stops(state_root: Path, stops: list[Stop]) -> list[Stop]:
    """The stops not reported on an earlier pass. Forgets the ones that cleared, so a stop
    that comes back is reported again."""
    path = _notified_path(state_root)
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    current = {s.key: s for s in stops}
    fresh = [s for key, s in current.items() if key not in seen]
    kept = {key: seen.get(key) or _now() for key in current}
    path.write_text(json.dumps(kept, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return fresh


def notify(stop: Stop, command: str | None) -> None:
    print(f"[needs you] {stop.message}")
    if not command:
        return
    env = {**os.environ, "SPECFUSE_NOTIFY_TITLE": stop.title, "SPECFUSE_NOTIFY_KEY": stop.key}
    try:
        proc = subprocess.run(["sh", "-c", command], input=stop.message, text=True, env=env,
                              capture_output=True, timeout=NOTIFY_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"    [warn] notify command failed: {exc}")
        return
    if proc.returncode != 0:
        print(f"    [warn] notify command exited {proc.returncode}: {(proc.stderr or '').strip()[:200]}")


# --------------------------------------------------------------------------- #
# the command
# --------------------------------------------------------------------------- #


class _Stop(Exception):
    pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="specfuse pm supervise",
                                 description="Drive every approved initiative, pass after pass, and "
                                             "report each stop that needs you once (#250).")
    ap.add_argument("--interval", type=int, default=DEFAULT_INTERVAL,
                    help=f"seconds between passes (default {DEFAULT_INTERVAL})")
    ap.add_argument("--once", action="store_true", help="one pass, then exit")
    ap.add_argument("--dry-run", action="store_true", help="pass --dry-run to every driver")
    ap.add_argument("--notify-command", default=None,
                    help=f"shell command told about each new stop on stdin (default ${NOTIFY_ENV})")
    ap.add_argument("--repos-root", default=None, help="parent dir of the component checkouts")
    ap.add_argument("--state-root", default=None, help="orchestration repo (default: discovered)")
    args = ap.parse_args(argv)
    state_root = paths.state_root(args.state_root) if args.state_root else paths.state_root()
    repos_root = Path(args.repos_root) if args.repos_root else state_root.parent
    command = args.notify_command or os.environ.get(NOTIFY_ENV) or None

    lock = acquire_lock(state_root)
    if lock is None:
        sys.stderr.write(f"error: another supervisor is running ({state_root / DIR / 'lock'})\n")
        return 3

    def _on_signal(_signum, _frame):
        raise _Stop

    previous = {s: signal.signal(s, _on_signal) for s in (signal.SIGTERM, signal.SIGINT)}
    started, passes = _now(), 0
    try:
        while True:
            passes += 1
            print(f"supervisor: pass {passes} at {_now()}")
            result = run_pass(state_root, repos_root, dry_run=args.dry_run)
            for stop in new_stops(state_root, result.stops):
                notify(stop, command)
            write_heartbeat(state_root, started, passes, result.driven)
            if args.once:
                return 0
            time.sleep(max(args.interval, 1))
    except _Stop:
        print("supervisor: stopped by signal")
        return 0
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)
        release_lock(lock)


if __name__ == "__main__":
    sys.exit(main())
