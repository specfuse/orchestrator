#
# Copyright 2026 Specfuse contributors.
#
"""`specfuse pm trust`: how far a component repo's closes can be trusted, measured (#255).

Architecture §10 defers auto-merge "until the QA loop is trusted", but nothing defined or
measured that trust, so the deferral had no exit. This report is the measure, read from what
the loop and the orchestrator already record; it changes nothing. Auto-merge, gated on it, is
the second half of #255 and waits for this report to show a track record.

Per component repo, over the implementation features of every initiative (or one):

| Measure | Read from |
|---|---|
| `closes_judged` | the loop's `judged` events in each feature folder (the terminal judge) |
| `judge_disagreed` | `judged.disagreed`: the judge's verdict differed from the close's own |
| `judge_lowered` | `judged.lowered`: the judge lowered the close's verdict |
| `not_met` | `judged.verdict` other than `met` |
| `human_overrides` | the orchestration event log: a `task_completed` closing a feature with `payload.close.source` `human` or `pm` (a feature done without a met close, #229) |
| `regressions` | the orchestration event log: `qa_regression_filed` naming one of the repo's features |

`disagreement_rate` is `judge_disagreed / closes_judged` (null with no judged close). A low
rate over many closes is the evidence; a handful of closes is not. `--since DATE` counts only
events at or after it.

Usage:
    specfuse pm trust [--initiative ID] [--since YYYY-MM-DD] [--json] [--repos-root PATH]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from specfuse.orchestrator import limits, paths, regen

MEASURES = ("closes_judged", "judge_disagreed", "judge_lowered", "not_met", "human_overrides",
            "regressions")


def _events(path: Path) -> list[dict]:
    out = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                out.append(event)
    return out


def _after(event: dict, since: str | None) -> bool:
    return since is None or str(event.get("timestamp") or "")[:10] >= since


def _feature_of(cid: str) -> str:
    """`INIT-YYYY-NNNN/FNN` of a correlation id at feature level or below."""
    return "/".join(str(cid).split("/")[:2])


def measure(state_root: Path, repos_root: Path, *, initiative: str | None = None,
            since: str | None = None) -> dict[str, dict]:
    """`{repo: {measure: n, ..., features: [INIT/FNN], disagreement_rate}}`."""
    repos: dict[str, dict] = {}
    folder = state_root / "features"
    registries = sorted(folder.glob("INIT-*.md")) if folder.is_dir() else []
    for registry in registries:
        init = registry.stem
        if initiative and init != initiative:
            continue
        graph = limits._graph(state_root, init)
        log = _events(state_root / "events" / f"{init}.jsonl")
        repo_of = {}
        for entry in graph:
            if not isinstance(entry, dict) or not entry.get("id") or regen.is_regen(entry) \
                    or str(entry.get("type", "")).startswith("qa_"):
                continue
            repo = entry.get("assigned_repo") or "?"
            cid = f"{init}/{entry['id']}"
            repo_of[cid] = repo
            row = repos.setdefault(repo, {m: 0 for m in MEASURES} | {"features": []})
            row["features"].append(cid)
            loop_dir = limits._loop_dir(log, repos_root, repo, init, entry["id"])
            for event in _events(loop_dir / "events.jsonl") if loop_dir else []:
                payload = event.get("payload")
                if event.get("event_type") != "judged" or not isinstance(payload, dict) \
                        or not _after(event, since):
                    continue
                row["closes_judged"] += 1
                row["judge_disagreed"] += bool(payload.get("disagreed"))
                row["judge_lowered"] += bool(payload.get("lowered"))
                row["not_met"] += payload.get("verdict") not in (None, "met")
        for event in log:
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            if not _after(event, since):
                continue
            if event.get("event_type") == "task_completed" and payload.get("to_state") == "done" \
                    and isinstance(payload.get("close"), dict) \
                    and payload["close"].get("source") in ("human", "pm"):
                repo = repo_of.get(_feature_of(event.get("correlation_id", "")))
                if repo:
                    repos[repo]["human_overrides"] += 1
            if event.get("event_type") == "qa_regression_filed":
                repo = repo_of.get(_feature_of(payload.get("implementation_task_correlation_id", "")))
                if repo:
                    repos[repo]["regressions"] += 1
    for row in repos.values():
        judged = row["closes_judged"]
        row["disagreement_rate"] = round(row["judge_disagreed"] / judged, 3) if judged else None
    return repos


def render(repos: dict[str, dict], since: str | None) -> str:
    if not repos:
        return "no implementation feature found\n"
    lines = [f"merge trust{' since ' + since if since else ''} (read only; nothing is merged)"]
    for repo, row in sorted(repos.items()):
        rate = "n/a" if row["disagreement_rate"] is None else f"{row['disagreement_rate']:.0%}"
        lines.append(f"  {repo}: {len(row['features'])} feature(s), {row['closes_judged']} close(s) "
                     f"judged; judge disagreed {row['judge_disagreed']} ({rate}), lowered "
                     f"{row['judge_lowered']}, not met {row['not_met']}; human overrides "
                     f"{row['human_overrides']}; regressions {row['regressions']}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="specfuse pm trust",
                                 description="How far each component repo's closes can be trusted, "
                                             "from recorded events (read only, #255).")
    ap.add_argument("--initiative")
    ap.add_argument("--since", help="count only events at or after this date (YYYY-MM-DD)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--repos-root", default=None)
    ap.add_argument("--state-root", default=None)
    args = ap.parse_args(argv)
    state_root = paths.state_root(args.state_root) if args.state_root else paths.state_root()
    repos_root = Path(args.repos_root) if args.repos_root else state_root.parent
    repos = measure(state_root, repos_root, initiative=args.initiative, since=args.since)
    if args.json:
        sys.stdout.write(json.dumps({"since": args.since, "repos": repos}, indent=2) + "\n")
    else:
        sys.stdout.write(render(repos, args.since))
    return 0


if __name__ == "__main__":
    sys.exit(main())
