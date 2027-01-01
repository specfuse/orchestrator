# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""`specfuse pm inbox`: the QA inbox artifacts of an initiative and whether each is routed (#302).

The QA agent never files work on a component repo itself. What it finds goes into the
orchestration repo's inbox, one file per item:

- `inbox/qa-regression/<plan-file>-<test_id>.md`: a test of an authored plan failed when run
  (`qa-regression`, template `qa-regression-issue.md`);
- `inbox/qa-finding/<plan-file>-<finding_id>.md`: reading the implementation against the spec
  while authoring the plan found a defect (`qa-authoring` Step 5a, template `qa-finding.md`).

The PM routes each one (skill `qa-inbox-routing`) and records the outcome in the file's front
matter:

    disposition: feature        # a fix feature was added to the initiative's graph
    feature: F07                #   ... and this is its id
    disposition: deferred       # the person decided it waits (or `rejected`: not a defect)
    answer_ref: INIT-2026-0040#needs_human/nh-3   # their recorded answer (`specfuse pm answer`)

A regression the QA agent has already resolved (a `qa_regression_resolved` event for its
implementation feature and test, with no `qa_regression_filed` after it) is **resolved** and
needs no disposition; a failure after that resolution opens it again (#313). The event log is
the record: no disposition value mirrors it.

An artifact with no disposition, or a malformed one, is **open**. An open artifact holds the
initiative's `in_progress -> done`: the poller waits and `specfuse pm transition --to done`
refuses. A `feature` disposition needs nothing more here, because the fix feature, being in
the graph, holds the close until it is done.

    specfuse pm inbox                          # every initiative's artifacts
    specfuse pm inbox --initiative INIT-2026-0040 [--json]

Exit codes: 0 nothing open; 1 at least one artifact open; 2 usage error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

from specfuse.orchestrator import answer, ids, paths

KINDS = ("qa-finding", "qa-regression")
DISPOSITIONS = ("feature", "deferred", "rejected")
SETTLED = ("routed", "resolved")  # statuses that do not hold the close
_INIT = re.compile(r"INIT-\d{4}-\d{4}")
_FRONTMATTER = re.compile(r"\A\s*(?:<!--.*?-->\s*)?---\n(.*?\n)---", re.DOTALL)


def _frontmatter(path: Path) -> dict | None:
    m = _FRONTMATTER.match(path.read_text(encoding="utf-8"))
    if not m:
        return None
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def _initiative(fm: dict | None, path: Path) -> str | None:
    for value in ((fm or {}).get("correlation_id_feature"), (fm or {}).get("found_by"), path.name):
        m = _INIT.match(str(value or ""))
        if m:
            return m.group(0)
    return None


def _graph_ids(root: Path, initiative: str) -> set[str]:
    path = root / "features" / f"{initiative}.md"
    fm = _frontmatter(path) if path.is_file() else None
    graph = (fm or {}).get("feature_graph") or (fm or {}).get("task_graph") or []
    return {str(e.get("id")) for e in graph if isinstance(e, dict)}


def _regression_state(fm: dict | None, rel: str, events: list[dict]) -> dict | None:
    """What the event log says about a regression artifact (#313): `{"status": "resolved",
    "at", "commit"}`, `{"status": "reopened", "at"}` (filed again after its resolution), or None
    when no resolution is recorded."""
    fm = fm or {}
    impl, test = fm.get("regressed_implementation_task_correlation_id"), fm.get("test_id")

    def pair(payload: dict) -> bool:
        return bool(impl and test) and payload.get("implementation_task_correlation_id") == impl \
            and payload.get("test_id") == test

    filed = [ev for ev in events if ev.get("event_type") == "qa_regression_filed"
             and (pair(ev.get("payload") or {})
                  or (ev.get("payload") or {}).get("regression_inbox_file", "").lstrip("/") == rel)]
    resolved = [ev for ev in events if ev.get("event_type") == "qa_regression_resolved"
                and pair(ev.get("payload") or {})]
    if not resolved:
        return None
    last = max(resolved, key=lambda ev: str(ev.get("timestamp", "")))
    later = [ev for ev in filed if str(ev.get("timestamp", "")) > str(last.get("timestamp", ""))]
    if later:
        return {"status": "reopened", "at": max(str(ev.get("timestamp")) for ev in later),
                "resolved_at": last.get("timestamp")}
    return {"status": "resolved", "at": last.get("timestamp"),
            "commit": (last.get("payload") or {}).get("resolving_commit_sha")}


def _judge(fm: dict | None, graph: set[str]) -> tuple[str, str]:
    """(status, reason): `routed`, `open` or `malformed`."""
    if fm is None:
        return "malformed", "no readable front matter"
    disposition = fm.get("disposition")
    if disposition in (None, ""):
        return "open", "no disposition yet"
    if disposition not in DISPOSITIONS:
        return "malformed", f"unknown disposition {disposition!r} (one of {', '.join(DISPOSITIONS)})"
    if disposition == "feature":
        feature = fm.get("feature")
        if not feature:
            return "malformed", "disposition `feature` names no feature"
        if str(feature) not in graph:
            return "malformed", f"{feature} is not in the feature graph"
        return "routed", f"fix feature {feature}"
    ref = fm.get("answer_ref")
    parsed = answer.parse_ref(str(ref or ""))
    if not parsed or parsed[0] != answer.NEEDS_HUMAN:
        return "malformed", (f"disposition `{disposition}` needs the person's recorded answer as "
                             "`answer_ref: <INIT>#needs_human/<id>`")
    return "routed", f"{disposition} ({ref})"


def items(root: Path, initiative: str | None = None, graph_ids: set[str] | None = None) -> list[dict]:
    """Every QA inbox artifact (of *initiative* when given) with its status."""
    from specfuse.orchestrator import status  # reads the event log; imported lazily

    out = []
    graphs: dict[str, set[str]] = {}
    logs: dict[str, list[dict]] = {}
    for kind in KINDS:
        folder = root / "inbox" / kind
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.md")):
            if path.name.lower() == "readme.md":
                continue
            fm = _frontmatter(path)
            init = _initiative(fm, path)
            if initiative and init != initiative:
                continue
            if init and init not in graphs:
                graphs[init] = graph_ids if (graph_ids is not None and init == initiative) \
                    else _graph_ids(root, init)
            rel = path.relative_to(root).as_posix()
            state, reason = _judge(fm, graphs.get(init, set()))
            extra: dict = {}
            if kind == "qa-regression" and init:
                if init not in logs:
                    logs[init] = status.read_events(root, init)
                seen = _regression_state(fm, rel, logs[init])
                if seen and seen["status"] == "resolved":
                    state, reason = "resolved", f"resolved by the QA agent at {seen['at']}"
                    extra = {"resolved_at": seen["at"], "resolving_commit_sha": seen["commit"]}
                elif seen:
                    state = "open"
                    reason = (f"failed again at {seen['at']} after its resolution at "
                              f"{seen['resolved_at']}: route it again")
            out.append({
                "file": rel,
                "kind": kind,
                "initiative": init,
                "id": str((fm or {}).get("finding_id") or (fm or {}).get("test_id") or path.stem),
                "severity": (fm or {}).get("severity"),
                "status": state,
                "reason": reason,
                **extra,
            })
    return out


def open_items(root: Path, initiative: str, graph_ids: set[str] | None = None) -> list[dict]:
    """The artifacts of *initiative* that hold its close: no disposition, or a malformed one."""
    return [i for i in items(root, initiative, graph_ids) if i["status"] not in SETTLED]


def describe(held: list[dict]) -> str:
    return "; ".join(f"{i['file']} ({i['reason']})" for i in held)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="specfuse pm inbox",
                                 description="QA inbox artifacts and whether each is routed (#302).")
    ap.add_argument("--initiative", metavar="ID")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--state-root", metavar="PATH")
    args = ap.parse_args(argv)
    try:
        root = paths.state_root(args.state_root)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if args.initiative and not (root / "features" / f"{args.initiative}.md").is_file():
        known = {p.stem for p in ids.registry_paths(root / "features")}
        if args.initiative not in known:
            sys.stderr.write(f"error: no registry features/{args.initiative}.md\n")
            return 2
    found = items(root, args.initiative)
    if args.json:
        print(json.dumps(found, indent=2))
    elif not found:
        print("no QA inbox artifacts")
    else:
        for i in found:
            sev = f" [{i['severity']}]" if i["severity"] else ""
            print(f"{i['status']:9} {i['kind']:13} {i['id']}{sev} — {i['reason']} ({i['file']})")
    return 1 if any(i["status"] not in SETTLED for i in found) else 0


if __name__ == "__main__":
    sys.exit(main())
