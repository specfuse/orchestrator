#
# Copyright 2026 Specfuse contributors.
#
"""`specfuse pm evidence`: what each implementation feature found on its repo's default branch (#223).

A graph built from the handoff manifest says how the spec changed. It does not say what the
component already ships: one initiative planned 13 features of which 6 asked for behaviour
the default branch had carried for weeks, and nobody noticed before issue-drafting. So
`task-decomposition` looks in the assigned repo's default branch for every candidate
implementation feature and records what it found on the graph entry:

    feature_graph:
      - id: F01
        type: implementation
        depends_on: []
        assigned_repo: acme/api
        main_evidence:
          status: exists                 # exists | partial | not-found
          commit: f35d0533f              # the default-branch commit that was read
          branch: main                   # optional; the default branch's name when not main
          paths:                         # required for exists and partial
            - src/Widgets/ExportHandler.cs
          searched: "git grep -i 'WidgetExport'"   # required for not-found
          approach: validate-and-pin     # validate-and-pin | build
          note: "CSV quoting is missing" # required for partial: what is not there

`exists` means the behaviour is on the default branch: the feature is a validate-and-pin
feature (find or add the test that proves each behaviour against the current spec, fix the
gaps), never a build feature. `not-found` is the explicit "not found on main" statement,
with what was searched; the feature is a build feature. `partial` is in between and says
what is missing.

This command checks that record and renders it as the plan's "How the graph was derived"
section. `--check` exits 1 when an implementation feature has no evidence, or evidence that
is incomplete or contradicts its approach, **while the plan is not yet approved** (registry
state `planning` or `plan_review`). A plan approved before the field existed is reported
and not refused; `--strict` refuses whatever the state. `--from-plan` reads the graph from
the plan file's fenced YAML block (what plan-review Phase B re-ingests) and also wants the
plan's "How the graph was derived" to name each implementation feature. `--clone
owner/repo=PATH` confirms, in a local clone, that the commit is on the default branch and
that each path exists at it.

The same command checks the environment of QA-execution and live-host features (#224,
`specfuse.orchestrator.environment`): a `qa_execution` entry, and any entry that names an
`environment` or declares `preflight` checks, must say what it needs from the host, the auth
(and the identity provider) and the data setup, whether each exists today, and how the plan
resolves a piece that does not. `--check` refuses a plan not yet approved in which one does
not, or names a preflight check `project/preflight.yml` does not declare; `--markdown` also
prints the plan's "Environment" section; `--from-plan` also wants that section to name each
such feature. One command, because plan-review asks both questions at the same two points.

It also checks how each feature's close is judged (#225, `specfuse.orchestrator.close_judge`):
an entry whose `environment.host` is needed must carry `close_judge` (`mode: default |
human-proof | disabled`), a mode other than `default` needs a `reason`, and an `answer_ref`
must name an answered `needs_human` item of this initiative (a standing authorization is
refused). `--approval`, run just before the human approves the plan, also refuses a mode other
than `default` that has no `answer_ref` yet; before that it is a warning. `--markdown` prints
the plan's "Close judge" section, and `--from-plan` wants it to name each such feature.

And it shows the size of each implementation feature against the project's bound (#226,
`specfuse.orchestrator.feature_size`): the entry's `size` estimate (`work_units`, `gates`),
the bound of `project/planning.yml` (12 work units and 2 gates when unset). A feature above
the bound that the human has not accepted (`size.accepted.reason`) is a warning, and a
refusal with `--approval`; a missing estimate is only a warning; a feature above the bound
that others depend on is flagged, because each of them waits for the whole of it. `--markdown`
prints the plan's "Feature size" section last; `--from-plan` wants it to name each
implementation feature by the time the plan is approved.
It also checks that a regeneration gates the features that need it (#228,
`specfuse.orchestrator.regen`): a feature that names regenerated groups in `needs_regen` must
depend on a `regen` entry of its repo that regenerates them. `--check` refuses a plan not yet
approved in which one does not; `--markdown` prints the plan's "Regeneration" section when the
graph has such entries; `--from-plan` wants that section to name each of them. A `regen` entry
carries no `main_evidence`: it builds no behaviour the default branch could already hold.

Read only; offline (a clone is read, never fetched).

Usage:
    specfuse pm evidence --initiative INIT-2026-0035 --check
    specfuse pm evidence --initiative INIT-2026-0035 --markdown
    specfuse pm evidence --initiative INIT-2026-0035 --check --from-plan --clone acme/api=../api
    specfuse pm evidence --initiative INIT-2026-0035 --check --from-plan --approval
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

from specfuse.orchestrator import (
    assurance,
    close_judge,
    environment,
    feature_size,
    paths,
    regen,
    registry_history,
    status,
)

FIELD = "main_evidence"
EXISTS = "exists"
PARTIAL = "partial"
NOT_FOUND = "not-found"
STATUSES = (EXISTS, PARTIAL, NOT_FOUND)
VALIDATE_AND_PIN = "validate-and-pin"
BUILD = "build"
APPROACHES = (VALIDATE_AND_PIN, BUILD)
SECTION = "How the graph was derived"
# The plan is not approved yet in these states; an absent state is read the same way.
ENFORCED_STATES = ("planning", "plan_review")

_COMMIT = re.compile(r"^[0-9a-f]{7,40}$")
_GRAPH_HEADING = re.compile(r"^##\s+(?:Task|Feature) graph\s*$", re.MULTILINE)
_FENCE = re.compile(r"^```ya?ml\s*\n(.*?)^```\s*$", re.MULTILINE | re.DOTALL)
_HEADING = re.compile(r"^(#{1,6})\s+\S", re.MULTILINE)


def graph_of(fm: dict) -> list[dict]:
    return [e for e in (fm.get("feature_graph") or fm.get("task_graph") or [])
            if isinstance(e, dict) and e.get("id")]


def plan_graph(plan_text: str) -> dict:
    """The mapping in the fenced YAML block under the plan's `## Task graph` / `## Feature graph`."""
    heading = _GRAPH_HEADING.search(plan_text)
    if not heading:
        raise ValueError("the plan file has no `## Task graph` or `## Feature graph` heading")
    fence = _FENCE.search(plan_text, heading.end())
    if not fence:
        raise ValueError("no fenced YAML block under the plan's graph heading")
    block = yaml.safe_load(fence.group(1))
    if not isinstance(block, dict):
        raise ValueError("the plan's graph block is not a YAML mapping")
    return block


