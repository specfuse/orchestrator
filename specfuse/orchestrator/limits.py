#
# Copyright 2026 Specfuse contributors.
#
"""Spend and safety limits, and the stop switch (#249).

An approved initiative can only run unattended inside limits the operator sets once and the
orchestrator enforces. `project/limits.yml` (seeded by `specfuse pm init` / `upgrade` from
`shared/templates/limits.yml`, never overwritten) holds them:

    initiative:                 # every initiative
      max_cost_usd: 300
      max_agent_hours: 40
    initiatives:                # per-initiative values, over the line above
      INIT-2026-0040: {max_cost_usd: 600}
    running:
      max_features: 2           # feature loops and QA sessions running at once, all initiatives

A value that is absent or `null` is no limit; no file is no limits at all (the behaviour
before #249). A value that is not a number above 0 is reported as a problem and ignored.

**What is counted.** The agent spend recorded in the loop folders of an initiative's
implementation features: each `attempt_outcome`'s `cost_usd` and `duration_seconds`, and each
`judged` event's `usage.cost_usd` (the terminal judge). A feature's folder is read on the
branch it runs on (`locate.feature_location`), else in its repo's main checkout, where it
lands when the feature merges. QA sessions do not record their cost today, so QA spend is not
counted. `max_agent_hours` is agent time, summed over attempts: not time since approval, which
includes the time the initiative waited on a human.

**Where it is enforced.** `specfuse runner` reads the spend before it starts each feature's
loop; at or over a limit it starts nothing more for the initiative, gives the feature the
pass status `over_budget`, prints the limit and the measured value, and exits 4. The QA
dispatcher does not start a QA session for an initiative at its limit. `running.max_features`
is enforced where a driver claims a feature (`resources.acquire`, under the claims lock): a
feature over the cap is left waiting, like one whose resource is held, and the next pass
retries.

**The stop switch.** `specfuse pm stop [--initiative ID] [--reason TEXT]` writes a stop record
under `.specfuse-run/stop/` (runtime state, never committed); every driver reads it before it
starts a feature, and starts nothing while it is there. A running work unit is not
interrupted: the driver stops at its next boundary. `specfuse pm resume [--initiative ID]`
removes the record (without `--initiative`, every record). The runner gives a stopped
feature the pass status `stopped` and exits 4.

Usage:
    specfuse pm limits [--initiative ID] [--json]     # the limits, the spend, any stop
    specfuse pm stop [--initiative ID] [--reason TEXT]
    specfuse pm resume [--initiative ID]
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from specfuse.orchestrator import locate, paths, regen, resources

LIMITS_FILE = Path("project") / "limits.yml"
STOP_DIR = resources.RUN_DIR / "stop"
ALL = "ALL"
OVER_BUDGET = "over_budget"
STOPPED = "stopped"
INITIATIVE_KEYS = ("max_cost_usd", "max_agent_hours")
# The runner's exit code when it started nothing more because of a limit or a stop.
EXIT_HALTED = 4


@dataclass
class Limits:
    default: dict[str, float] = field(default_factory=dict)
    per_initiative: dict[str, dict[str, float]] = field(default_factory=dict)
    max_running: int | None = None

    def for_initiative(self, initiative: str) -> dict[str, float]:
        return {**self.default, **self.per_initiative.get(initiative, {})}


def _positive(value, where: str, problems: list[str], *, integer: bool = False):
    if value is None:
        return None
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
    if ok and integer and not float(value).is_integer():
        ok = False
    if not ok:
        kind = "a whole number" if integer else "a number"
        problems.append(f"{LIMITS_FILE.as_posix()}: `{where}` must be {kind} above 0 "
                        f"(got {value!r}); ignored")
        return None
    return int(value) if integer else float(value)


def _initiative_block(block, where: str, problems: list[str]) -> dict[str, float]:
    if block is None:
        return {}
    if not isinstance(block, dict):
        problems.append(f"{LIMITS_FILE.as_posix()}: `{where}` must be a mapping; ignored")
        return {}
    out = {}
    for key, value in block.items():
        if key not in INITIATIVE_KEYS:
            problems.append(f"{LIMITS_FILE.as_posix()}: `{where}.{key}` is not a limit "
                            f"(known: {', '.join(INITIATIVE_KEYS)}); ignored")
            continue
        number = _positive(value, f"{where}.{key}", problems)
        if number is not None:
            out[key] = number
    return out


def load_config(state_root: Path) -> tuple[Limits, list[str]]:
    """The limits of `project/limits.yml`, and the problems found in it. No file: no limits."""
    path = state_root / LIMITS_FILE
    problems: list[str] = []
    if not path.is_file():
        return Limits(), problems
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        return Limits(), [f"{LIMITS_FILE.as_posix()} cannot be read ({exc}); no limits applied"]
    if not isinstance(doc, dict):
        return Limits(), [f"{LIMITS_FILE.as_posix()} is not a mapping; no limits applied"]
    limits = Limits(default=_initiative_block(doc.get("initiative"), "initiative", problems))
    per = doc.get("initiatives") or {}
    if isinstance(per, dict):
        for initiative, block in per.items():
            limits.per_initiative[str(initiative)] = _initiative_block(
                block, f"initiatives.{initiative}", problems)
    else:
        problems.append(f"{LIMITS_FILE.as_posix()}: `initiatives` must be a mapping; ignored")
    running = doc.get("running") or {}
    if isinstance(running, dict):
        limits.max_running = _positive(running.get("max_features"), "running.max_features",
                                       problems, integer=True)
    else:
        problems.append(f"{LIMITS_FILE.as_posix()}: `running` must be a mapping; ignored")
    return limits, problems


# --------------------------------------------------------------------------- #
# spend
# --------------------------------------------------------------------------- #


def folder_spend(loop_dir: Path) -> dict:
    """`{cost_usd, agent_seconds, attempts}` recorded in one loop feature folder's events."""
    out = {"cost_usd": 0.0, "agent_seconds": 0.0, "attempts": 0}
    log = loop_dir / "events.jsonl"
    if not log.is_file():
        return out
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        payload = event.get("payload") if isinstance(event, dict) else None
        if not isinstance(payload, dict):
            continue
        if event.get("event_type") == "attempt_outcome":
            out["attempts"] += 1
            out["cost_usd"] += _number(payload.get("cost_usd"))
            out["agent_seconds"] += _number(payload.get("duration_seconds"))
        elif event.get("event_type") == "judged" and isinstance(payload.get("usage"), dict):
            out["cost_usd"] += _number(payload["usage"].get("cost_usd"))
    return out


