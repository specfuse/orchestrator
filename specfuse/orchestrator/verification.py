#
# Copyright 2026 Specfuse contributors.
#
"""`specfuse pm verification`: which feature closes run the full suite (#211).

A component's full functional suite can take most of an hour. Running it at every feature
close of an initiative, and again at every re-close at unchanged code, costs that hour each
time. An initiative may instead set, in its registry:

    verification:
      full_suite: last-close-per-component     # or every-close (the default)
      per_component:
        acme/api: every-close                  # optional per-repo override

Under `last-close-per-component`, the full suite runs once per component per initiative: at
the close of the **last** implementation feature assigned to that repo, the one no other
remaining feature of the same repo depends on, directly or through any chain of features.
Every other close runs the gate's tests plus the nearby functional areas. A nightly full
run on main is the safety net (coordination conventions §11).

Only the orchestrator knows which feature is last, so this command computes it, and the PM
stamps the result into each feature's close unit (issue-drafting). The computation:

- Features already `done` or `abandoned` (from the event log, or GitHub with `--github`)
  have closed; they take no stamp and do not count as later closes.
- Among a repo's remaining implementation features, every one with no remaining same-repo
  feature after it is stamped `full`. When there are several (parallel branches of the
  graph: which closes last is not known in advance) every one of them is stamped `full`, so
  whichever closes last has run it.
- When a later feature of the same repo is added to the graph, the stamp moves to it on the
  next run: re-run this command and update the close unit of any feature whose stamp changed.
- A repo whose features are all closed, the last of them in dependency order abandoned, is
  reported `uncovered`: the full suite may not have run for it in this initiative. Run it by
  hand, or rely on the nightly run.

**A re-close at unchanged code** (the close unit runs again on the same tree, for example
after a review sent back nothing but prose) does not run the suite again: it cites the
earlier full-suite result for that tree. Reusing evidence at an unchanged tree is the
loop's job (specfuse/loop#3840); the stamp says so, and this command changes nothing in
the loop.

Read only; offline unless `--github`.

Usage:
    specfuse pm verification --initiative INIT-2026-0035
    specfuse pm verification --initiative INIT-2026-0035 --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from specfuse.orchestrator import paths, status

EVERY_CLOSE = "every-close"
LAST_CLOSE = "last-close-per-component"
MODES = (EVERY_CLOSE, LAST_CLOSE)
FULL = "full"
AREA = "area"
CLOSED_LABELS = {"state:done": "done", "state:abandoned": "abandoned"}
EVIDENCE_REUSE = "specfuse/loop#3840"

RECLOSE_NOTE = (
    "A re-close at unchanged code cites the earlier full-suite result for that tree instead "
    f"of running the suite again (loop-side evidence reuse, {EVIDENCE_REUSE})."
)


def policy(fm: dict) -> tuple[str, dict[str, str]]:
    """(default mode, `{owner/repo: mode}` overrides) from a registry's `verification`."""
    spec = fm.get("verification") if isinstance(fm.get("verification"), dict) else {}
    default = spec.get("full_suite") if spec.get("full_suite") in MODES else EVERY_CLOSE
    overrides = spec.get("per_component") if isinstance(spec.get("per_component"), dict) else {}
    return default, {str(k): v for k, v in overrides.items() if v in MODES}


def _descendants(graph: list[dict]) -> dict[str, set[str]]:
    """`{fid: every fid that depends on it, directly or through a chain}`."""
    dependents: dict[str, set[str]] = {}
    for entry in graph:
        for dep in entry.get("depends_on") or []:
            dependents.setdefault(dep, set()).add(entry["id"])
    out: dict[str, set[str]] = {}
    for entry in graph:
        seen: set[str] = set()
        stack = list(dependents.get(entry["id"], ()))
        while stack:
            fid = stack.pop()
            if fid in seen:
                continue
            seen.add(fid)
            stack.extend(dependents.get(fid, ()))
        seen.discard(entry["id"])
        out[entry["id"]] = seen
    return out


