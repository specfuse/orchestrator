# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""What an initiative owes before it is `done` (#274).

Work shipped without its test plan, its product doc or an end-to-end journey, and nothing
noticed: `done` meant every feature in the graph was done, and the graph only held what the
decomposition happened to plan. So an initiative records, at intake, an **assurance tier**;
the tier names the deliverables it **owes**; decomposition plans a closing feature for each
(`delivers:` on the graph entry); plan review shows what is not covered; and `done` is refused
while an owed item is neither delivered nor waived in a person's words.

On the registry:

    assurance:
      tier: full                    # a tier of project/planning.yml (or the defaults below)
      owed: [test_plan, ...]        # optional: the tier's list, plus anything added; dropping
                                    #   one of the tier's items takes a waiver
      delivered:                    # owed items produced outside the graph
        - item: product_doc
          ref: acme/specs#88        # a pull request, an issue, a path: where it is
      waivers:                      # a person's decision not to deliver one, in their words
        - item: e2e_journey
          by: "Dana (product owner)"
          at: "2026-12-10"
          reason: "covered by the API scenario suite until UI tests can be generated"
          answer_ref: "INIT-2026-0040#needs_human/e2e"   # optional: where they said it

and on the closing feature of the graph:

    - id: F07
      type: qa_authoring
      delivers: [test_plan]

The tiers are the project's, under `assurance.tiers` in `project/planning.yml`; without them:

    full:    scenarios, product_doc, test_plan, e2e_journey, test_execution, explainer
    light:   scenarios, product_doc, test_plan, explainer
    minimal: (nothing)

`assurance.required: true` in the same file makes a tier mandatory before plan approval;
otherwise an initiative with no `assurance` block owes nothing (projects that do not use it
see no change).

An owed item is **met** when it is waived, recorded as delivered, or delivered by a graph entry
that is done. Before that it is **planned** (an entry delivers it) or **missing**.

    specfuse pm assurance [--initiative ID] [--json] [--state-root PATH]

Exit codes: 0 every initiative shown has nothing missing; 1 something owed has no plan, a
waiver is malformed, or a tier is unknown; 2 usage error.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from specfuse.orchestrator import ids, paths

CONFIG = Path("project") / "planning.yml"
DEFAULT_TIERS: dict[str, tuple[str, ...]] = {
    "full": ("scenarios", "product_doc", "test_plan", "e2e_journey", "test_execution", "explainer"),
    "light": ("scenarios", "product_doc", "test_plan", "explainer"),
    "minimal": (),
}
WAIVER_KEYS = ("item", "by", "at", "reason")
SECTION = "Assurance"


@dataclass
class Policy:
    tiers: dict[str, tuple[str, ...]] = field(default_factory=lambda: dict(DEFAULT_TIERS))
    required: bool = False


def load_policy(state_root: Path) -> tuple[Policy, list[str]]:
    """(policy, problems) from `project/planning.yml`'s `assurance` section; defaults when absent."""
    path = Path(state_root) / CONFIG
    if not path.is_file():
        return Policy(), []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return Policy(), [f"{CONFIG} is not valid YAML ({str(exc).splitlines()[0]}); the default tiers apply"]
    section = data.get("assurance") if isinstance(data, dict) else None
    if section is None:
        return Policy(), []
    if not isinstance(section, dict):
        return Policy(), [f"{CONFIG}: `assurance` is not a mapping; the default tiers apply"]
    problems: list[str] = []
    tiers = dict(DEFAULT_TIERS)
    raw = section.get("tiers")
    if raw is not None:
        if not isinstance(raw, dict) or not raw:
            problems.append(f"{CONFIG}: `assurance.tiers` is not a mapping of tier: [items]; the default tiers apply")
        else:
            tiers = {}
            for name, items in raw.items():
                if not isinstance(items, list) or not all(isinstance(i, str) and i for i in items):
                    problems.append(f"{CONFIG}: tier `{name}` is not a list of item names; it is left out")
                    continue
                tiers[str(name)] = tuple(items)
    return Policy(tiers=tiers, required=bool(section.get("required", False))), problems


def _graph(fm: dict) -> list[dict]:
    graph = fm.get("feature_graph") or fm.get("task_graph") or []
    return [e for e in graph if isinstance(e, dict)]


def waiver_problems(waiver: object) -> list[str]:
    if not isinstance(waiver, dict):
        return ["a waiver is not a mapping"]
    missing = [k for k in WAIVER_KEYS if not str(waiver.get(k) or "").strip()]
    return [f"the waiver of `{waiver.get('item') or '?'}` has no {', '.join(missing)}: a waiver names the item, "
            "who decided, when, and why, in their words"] if missing else []


