"""`specfuse qa`: mechanical checks for the QA role.

`specfuse qa plan check <plan> --spec <openapi file or specs root>` checks every
structured step of a test plan against the OpenAPI spec (#227): the route and method
exist, each asserted status is one the operation declares, each asserted body path
resolves in the response schema for that status, and each precondition names a fixture
or an earlier step of the plan. `qa-authoring` runs it before `test_plan_authored`;
`plan-review` and CI can run the same command. Read only. The checks are in
`specfuse.orchestrator.plan_check`; the output contract is `docs/qa-plan-check.md`.

Exit codes: 0 no findings (warnings allowed), 1 findings, 2 the plan or the spec
cannot be read.

`main` is the target the umbrella `specfuse` command dispatches `specfuse qa` to, so
its dotted path is public API. `specfuse pm qa ...` forwards here as well.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from specfuse.orchestrator import plan_check

_PROG = "specfuse qa"


def _line(kind: str, item: plan_check.Item) -> str:
    where = item.test_id or "plan"
    if item.step:
        where += f" / {item.step}"
    if kind == "warning":
        return f"  warning: {where}: not checked: {item.reason}"
    return f"  finding: {where}: [{item.check}] {item.reason}"


def _plan_check(args: argparse.Namespace) -> int:
    try:
        plan = plan_check.load_plan(Path(args.plan))
        specs = plan_check.load_specs([Path(s) for s in args.spec])
    except plan_check.InputError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    report = plan_check.check_plan(plan, specs)
    spec_files = [str(p) for p in specs.roots]
    if args.json:
        print(json.dumps({
            "plan": str(args.plan),
            "specs": spec_files,
            "ok": not report.findings,
            "tests": report.tests,
            "steps": report.steps,
            "steps_checked": report.steps_checked,
            "findings": [asdict(f) for f in report.findings],
            "warnings": [asdict(w) for w in report.warnings],
        }, indent=2))
    else:
        print(f"plan: {args.plan}  (specs: {', '.join(spec_files)})")
        for f in report.findings:
            print(_line("finding", f))
        for w in report.warnings:
            print(_line("warning", w))
        counts = (f"{report.steps_checked} step(s) checked in {report.tests} test(s), "
                  f"{len(report.warnings)} not checked")
        if report.findings:
            print(f"{len(report.findings)} finding(s), {counts}: do not emit test_plan_authored")
        else:
            print(f"ok: {counts}")
    return 1 if report.findings else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=_PROG, description="Mechanical checks for the QA role.")
    groups = ap.add_subparsers(dest="group", required=True)
    plan = groups.add_parser("plan", help="test plans")
    commands = plan.add_subparsers(dest="command", required=True)
    chk = commands.add_parser(
        "check",
        help="check every step of a test plan against the OpenAPI spec (read only)",
        description="Check a test plan's structured steps against the OpenAPI spec: route and "
                    "method, asserted statuses, asserted body paths, preconditions. Exit 0 with no "
                    "findings, 1 with findings, 2 when the plan or the spec cannot be read.",
    )
    chk.add_argument("plan", metavar="PLAN",
                     help="the plan: a .md file with YAML frontmatter, or a YAML/JSON file")
    chk.add_argument("--spec", action="append", required=True, metavar="PATH",
                     help="an OpenAPI file, or a specs root searched for OpenAPI files; repeatable")
    chk.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)
    return _plan_check(args)


if __name__ == "__main__":
    raise SystemExit(main())