def _stamp(fid: str, repo: str, initiative: str, close: str, mode: str, last: list[str]) -> str:
    if close == FULL and mode == EVERY_CLOSE:
        return (f"Close verification: run the full suite. {initiative} runs it at every close of "
                f"`{repo}`.")
    if close == FULL:
        others = [f for f in last if f != fid]
        which = ("the last close" if not others else
                 f"one of the last closes ({', '.join(sorted(last))} can close in either order)")
        return (f"Close verification: run the full suite. This is {which} of `{repo}` in "
                f"{initiative}, so the full suite runs here, once for this repo in the initiative. "
                + RECLOSE_NOTE)
    where = ", ".join(sorted(last)) if last else "the last remaining feature of this repo"
    return (f"Close verification: run the gate's tests plus the nearby functional areas, not the "
            f"full suite. The full suite for `{repo}` runs at the close of {where} (the last close "
            f"of this repo in {initiative}), and nightly on main.")


def compute(fm: dict, closed: dict[str, str] | None = None) -> dict:
    """The verification plan for a registry front matter.

    *closed* maps a feature id to `done` or `abandoned` for features that have closed.
    Returns `{initiative, policy, components[], features[], warnings[], reclose}`; see
    `docs/verification-cadence.md` for each field.
    """
    closed = closed or {}
    initiative = fm.get("correlation_id")
    default, overrides = policy(fm)
    graph = [e for e in (fm.get("feature_graph") or fm.get("task_graph") or [])
             if isinstance(e, dict) and e.get("id")]
    involved = list(fm.get("involved_repos") or [])
    warnings = [f"verification.per_component names {repo}, which is not in involved_repos"
                for repo in overrides if repo not in involved]
    after = _descendants(graph)
    # A regen entry (#228) is an implementation entry with no loop: no close unit to stamp.
    impl = [e for e in graph if e.get("type") == "implementation" and "regen" not in e]
    repos = list(dict.fromkeys([*involved, *(e.get("assigned_repo") for e in impl)]))

    components = []
    close_of: dict[str, tuple[str, str, list[str]]] = {}
    for repo in repos:
        mine = [e["id"] for e in impl if e.get("assigned_repo") == repo]
        if not mine:
            continue
        mode = overrides.get(repo, default)
        remaining = [f for f in mine if f not in closed]
        last = _sinks(remaining, after)
        for fid in remaining:
            close = FULL if mode == EVERY_CLOSE or fid in last else AREA
            close_of[fid] = (close, mode, last)
        components.append({
            "repo": repo,
            "mode": mode,
            "features": mine,
            "remaining": remaining,
            "full_suite_at": remaining if mode == EVERY_CLOSE else last,
            "tie": mode == LAST_CLOSE and len(last) > 1,
            "uncovered": (mode == LAST_CLOSE and not remaining
                          and all(closed.get(f) == "abandoned" for f in _sinks(mine, after))),
        })

    features = []
    for entry in graph:
        fid, repo = entry["id"], entry.get("assigned_repo")
        state = closed.get(fid, "open")
        if entry.get("type") != "implementation" or "regen" in entry:
            features.append({"id": fid, "type": entry.get("type"), "assigned_repo": repo,
                             "state": state, "close": None, "stamp": None,
                             "reason": "not a loop feature: no close unit to stamp"})
            continue
        if fid not in close_of:
            features.append({"id": fid, "type": "implementation", "assigned_repo": repo,
                             "state": state, "close": None, "stamp": None,
                             "reason": f"already closed ({state})"})
            continue
        close, mode, last = close_of[fid]
        if mode == EVERY_CLOSE:
            reason = f"{repo} runs the full suite at every close"
        elif close == FULL:
            reason = (f"last close of {repo}" if len(last) == 1
                      else f"tied for the last close of {repo} with {', '.join(f for f in last if f != fid)}")
        else:
            reason = f"a later feature of {repo} closes after it ({', '.join(sorted(last))})"
        features.append({"id": fid, "type": "implementation", "assigned_repo": repo, "state": state,
                         "close": close, "stamp": _stamp(fid, repo, initiative, close, mode, last),
                         "reason": reason})
    return {
        "initiative": initiative,
        "policy": {"full_suite": default, "per_component": overrides},
        "components": components,
        "features": features,
        "warnings": warnings,
        "reclose": RECLOSE_NOTE,
    }