def plan_section(plan_text: str, title: str) -> str | None:
    """The text of the plan section titled *title*, or None when the plan has none.

    A heading of any level or a bold paragraph lead (`**How the graph was derived.**`) starts
    it. It ends at the next heading of the same or a higher level (the next `##` or higher
    for the bold form).
    """
    start = re.search(rf"^(?:(?P<hashes>#{{1,6}})\s+{re.escape(title)}\b.*$|\*\*{re.escape(title)}\.?\*\*.*$)",
                      plan_text, re.MULTILINE | re.IGNORECASE)
    if not start:
        return None
    level = len(start.group("hashes") or "##")
    for nxt in _HEADING.finditer(plan_text, start.end()):
        if len(nxt.group(1)) <= level:
            return plan_text[start.start():nxt.start()]
    return plan_text[start.start():]


def derivation_section(plan_text: str) -> str | None:
    """The text of the plan's "How the graph was derived", or None when it has none."""
    return plan_section(plan_text, SECTION)


def _problems(ev) -> list[str]:
    """What is wrong with one `main_evidence` value; empty when it is complete."""
    if not isinstance(ev, dict):
        return [f"`{FIELD}` must be a mapping (status, commit, paths or searched, approach)"]
    out = []
    st = ev.get("status")
    if st not in STATUSES:
        out.append(f"`status` must be one of {', '.join(STATUSES)}")
    commit = ev.get("commit")
    if not isinstance(commit, str) or not _COMMIT.match(commit):
        out.append("`commit` must be the default-branch commit that was read (7 to 40 hex digits)")
    found = ev.get("paths")
    if st in (EXISTS, PARTIAL) and not (isinstance(found, list) and found
                                        and all(isinstance(p, str) and p for p in found)):
        out.append(f"status `{st}` needs `paths`: where the behaviour is on the default branch")
    if st == PARTIAL and not ev.get("note"):
        out.append("status `partial` needs a `note` saying what is not there yet")
    if st == NOT_FOUND and not ev.get("searched"):
        out.append("status `not-found` needs `searched`: what was looked for and how")
    approach = ev.get("approach")
    if approach not in APPROACHES:
        out.append(f"`approach` must be one of {', '.join(APPROACHES)}")
    elif st == EXISTS and approach != VALIDATE_AND_PIN:
        out.append("the behaviour exists on the default branch, so the feature is "
                   f"`{VALIDATE_AND_PIN}` (prove each behaviour with a test, fix gaps), not `{approach}`")
    elif st == NOT_FOUND and approach != BUILD:
        out.append(f"nothing was found on the default branch, so the feature is `{BUILD}`, "
                   f"not `{approach}`")
    return out