def evaluate(fm: dict, policy: Policy, done: set[str] | None = None) -> dict:
    """`{tier, owed: [{item, status, by}], findings: [str], warnings: [str]}` for one registry.

    *done* is the set of graph ids (`FNN`) that are done; None when unknown (plan time), in
    which case an item delivered by an entry is `planned`, never `met`."""
    block = fm.get("assurance")
    out: dict = {"tier": None, "owed": [], "findings": [], "warnings": []}
    if block is None:
        if policy.required:
            out["findings"].append("no assurance tier recorded: `assurance.tier` on the registry is "
                                   f"required by {CONFIG} (one of {', '.join(policy.tiers)})")
        return out
    if not isinstance(block, dict):
        out["findings"].append("`assurance` is not a mapping (tier, owed, delivered, waivers)")
        return out
    tier = block.get("tier")
    out["tier"] = tier
    if tier not in policy.tiers:
        out["findings"].append(f"assurance tier `{tier}` is not one of {', '.join(policy.tiers)}")
        return out
    tier_items = list(policy.tiers[tier])
    owed = list(block.get("owed") or tier_items)
    waivers = {}
    for w in block.get("waivers") or []:
        problems = waiver_problems(w)
        out["findings"].extend(problems)
        if not problems:
            waivers[w["item"]] = w
    for item in tier_items:
        if item not in owed and item not in waivers:
            out["findings"].append(f"`{item}` is owed by tier `{tier}` but missing from `assurance.owed`: "
                                   "dropping it takes a waiver in the deciding person's words")
            owed.append(item)
    delivered = {d.get("item"): d for d in block.get("delivered") or [] if isinstance(d, dict)}
    for item, d in delivered.items():
        if not str(d.get("ref") or "").strip():
            out["findings"].append(f"`{item}` is recorded as delivered with no `ref` saying where it is")
    by_entry: dict[str, list[str]] = {}
    for entry in _graph(fm):
        for item in entry.get("delivers") or []:
            by_entry.setdefault(item, []).append(str(entry.get("id")))
            if item not in owed:
                out["warnings"].append(f"{entry.get('id')} delivers `{item}`, which the initiative does not owe")
    for item in owed:
        if item in waivers:
            row = {"item": item, "status": "waived", "by": waivers[item]["by"]}
        elif item in delivered and str(delivered[item].get("ref") or "").strip():
            row = {"item": item, "status": "met", "by": delivered[item]["ref"]}
        elif item in by_entry:
            entries = by_entry[item]
            met = done is not None and any(e in done for e in entries)
            row = {"item": item, "status": "met" if met else "planned", "by": ", ".join(entries)}
        else:
            row = {"item": item, "status": "missing", "by": None}
        out["owed"].append(row)
    return out


def unmet(fm: dict, policy: Policy, done: set[str]) -> list[dict]:
    """The owed rows that are not met or waived, given the graph ids that are done."""
    return [r for r in evaluate(fm, policy, done)["owed"] if r["status"] not in ("met", "waived")]


def done_from_events(initiative: str, events: list[dict], graph: list[dict]) -> set[str]:
    """Graph ids whose last recorded label is `state:done` (the offline view)."""
    from specfuse.orchestrator import status  # status imports this module's callers, not this

    done = set()
    for entry in graph:
        fid = str(entry.get("id"))
        last = status.label_from_events(events, f"{initiative}/{fid}")
        if last and last.get("state") == "state:done":
            done.add(fid)
    return done


def check_graph(fm: dict, policy: Policy, *, approval: bool) -> tuple[dict, list[str], list[str]]:
    """For `specfuse pm evidence`: (report, findings, warnings). A missing item or a missing
    tier is a warning before approval and a finding with it; a malformed block always a finding."""
    report = evaluate(fm, policy)
    findings, warnings = list(report["findings"]), list(report["warnings"])
    for row in report["owed"]:
        if row["status"] == "missing":
            msg = (f"`{row['item']}` is owed (tier `{report['tier']}`) and nothing delivers it: plan a "
                   "closing feature with `delivers: [" + row["item"] + "]`, record it as delivered with a "
                   "`ref`, or record the deciding person's waiver")
            (findings if approval else warnings).append(msg if approval else f"{msg} (required at approval)")
    if not approval:
        tier_missing = [f for f in findings if f.startswith("no assurance tier")]
        for f in tier_missing:
            findings.remove(f)
            warnings.append(f"{f} (required at approval)")
    return report, findings, warnings


def render_section(report: dict) -> str:
    """The plan's "Assurance" section."""
    if not report.get("tier"):
        return f"## {SECTION}\n\nNo assurance tier recorded.\n"
    lines = [f"## {SECTION}", "", f"Tier: `{report['tier']}`.", "", "| Owed | Status | By |", "|---|---|---|"]
    for row in report["owed"]:
        lines.append(f"| `{row['item']}` | {row['status']} | {row['by'] or '—'} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="specfuse pm assurance",
                                 description="What each initiative owes before done, and where each item stands (#274).")
    ap.add_argument("--initiative", metavar="ID")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--state-root", metavar="PATH")
    args = ap.parse_args(argv)
    try:
        root = paths.state_root(args.state_root)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    policy, problems = load_policy(root)
    for p in problems:
        sys.stderr.write(f"warning: {p}\n")
    from specfuse.orchestrator import status

    regs = ids.registry_paths(root / "features")
    if args.initiative:
        regs = [p for p in regs if p.stem == args.initiative]
        if not regs:
            sys.stderr.write(f"error: no registry features/{args.initiative}.md\n")
            return 2
    views, bad = [], False
    for path in regs:
        fm, _ = status.read_registry(path)
        if fm.get("state") in ("abandoned",):
            continue
        done = done_from_events(path.stem, status.read_events(root, path.stem), _graph(fm))
        report = evaluate(fm, policy, done)
        report["initiative"] = path.stem
        report["state"] = fm.get("state")
        views.append(report)
        bad = bad or bool(report["findings"]) or any(r["status"] == "missing" for r in report["owed"])
    if args.json:
        print(json.dumps(views, indent=2))
    else:
        for v in views:
            if v["tier"] is None and not v["findings"]:
                print(f"{v['initiative']} ({v['state']}): no assurance tier")
                continue
            print(f"{v['initiative']} ({v['state']}): tier {v['tier']}")
            for row in v["owed"]:
                print(f"  {row['item']:<16} {row['status']:<8} {row['by'] or ''}")
            for f in v["findings"]:
                print(f"  ! {f}")
            for w in v["warnings"]:
                print(f"  warning: {w}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