def _sinks(fids: list[str], after: dict[str, set[str]]) -> list[str]:
    """The features of *fids* that no other feature of *fids* comes after."""
    return [f for f in fids if not (after.get(f, set()) & (set(fids) - {f}))]


def closed_features(state_root: Path, fm: dict, *, github: bool = False, registry: Path | None = None) -> dict[str, str]:
    """`{fid: done|abandoned}` from the event log (or GitHub labels with *github*)."""
    initiative = fm["correlation_id"]
    events = status.read_events(state_root, initiative)
    live = status._github_labels(fm, registry) if github and registry is not None else {}
    out = {}
    for entry in fm.get("feature_graph") or fm.get("task_graph") or []:
        fid = entry.get("id")
        label = (live.get(fid) or {}).get("state") if fid in live else None
        if label is None:
            found = status.label_from_events(events, f"{initiative}/{fid}")
            label = found["state"] if found else None
        if label in CLOSED_LABELS:
            out[fid] = CLOSED_LABELS[label]
    return out


def plan_for(state_root: Path, initiative: str, *, github: bool = False) -> dict:
    """`compute` for the registry `features/<initiative>.md` under *state_root*."""
    registry = state_root / "features" / f"{initiative}.md"
    fm, _body = status.read_registry(registry)
    return compute(fm, closed_features(state_root, fm, github=github, registry=registry))


def render_text(plan: dict) -> str:
    lines = [f"{plan['initiative']}  full_suite: {plan['policy']['full_suite']}"]
    for repo, mode in sorted(plan["policy"]["per_component"].items()):
        lines.append(f"  per_component {repo}: {mode}")
    for comp in plan["components"]:
        at = ", ".join(comp["full_suite_at"]) or "-"
        extra = " (tie: each runs it)" if comp["tie"] else ""
        extra += " UNCOVERED: no remaining close runs the full suite" if comp["uncovered"] else ""
        lines.append(f"  {comp['repo']} [{comp['mode']}] full suite at: {at}{extra}")
    lines.append("")
    for f in plan["features"]:
        close = f["close"] or "-"
        lines.append(f"  {f['id']} {f['assigned_repo'] or '?':28} {close:5} {f['reason']}")
    for w in plan["warnings"]:
        lines.append(f"warning: {w}")
    lines.append("")
    lines.append(plan["reclose"])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm verification",
        description="Which feature closes of an initiative run the full suite and which run the "
                    "gate's tests plus nearby areas (registry `verification`). Read only.",
    )
    ap.add_argument("--initiative", metavar="ID", required=True, help="INIT-YYYY-NNNN")
    ap.add_argument("--json", action="store_true", help="print the plan as JSON")
    ap.add_argument("--github", action="store_true",
                    help="read which features are done from GitHub labels (network)")
    ap.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    args = ap.parse_args(argv)
    try:
        state_root = paths.state_root(args.state_root)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if not (state_root / "features" / f"{args.initiative}.md").is_file():
        sys.stderr.write(f"error: no registry features/{args.initiative}.md\n")
        return 2
    plan = plan_for(state_root, args.initiative, github=args.github)
    if args.json:
        sys.stdout.write(json.dumps(plan, indent=2) + "\n")
    else:
        sys.stdout.write(render_text(plan))
    return 0


if __name__ == "__main__":
    sys.exit(main())