def _number(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _loop_dir(events: list[dict], repos_root: Path, repo: str, initiative: str,
              fid: str) -> Path | None:
    location = locate.feature_location(events, repos_root, repo, initiative, fid)
    if location and location.get("exists"):
        found = locate.feature_dir(Path(location["worktree"]), initiative, fid)
        if found is not None:
            return found
    return locate.feature_dir(locate.checkout_path(repos_root, repo), initiative, fid)


@dataclass
class Spend:
    cost_usd: float = 0.0
    agent_hours: float = 0.0
    features: dict[str, dict] = field(default_factory=dict)


def initiative_spend(state_root: Path, repos_root: Path, initiative: str,
                     graph: list[dict] | None = None, events: list[dict] | None = None) -> Spend:
    """The agent spend recorded for the implementation features of *initiative*."""
    if graph is None:
        graph = _graph(state_root, initiative)
    if events is None:
        events = _events(state_root, initiative)
    spend = Spend()
    for entry in graph:
        if not isinstance(entry, dict) or str(entry.get("type", "")).startswith("qa_") \
                or regen.is_regen(entry) or not entry.get("id"):
            continue
        loop_dir = _loop_dir(events, repos_root, entry.get("assigned_repo", ""), initiative,
                             entry["id"])
        if loop_dir is None:
            continue
        one = folder_spend(loop_dir)
        spend.features[entry["id"]] = one
        spend.cost_usd += one["cost_usd"]
        spend.agent_hours += one["agent_seconds"] / 3600
    return spend


def _graph(state_root: Path, initiative: str) -> list[dict]:
    path = state_root / "features" / f"{initiative}.md"
    try:
        text = path.read_text(encoding="utf-8")
        fm = yaml.safe_load(text[3:text.index("\n---", 3)]) if text.startswith("---") else {}
    except (OSError, ValueError, yaml.YAMLError):
        return []
    fm = fm if isinstance(fm, dict) else {}
    return list(fm.get("feature_graph") or fm.get("task_graph") or [])


def _events(state_root: Path, initiative: str) -> list[dict]:
    log = state_root / "events" / f"{initiative}.jsonl"
    out = []
    if log.is_file():
        for line in log.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def over(limits: Limits, initiative: str, spend: Spend) -> list[str]:
    """One line per limit *spend* has reached, naming the limit and the measured value."""
    caps = limits.for_initiative(initiative)
    reasons = []
    if "max_cost_usd" in caps and spend.cost_usd >= caps["max_cost_usd"]:
        reasons.append(f"spend ${spend.cost_usd:.2f} has reached max_cost_usd "
                       f"${caps['max_cost_usd']:.2f}")
    if "max_agent_hours" in caps and spend.agent_hours >= caps["max_agent_hours"]:
        reasons.append(f"agent time {spend.agent_hours:.1f} h has reached max_agent_hours "
                       f"{caps['max_agent_hours']:g} h")
    return reasons


# --------------------------------------------------------------------------- #
# the stop switch
# --------------------------------------------------------------------------- #


def _stop_path(state_root: Path, initiative: str | None) -> Path:
    return state_root / STOP_DIR / f"{initiative or ALL}.json"


def stop(state_root: Path, initiative: str | None = None, reason: str | None = None) -> Path:
    resources.ensure_run_root(state_root)
    path = _stop_path(state_root, initiative)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        who = getpass.getuser()
    except (KeyError, OSError):
        who = None
    path.write_text(json.dumps({
        "initiative": initiative, "reason": reason, "by": who,
        "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }, indent=2) + "\n", encoding="utf-8")
    return path


def resume(state_root: Path, initiative: str | None = None) -> list[Path]:
    """Remove the stop record of *initiative*, or every stop record when it is None."""
    folder = state_root / STOP_DIR
    targets = sorted(folder.glob("*.json")) if initiative is None and folder.is_dir() \
        else [_stop_path(state_root, initiative)]
    removed = []
    for path in targets:
        if path.is_file():
            path.unlink()
            removed.append(path)
    return removed


def stopped(state_root: Path, initiative: str) -> dict | None:
    """The stop record that covers *initiative* (its own, else the one for every initiative)."""
    for path in (_stop_path(state_root, initiative), _stop_path(state_root, None)):
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                return {"initiative": None if path.stem == ALL else initiative,
                        "reason": "unreadable stop record", "by": None, "at": None}
    return None


def describe_stop(record: dict) -> str:
    scope = f"initiative {record['initiative']}" if record.get("initiative") else "every initiative"
    bits = [f"stopped ({scope})"]
    if record.get("by") or record.get("at"):
        bits.append(f"by {record.get('by') or '?'} at {record.get('at') or '?'}")
    if record.get("reason"):
        bits.append(f"reason: {record['reason']}")
    return "; ".join(bits)


# --------------------------------------------------------------------------- #
# the one question a driver asks
# --------------------------------------------------------------------------- #


@dataclass
class Halt:
    status: str     # STOPPED or OVER_BUDGET
    reason: str


def halt(state_root: Path, repos_root: Path, initiative: str,
         graph: list[dict] | None = None, events: list[dict] | None = None,
         limits: Limits | None = None) -> Halt | None:
    """Why a driver must start nothing more for *initiative* now, or None."""
    record = stopped(state_root, initiative)
    if record is not None:
        return Halt(STOPPED, describe_stop(record))
    if limits is None:
        limits, _problems = load_config(state_root)
    if not limits.for_initiative(initiative):
        return None
    reasons = over(limits, initiative, initiative_spend(state_root, repos_root, initiative,
                                                        graph, events))
    return Halt(OVER_BUDGET, "; ".join(reasons)) if reasons else None


def view(state_root: Path, repos_root: Path, initiative: str, graph: list[dict] | None = None,
         events: list[dict] | None = None, limits: Limits | None = None) -> dict:
    """`specfuse pm status`'s `limits` object for one initiative (docs/status-json.md)."""
    if limits is None:
        limits, _problems = load_config(state_root)
    spend = initiative_spend(state_root, repos_root, initiative, graph, events)
    caps = limits.for_initiative(initiative)
    return {
        "cost_usd": round(spend.cost_usd, 2),
        "agent_hours": round(spend.agent_hours, 2),
        "max_cost_usd": caps.get("max_cost_usd"),
        "max_agent_hours": caps.get("max_agent_hours"),
        "over": over(limits, initiative, spend),
        "stopped": stopped(state_root, initiative),
    }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _registries(state_root: Path) -> list[str]:
    folder = state_root / "features"
    return sorted(p.stem for p in folder.glob("INIT-*.md")) if folder.is_dir() else []


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(prog="specfuse pm", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="action", required=True)
    shown = sub.add_parser("limits", help="the limits, the spend and any stop, per initiative")
    shown.add_argument("--initiative")
    shown.add_argument("--json", action="store_true")
    shown.add_argument("--repos-root", default=None)
    halt_p = sub.add_parser("stop", help="start nothing more until `specfuse pm resume`")
    halt_p.add_argument("--initiative")
    halt_p.add_argument("--reason")
    go = sub.add_parser("resume", help="remove a stop")
    go.add_argument("--initiative")
    for p in (shown, halt_p, go):
        p.add_argument("--state-root", default=None)
    args = ap.parse_args(argv)
    state_root = paths.state_root(args.state_root) if args.state_root else paths.state_root()

    if args.action == "stop":
        path = stop(state_root, args.initiative, args.reason)
        scope = args.initiative or "every initiative"
        print(f"stopped: {scope}. Drivers start nothing more for it; a running work unit "
              f"finishes. Undo with `specfuse pm resume"
              f"{' --initiative ' + args.initiative if args.initiative else ''}`. ({path})")
        return 0
    if args.action == "resume":
        removed = resume(state_root, args.initiative)
        if not removed:
            print("nothing to resume: no stop record" +
                  (f" for {args.initiative}" if args.initiative else ""))
            return 0
        for path in removed:
            print(f"resumed: {'every initiative' if path.stem == ALL else path.stem}")
        if args.initiative and stopped(state_root, args.initiative):
            print("note: a stop for every initiative is still in place "
                  "(`specfuse pm resume` with no --initiative removes it)")
        return 0

    repos_root = Path(args.repos_root) if args.repos_root else state_root.parent
    limits, problems = load_config(state_root)
    initiatives = [args.initiative] if args.initiative else _registries(state_root)
    views = {i: view(state_root, repos_root, i, limits=limits) for i in initiatives}
    if args.json:
        print(json.dumps({"problems": problems, "max_running_features": limits.max_running,
                          "initiatives": views}, indent=2))
        return 0
    for problem in problems:
        print(f"warning: {problem}")
    cap = limits.max_running
    print(f"running features at once: {cap if cap else 'no limit'}")
    for initiative, v in views.items():
        cost_cap = f" / ${v['max_cost_usd']:.2f}" if v["max_cost_usd"] else ""
        hours_cap = f" / {v['max_agent_hours']:g} h" if v["max_agent_hours"] else ""
        print(f"{initiative}: spend ${v['cost_usd']:.2f}{cost_cap}, agent time "
              f"{v['agent_hours']:.1f} h{hours_cap}")
        for reason in v["over"]:
            print(f"    over budget: {reason}")
        if v["stopped"]:
            print(f"    {describe_stop(v['stopped'])}")
    return 0