def _git(clone: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(clone), *args], capture_output=True, text=True, check=False)


def _default_ref(clone: Path, branch: str | None) -> str | None:
    """A ref in *clone* naming the default branch: the remote's when there is one."""
    candidates = [f"refs/remotes/origin/{branch}", f"refs/heads/{branch}"] if branch else [
        "refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master",
        "refs/heads/main", "refs/heads/master"]
    for ref in candidates:
        if _git(clone, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode == 0:
            return ref
    return None


def _verify(ev: dict, clone: Path) -> tuple[list[str], list[str]]:
    """(problems, warnings) from reading *clone* for one complete evidence value."""
    commit = ev["commit"]
    if _git(clone, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}").returncode != 0:
        return [f"commit {commit} is not in the clone {clone} (fetch it, or correct the commit)"], []
    problems, warnings = [], []
    ref = _default_ref(clone, ev.get("branch"))
    if ref is None:
        warnings.append(f"could not find the default branch in {clone}; "
                        f"commit {commit} was not checked against it")
    elif _git(clone, "merge-base", "--is-ancestor", commit, ref).returncode != 0:
        problems.append(f"commit {commit} is not on the default branch ({ref}) of the clone {clone}")
    for path in ev.get("paths") or []:
        if _git(clone, "cat-file", "-e", f"{commit}:{path}").returncode != 0:
            problems.append(f"path {path} does not exist at commit {commit}")
    return problems, warnings


def check(fm: dict, *, plan_text: str | None = None, clones: dict[str, Path] | None = None,
          strict: bool = False, preflight_checks: set[str] | None = None,
          approval: bool = False, size_bound: feature_size.Bound | None = None,
          assurance_policy: assurance.Policy | None = None) -> dict:
    """The evidence report for a registry front matter.

    With *plan_text*, the graph is read from the plan file's YAML block instead of the
    registry, and the plan's "How the graph was derived" must name every implementation
    feature. *clones* maps `owner/repo` to a local clone to verify against. Returns
    `{initiative, state, enforced, approval, ok, source, features[], environment[],
    close_judge[], size[], size_bound, findings[], warnings[]}`; `ok` is False only when the
    check is enforced and there is a finding. `regen[]` is also returned: one row per regen
    entry and per entry that needs regenerated groups (#228, `regen.check_graph`).

    `environment` has one row per QA-execution or live-host entry (#224,
    `environment.check_graph`); *preflight_checks* are the check names
    `project/preflight.yml` declares, compared with each entry's `preflight` (None skips it).

    `close_judge` has one row per entry that names a judge mode or needs a live host (#225,
    `close_judge.check_graph`). An `answer_ref` is resolved in *fm*, the registry, also when
    the graph comes from the plan. With *approval*, a mode other than `default` must carry one.

    `size` has one row per implementation entry (#226, `feature_size.check_graph`), measured
    against *size_bound* (the project's, `feature_size.load_bound`; None is the default of 12
    work units and 2 gates). A feature above the bound and not accepted is a warning, and a
    finding with *approval*; so is, with a plan, a "Feature size" section that does not name it.
    """
    clones = clones or {}
    state = fm.get("state")
    enforced = strict or state is None or state in ENFORCED_STATES
    findings: list[dict] = []
    warnings: list[str] = []

    def finding(fid: str | None, message: str) -> None:
        findings.append({"feature": fid, "message": message})

    source = "registry"
    graph = graph_of(fm)
    section = None
    if plan_text is not None:
        source = "plan"
        try:
            graph = graph_of(plan_graph(plan_text))
        except (ValueError, yaml.YAMLError) as exc:
            finding(None, f"plan file: {exc}")
            graph = []
        section = derivation_section(plan_text)
        if section is None:
            finding(None, f'the plan has no "{SECTION}" section: it is where the evidence for '
                          "each implementation feature is shown (`specfuse pm evidence --markdown`)")

    features = []
    for entry in graph:
        if entry.get("type") != "implementation" or regen.is_regen(entry):
            continue  # a regen entry builds no behaviour the default branch could carry (#228)
        fid, repo = entry["id"], entry.get("assigned_repo")
        ev = entry.get(FIELD)
        row = {"id": fid, "assigned_repo": repo,
               "status": ev.get("status") if isinstance(ev, dict) else None,
               "approach": ev.get("approach") if isinstance(ev, dict) else None,
               "commit": ev.get("commit") if isinstance(ev, dict) else None,
               "paths": list(ev.get("paths") or []) if isinstance(ev, dict) else [],
               "verified": False}
        features.append(row)
        if ev is None:
            finding(fid, f"{fid} ({repo}): implementation feature has no evidence from the default "
                         f"branch of {repo}. Record `{FIELD}` on the entry: a path and commit where "
                         "the behaviour is, or status `not-found` with what was searched")
            continue
        problems = _problems(ev)
        if not problems and repo in clones:
            problems, extra = _verify(ev, clones[repo])
            warnings.extend(f"{fid} ({repo}): {w}" for w in extra)
            row["verified"] = not problems and not extra
        for problem in problems:
            finding(fid, f"{fid} ({repo}): {problem}")
        if section is not None and not re.search(rf"\b{re.escape(fid)}\b", section):
            finding(fid, f'{fid} ({repo}): the plan\'s "{SECTION}" does not name {fid}; show its '
                         "evidence there (`specfuse pm evidence --markdown`)")

    pinned: dict[str, list[str]] = {}
    for row in features:
        if row["approach"] == VALIDATE_AND_PIN:
            pinned.setdefault(row["assigned_repo"], []).append(row["id"])
    for repo, fids in pinned.items():
        if len(fids) > 1:
            warnings.append(f"{repo} has {len(fids)} validate-and-pin features ({', '.join(fids)}): "
                            "where behaviour already exists, plan one validate-and-pin feature for "
                            "the repo, not one per surface, unless they cannot be proven together")

    # The environment of QA-execution and live-host features (#224).
    env_rows, env_findings, env_warnings = environment.check_graph(
        graph, preflight_checks=preflight_checks)
    for fid, message in env_findings:
        finding(fid, message)
    warnings.extend(env_warnings)
    if plan_text is not None and env_rows:
        env_section = plan_section(plan_text, environment.SECTION)
        if env_section is None:
            finding(None, f'the plan has no "{environment.SECTION}" section: it is where the host, '
                          "auth and data setup of each QA-execution or live-host feature are shown "
                          "(`specfuse pm evidence --markdown`)")
        else:
            for row in env_rows:
                if not re.search(rf"\b{re.escape(row['id'])}\b", env_section):
                    finding(row["id"], f'{row["id"]} ({row["assigned_repo"]}): the plan\'s '
                                       f'"{environment.SECTION}" does not name {row["id"]}; show its '
                                       "environment there (`specfuse pm evidence --markdown`)")

    # How each live-host or long-suite feature's close is judged (#225).
    judge_rows, judge_findings, judge_warnings = close_judge.check_graph(
        graph, initiative=fm.get("correlation_id"), history=registry_history.view(fm),
        approval=approval)
    for fid, message in judge_findings:
        finding(fid, message)
    warnings.extend(judge_warnings)
    if plan_text is not None and judge_rows:
        judge_section = plan_section(plan_text, close_judge.SECTION)
        if judge_section is None:
            finding(None, f'the plan has no "{close_judge.SECTION}" section: it is where the judge '
                          "mode of each live-host or long-suite feature is shown "
                          "(`specfuse pm evidence --markdown`)")
        else:
            for row in judge_rows:
                if not re.search(rf"\b{re.escape(row['id'])}\b", judge_section):
                    finding(row["id"], f'{row["id"]} ({row["assigned_repo"]}): the plan\'s '
                                       f'"{close_judge.SECTION}" does not name {row["id"]}; show its '
                                       "judge mode there (`specfuse pm evidence --markdown`)")

    # The size of each implementation feature against the project's bound (#226).
    bound = size_bound or feature_size.Bound()
    size_rows, size_findings, size_warnings = feature_size.check_graph(
        graph, initiative=fm.get("correlation_id"), history=registry_history.view(fm),
        bound=bound, approval=approval, enforced=enforced)
    for fid, message in size_findings:
        finding(fid, message)
    warnings.extend(size_warnings)
    if plan_text is not None and size_rows:
        # Shown before it is required: a warning until the plan is put forward for approval.
        def owed(fid: str | None, message: str) -> None:
            if approval:
                finding(fid, message)
            else:
                warnings.append(f"{message} (required at approval: `--approval`)")

        size_section = plan_section(plan_text, feature_size.SECTION)
        if size_section is None:
            owed(None, f'the plan has no "{feature_size.SECTION}" section: it is where the '
                       "estimated size of each implementation feature is shown against the "
                       "project's bound (`specfuse pm evidence --markdown`)")
        else:
            for row in size_rows:
                if not re.search(rf"\b{re.escape(row['id'])}\b", size_section):
                    owed(row["id"], f'{row["id"]} ({row["assigned_repo"]}): the plan\'s '
                                    f'"{feature_size.SECTION}" does not name {row["id"]}; show '
                                    "its size there (`specfuse pm evidence --markdown`)")
    # What the initiative owes before done (#274): the tier is on the registry, the closing
    # features (`delivers`) on the graph, which may be the plan's.
    assurance_report, a_findings, a_warnings = assurance.check_graph(
        {**fm, "feature_graph": graph}, assurance_policy or assurance.Policy(), approval=approval)
    for message in a_findings:
        finding(None, message)
    warnings.extend(a_warnings)
    if plan_text is not None and assurance_report.get("tier"):
        a_section = plan_section(plan_text, assurance.SECTION)
        if a_section is None:
            message = (f'the plan has no "{assurance.SECTION}" section: it is where the tier and each '
                       "owed item, with what delivers it, are shown (`specfuse pm evidence --markdown`)")
            if approval:
                finding(None, message)
            else:
                warnings.append(f"{message} (required at approval: `--approval`)")
    # A regeneration gates the features that need it (#228).
    regen_rows, regen_findings, regen_warnings = regen.check_graph(graph)
    for fid, message in regen_findings:
        finding(fid, message)
    warnings.extend(regen_warnings)
    if plan_text is not None and regen_rows:
        regen_section = plan_section(plan_text, regen.SECTION)
        if regen_section is None:
            finding(None, f'the plan has no "{regen.SECTION}" section: it is where each regen '
                          "entry, its acceptance and the features that wait for it are shown "
                          "(`specfuse pm evidence --markdown`)")
        else:
            for row in regen_rows:
                if not re.search(rf"\b{re.escape(row['id'])}\b", regen_section):
                    finding(row["id"], f'{row["id"]} ({row["assigned_repo"]}): the plan\'s '
                                       f'"{regen.SECTION}" does not name {row["id"]}; show it '
                                       "there (`specfuse pm evidence --markdown`)")

    return {
        "initiative": fm.get("correlation_id"),
        "state": state,
        "enforced": enforced,
        "approval": approval,
        "ok": not (enforced and findings),
        "source": source,
        "features": features,
        "environment": env_rows,
        "close_judge": judge_rows,
        "size": size_rows,
        "size_bound": bound.to_json(),
        "regen": regen_rows,
        "assurance": assurance_report,
        "findings": findings,
        "warnings": warnings,
    }


def _line(entry: dict) -> str:
    fid, repo, ev = entry["id"], entry.get("assigned_repo"), entry.get(FIELD)
    if not isinstance(ev, dict):
        return f"- **{fid}** (`{repo}`): no evidence recorded."
    branch = ev.get("branch") or "main"
    commit = f"`{ev.get('commit')}`"
    found = ", ".join(f"`{p}`" for p in ev.get("paths") or []) or "no path recorded"
    head = f"- **{fid}** (`{repo}`, {ev.get('approach') or 'approach not recorded'}): "
    st = ev.get("status")
    if st == NOT_FOUND:
        body = f"not found on {branch} at {commit}; searched: {ev.get('searched') or 'not recorded'}."
    elif st == PARTIAL:
        body = f"partly on {branch} at {commit}: {found}."
    else:
        body = f"exists on {branch} at {commit}: {found}."
    note = str(ev.get("note") or "").strip()
    return head + body + (f" {note}" if note else "")


def render_section(fm: dict) -> str:
    """The plan's "How the graph was derived" section, from the graph's `main_evidence`."""
    lines = [f"## {SECTION}", "",
             "Each implementation feature was checked against its repo's default branch before it "
             "was planned (#223). Where the behaviour is already there, the feature validates and "
             "pins it instead of building it.", ""]
    impl = [e for e in graph_of(fm) if e.get("type") == "implementation" and not regen.is_regen(e)]
    lines.extend(_line(e) for e in impl)
    if not impl:
        lines.append("No implementation feature in the graph.")
    return "\n".join(lines) + "\n"


def render_text(report: dict) -> str:
    how = "enforced" if report["enforced"] else (
        f"not enforced: the plan was approved (state {report['state']}); --strict enforces")
    lines = [f"{report['initiative']}  default-branch evidence, from the {report['source']} ({how})"]
    for f in report["features"]:
        what = f"{f['status']} @ {f['commit']}, {f['approach']}" if f["status"] else "no evidence"
        mark = " (verified in clone)" if f["verified"] else ""
        lines.append(f"  {f['id']} {f['assigned_repo'] or '?':28} {what}{mark}")
    if not report["features"]:
        lines.append("  no implementation feature in the graph")
    for row in report.get("environment") or []:
        if not row["recorded"]:
            what = "no environment"
        else:
            parts = []
            for name, piece in row["pieces"].items():
                if piece is None:
                    parts.append(f"{name} not recorded")
                elif not piece["needed"]:
                    parts.append(f"{name} not needed")
                else:
                    parts.append(f"{name} {'exists' if piece['exists'] else 'missing'}")
            what = "environment: " + ", ".join(parts)
        checks = f"; preflight: {', '.join(row['preflight'])}" if row["preflight"] else ""
        lines.append(f"  {row['id']} {row['assigned_repo'] or '?':28} {what}{checks}")
    for row in report.get("close_judge") or []:
        what = f"close judge: {row['mode']}" if row["mode"] else "close judge: not settled"
        if row["mode"] and row["mode"] != close_judge.DEFAULT:
            what += (f", answered in {row['answer_ref']}" if row["confirmed"]
                     else ", the human's answer is owed")
        lines.append(f"  {row['id']} {row['assigned_repo'] or '?':28} {what}")
    if report.get("size"):
        bound = feature_size.Bound(**report["size_bound"])
        for row in report["size"]:
            lines.append(f"  {row['id']} {row['assigned_repo'] or '?':28} "
                         f"size: {feature_size.describe(row, bound)}")
    for row in report.get("regen") or []:
        if row["role"] == "regen":
            via = f" via {row['pr']}" if row["pr"] else ""
            what = (f"regen: {', '.join(row['groups']) or '?'} @ {row['specs_ref'] or '?'}{via}; "
                    f"gates {', '.join(row['gates']) or 'nothing'}")
        else:
            what = (f"needs regen: {', '.join(row['groups']) or '?'}; waits for "
                    f"{', '.join(row['gated_by']) or 'no regen entry'}")
        lines.append(f"  {row['id']} {row['assigned_repo'] or '?':28} {what}")
    for w in report["warnings"]:
        lines.append(f"warning: {w}")
    if report["findings"] and not report["enforced"]:
        lines.extend(f"note: {f['message']}" for f in report["findings"])
    return "\n".join(lines) + "\n"


def _clones(values: list[str]) -> dict[str, Path]:
    out = {}
    for value in values:
        repo, sep, path = value.partition("=")
        if not sep or "/" not in repo or not path:
            raise ValueError(f"--clone wants owner/repo=PATH, got {value!r}")
        if not Path(path).is_dir():
            raise ValueError(f"--clone {repo}: {path} is not a directory")
        out[repo] = Path(path)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm evidence",
        description="What each implementation feature of an initiative found on its repo's default "
                    "branch (`main_evidence` on the graph entry), and the environment each "
                    "QA-execution or live-host feature needs (`environment`), and how the close "
                    "of each live-host or long-suite feature is judged (`close_judge`), and the "
                    "estimated size of each implementation feature against the project's bound "
                    "(`size`, project/planning.yml). --check refuses a plan not yet approved in "
                    "which one of the first three is missing, and warns about a feature above "
                    "the bound. It also refuses one in which a feature that needs regenerated "
                    "code does not depend on its regen entry (`regen`, `needs_regen`). Read only.",
    )
    ap.add_argument("--initiative", metavar="ID", required=True, help="INIT-YYYY-NNNN or FEAT-YYYY-NNNN")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 on a finding while the plan is not approved (state planning or plan_review)")
    ap.add_argument("--strict", action="store_true", help="with --check: refuse whatever the state")
    ap.add_argument("--approval", action="store_true",
                    help="with --check, just before the plan is approved: also refuse a "
                         "`close_judge` mode other than default that cites no recorded answer "
                         "of the human (`answer_ref`), and an implementation feature above the "
                         "project's size bound that the human has not accepted "
                         "(`size.accepted.reason`)")
    ap.add_argument("--from-plan", action="store_true",
                    help="read the graph from features/<ID>-plan.md and check its "
                         f'"{SECTION}" names each implementation feature and its '
                         f'"{environment.SECTION}" each QA-execution or live-host feature, and '
                         f'its "{close_judge.SECTION}" each feature with a judge mode; its '
                         f'"{feature_size.SECTION}" is wanted at approval')
    ap.add_argument("--clone", metavar="OWNER/REPO=PATH", action="append", default=[],
                    help="a local clone to confirm commits and paths in (repeatable; not fetched)")
    ap.add_argument("--markdown", action="store_true",
                    help=f'print the plan\'s "{SECTION}", "{environment.SECTION}", '
                         f'"{close_judge.SECTION}" and "{feature_size.SECTION}" sections and exit')
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    args = ap.parse_args(argv)
    try:
        state_root = paths.state_root(args.state_root)
        clones = _clones(args.clone)
    except (RuntimeError, ValueError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    registry = state_root / "features" / f"{args.initiative}.md"
    if not registry.is_file():
        sys.stderr.write(f"error: no registry features/{args.initiative}.md\n")
        return 2
    try:
        fm, _body = status.read_registry(registry)
    except (ValueError, yaml.YAMLError) as exc:
        sys.stderr.write(f"error: features/{args.initiative}.md: {exc}\n")
        return 2
    plan_text = None
    if args.from_plan:
        plan = state_root / "features" / f"{args.initiative}-plan.md"
        if not plan.is_file():
            sys.stderr.write(f"error: no plan file features/{args.initiative}-plan.md\n")
            return 2
        plan_text = plan.read_text(encoding="utf-8")

    bound, bound_problems = feature_size.load_bound(state_root)
    policy, policy_problems = assurance.load_policy(state_root)
    if args.markdown:
        source = fm
        if plan_text is not None:
            try:
                source = plan_graph(plan_text)
            except (ValueError, yaml.YAMLError) as exc:
                sys.stderr.write(f"error: plan file: {exc}\n")
                return 2
        text = render_section(source) + "\n" + environment.render_section(source)
        # "Regeneration" (#228) only when the graph regenerates; "Feature size" stays last.
        if any(regen.is_regen(e) or regen.NEEDS_FIELD in e for e in graph_of(source)):
            text += "\n" + regen.render_section(source)
        # "Assurance" (#274) only when the initiative records a tier.
        if isinstance(fm.get("assurance"), dict):
            text += "\n" + assurance.render_section(
                assurance.evaluate({**fm, "feature_graph": graph_of(source)}, policy))
        sys.stdout.write(text + "\n" + close_judge.render_section(source)
                         + "\n" + feature_size.render_section(source, bound))
        return 0

    from specfuse.orchestrator import preflight

    declared, file_problems = preflight.load_config(state_root)
    report = check(fm, plan_text=plan_text, clones=clones, strict=args.strict,
                   preflight_checks=set(declared), approval=args.approval, size_bound=bound,
                   assurance_policy=policy)
    report["warnings"].extend(file_problems)
    report["warnings"].extend(policy_problems)
    report["warnings"].extend(bound_problems)
    if args.json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        sys.stdout.write(render_text(report))
    if report["enforced"]:
        for f in report["findings"]:
            sys.stderr.write(f"error: {f['message']}\n")
    return 1 if args.check and not report["ok"] else 0


if __name__ == "__main__":
    sys.exit(main())
