#
# Copyright 2026 Specfuse contributors.
#
"""A regeneration as its own graph entry, gating the features that need it (#228).

`specfuse pm drift check` says which generated groups are behind the specs, and a plan can
consume an in-flight regeneration instead of starting its own (#207). Neither says whether the
regenerated branch builds and passes the component's gates before features are dispatched on
top of it. In two initiatives the first work unit after a regeneration was, in effect, "make
the branch build"; in three others a generator defect or release held a feature for hours to
days, and the loop attributed it to that feature's first work unit.

So the regeneration is planned as an entry of the graph, and the features that need the
regenerated code depend on it:

    feature_graph:
      - id: F01
        type: implementation
        depends_on: []
        assigned_repo: acme/api
        regen:
          groups: [Orders, Billing]        # the generated groups regenerated
          specs_ref: 3f2a9c1d0             # the specs commit they are generated from
          generator_version: "0.32.1"      # optional: the generator pin
          pr: acme/api#412                 # optional: the regeneration pull request
          owner: pm-agent                  # optional: who owns the generator hand-off
          acceptance: "build, generated suites and format are green on the regen branch"
      - id: F02
        type: implementation
        depends_on: [F01]
        assigned_repo: acme/api
        needs_regen: [Orders]              # the regenerated groups this feature's code needs

`regen` sits on an `implementation` entry: the entry keeps an issue and a `state:*` label like
any other feature, so the dependency recomputation that holds F02 until F01 is done is the one
every feature already goes through. What differs: a regen entry carries no `main_evidence`
(it builds no behaviour a default branch could already carry) and needs no `size` estimate
(#226: it has no loop, so no work units or gates to count), it is never handed to the
component loop (whoever owns the generator hand-off does it), and when it names a pull request
it is also done once that pull request is merged with no failed or running check.

`pr` is the pull request that carries the regeneration: the in-flight one the plan consumes
(#207, then it is known at plan time), or the one the owner opens (then it is recorded when it
exists). `pr_status` reads its checks through `gh`: `green`, `pending`, `failing` or `error`,
and whether it is merged. Offline the entry is `unchecked`, as external blockers are (#206).

A failure belongs to the regen entry, not to a work unit of a feature that waits for it: the
generator issue is recorded as a typed `next_step.blocked_by` entry (`kind: issue`) whose
`feature` names the regen entry.

This module is the check, the plan's "Regeneration" section and the status read. It is not a
command of its own: `specfuse pm evidence --check` runs the check beside the default-branch
and environment checks (#223, #224), `specfuse pm status --github` shows the status, and the
poller and `specfuse runner` use it to hold the dependents.
"""

from __future__ import annotations

import json
import re

from specfuse.orchestrator import blockers

FIELD = "regen"
NEEDS_FIELD = "needs_regen"
SECTION = "Regeneration"

UNCHECKED = "unchecked"
PENDING = "pending"
FAILING = "failing"
GREEN = "green"
ERROR = "error"

_COMMIT = re.compile(r"^[0-9a-f]{7,40}$")
_PR_REF = re.compile(r"^(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(?P<number>[1-9][0-9]*)$")
# What a finished check run may conclude with and still count as passed.
_PASSED = {"SUCCESS", "NEUTRAL", "SKIPPED"}
_NAMED = 5  # failed or running checks named in a detail line


def is_regen(entry: dict) -> bool:
    return FIELD in entry


def groups(entry: dict) -> list[str]:
    """The groups a regen entry regenerates, each once, in declared order."""
    value = entry.get(FIELD)
    found = value.get("groups") if isinstance(value, dict) else None
    if not isinstance(found, list):
        return []
    return list(dict.fromkeys(g for g in found if isinstance(g, str) and g))


def needs(entry: dict) -> list[str]:
    """The regenerated groups an entry says its code needs, each once, in declared order."""
    found = entry.get(NEEDS_FIELD)
    if not isinstance(found, list):
        return []
    return list(dict.fromkeys(g for g in found if isinstance(g, str) and g))


def pr_ref(entry: dict) -> str | None:
    value = entry.get(FIELD)
    ref = value.get("pr") if isinstance(value, dict) else None
    return ref if isinstance(ref, str) and ref else None


def _graph(fm: dict) -> list[dict]:
    return [e for e in (fm.get("feature_graph") or fm.get("task_graph") or [])
            if isinstance(e, dict) and e.get("id")]


def ancestors(graph: list[dict]) -> dict[str, set[str]]:
    """`{id: every id it depends on, transitively}`."""
    deps = {e["id"]: [d for d in (e.get("depends_on") or []) if isinstance(d, str)] for e in graph}
    out: dict[str, set[str]] = {}
    for fid in deps:
        seen: set[str] = set()
        stack = list(deps[fid])
        while stack:
            dep = stack.pop()
            if dep in seen:
                continue
            seen.add(dep)
            stack.extend(deps.get(dep, []))
        out[fid] = seen
    return out


def unmet(fid: str, graph: list[dict], done: set[str]) -> list[str]:
    """The regen entries *fid* depends on, directly or through other features, that are not
    in *done*: what its dispatch still waits for. Sorted; empty when nothing holds it."""
    regens = {e["id"] for e in graph if isinstance(e, dict) and e.get("id") and is_regen(e)}
    return sorted((ancestors([e for e in graph if isinstance(e, dict) and e.get("id")])
                   .get(fid, set()) & regens) - set(done))


# --------------------------------------------------------------------------- #
# the check
# --------------------------------------------------------------------------- #


def problems(entry: dict) -> list[str]:
    """What is wrong with one entry's `regen`; empty when it is complete."""
    value = entry.get(FIELD)
    if not isinstance(value, dict):
        return [f"`{FIELD}` must be a mapping (groups, specs_ref, acceptance)"]
    out = []
    if entry.get("type") != "implementation":
        out.append(f"a regen entry is an `implementation` entry, not `{entry.get('type')}`")
    found = value.get("groups")
    if not (isinstance(found, list) and found and all(isinstance(g, str) and g for g in found)):
        out.append(f"`{FIELD}.groups` must name the generated groups that are regenerated")
    ref = value.get("specs_ref")
    if not isinstance(ref, str) or not _COMMIT.match(ref):
        out.append(f"`{FIELD}.specs_ref` must be the specs commit the groups are generated from "
                   "(7 to 40 hex digits)")
    if not str(value.get("acceptance") or "").strip():
        out.append(f"`{FIELD}.acceptance` is missing: say which of the component's gates must be "
                   "green on the regen branch (build, generated suites, format)")
    pr = value.get("pr")
    if pr is not None and not (isinstance(pr, str) and _PR_REF.match(pr)):
        out.append(f"`{FIELD}.pr` must be the regeneration pull request as owner/repo#N")
    return out


def check_graph(graph: list[dict]) -> tuple[list[dict], list[tuple[str, str]], list[str]]:
    """(rows, findings as (feature id, message), warnings) for every regen entry and every
    entry that needs regenerated groups.

    A consumer is refused when a group it needs is not regenerated by a regen entry of its own
    repo that it depends on, directly or through other features."""
    above = ancestors(graph)
    regens = [e for e in graph if is_regen(e)]
    rows, findings, warnings = [], [], []
    for entry in graph:
        fid, repo = entry["id"], entry.get("assigned_repo")
        head = f"{fid} ({repo})"
        if is_regen(entry):
            findings.extend((fid, f"{head}: {p}") for p in problems(entry))
            gates = [e["id"] for e in graph if fid in above.get(e["id"], set())]
            rows.append({"id": fid, "assigned_repo": repo, "role": "regen", "groups": groups(entry),
                         "specs_ref": entry[FIELD].get("specs_ref") if isinstance(entry[FIELD], dict) else None,
                         "pr": pr_ref(entry), "gated_by": [], "gates": gates})
            if not gates:
                warnings.append(f"{head}: nothing depends on this regen entry, so nothing waits "
                                f"for the regen branch to be green; a feature of {repo} that "
                                f"needs the regenerated code names it in `{NEEDS_FIELD}` and "
                                "depends on it")
            continue
        if NEEDS_FIELD not in entry:
            continue
        declared = entry.get(NEEDS_FIELD)
        if not (isinstance(declared, list) and all(isinstance(g, str) and g for g in declared)):
            findings.append((fid, f"{head}: `{NEEDS_FIELD}` must be a list of the regenerated "
                                  "groups the feature's code needs"))
        needed = needs(entry)
        same_repo = [e for e in regens if e.get("assigned_repo") == repo]
        gated_by = [e["id"] for e in same_repo if e["id"] in above.get(fid, set())
                    and set(groups(e)) & set(needed)]
        rows.append({"id": fid, "assigned_repo": repo, "role": "consumer", "groups": needed,
                     "specs_ref": None, "pr": None, "gated_by": gated_by, "gates": []})
        covered = {g for e in same_repo if e["id"] in gated_by for g in groups(e)}
        missing = [g for g in needed if g not in covered]
        if not missing:
            continue
        what = ", ".join(missing)
        providers = [e["id"] for e in same_repo if set(groups(e)) & set(missing)]
        if providers:
            findings.append((fid, f"{head}: needs the regenerated code of {what} and does not "
                                  f"depend on {', '.join(providers)}, the regen entry that "
                                  f"regenerates it in {repo}: add it to `depends_on`, or {fid} "
                                  "can be dispatched before the regen branch is green"))
        else:
            findings.append((fid, f"{head}: needs the regenerated code of {what} and the graph "
                                  f"has no regen entry for it in {repo}: plan the regeneration "
                                  f"as its own entry (`{FIELD}`), pointing at the covering pull "
                                  f"request when one covers the feature (#207), and make {fid} "
                                  "depend on it"))
    return rows, findings, warnings


# --------------------------------------------------------------------------- #
# the plan section
# --------------------------------------------------------------------------- #


def render_section(fm: dict) -> str:
    """The plan's "Regeneration" section, from the graph's `regen` and `needs_regen`."""
    graph = _graph(fm)
    rows, _findings, _warnings = check_graph(graph)
    by_id = {e["id"]: e for e in graph}
    lines = [f"## {SECTION}", "",
             "Each regeneration is its own entry of the graph (#228). The features that need the "
             "regenerated code depend on it and are not dispatched before it is done: the "
             "component's gates are green on the regen branch.", ""]
    for row in rows:
        entry = by_id[row["id"]]
        head = f"- **{row['id']}** (`{row['assigned_repo']}`)"
        if row["role"] == "consumer":
            waits = ", ".join(row["gated_by"]) or "no regen entry"
            lines.append(f"{head}: needs {', '.join(row['groups']) or 'no group named'}; "
                         f"waits for {waits}.")
            continue
        value = entry[FIELD] if isinstance(entry[FIELD], dict) else {}
        text = (f"{head}: regenerates {', '.join(row['groups']) or 'no group named'} from specs "
                f"`{value.get('specs_ref') or 'not recorded'}`")
        if value.get("generator_version"):
            text += f" with generator {value['generator_version']}"
        text += f"; {('carried by ' + row['pr']) if row['pr'] else 'no pull request yet'}"
        if value.get("owner"):
            text += f"; owner: {value['owner']}"
        text += f". Acceptance: {str(value.get('acceptance') or 'not recorded').strip().rstrip('.')}."
        text += f" Gates {', '.join(row['gates'])}." if row["gates"] else " Gates nothing."
        lines.append(text)
    if not rows:
        lines.append("No feature in the graph regenerates code or needs regenerated code.")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# is the regen branch green
# --------------------------------------------------------------------------- #


def _named(names: list[str]) -> str:
    more = f" and {len(names) - _NAMED} more" if len(names) > _NAMED else ""
    return ", ".join(names[:_NAMED]) + more


def _rollup(checks: list) -> tuple[int, list[str], list[str]]:
    """(passed count, failed names, running names) of a pull request's `statusCheckRollup`."""
    passed, failed, running = 0, [], []
    for item in checks:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("context") or "check")
        if item.get("__typename") == "StatusContext" or "context" in item:
            state = str(item.get("state") or "").upper()
            if state == "SUCCESS":
                passed += 1
            elif state in ("PENDING", "EXPECTED", ""):
                running.append(name)
            else:
                failed.append(name)
            continue
        if str(item.get("status") or "").upper() != "COMPLETED":
            running.append(name)
        elif str(item.get("conclusion") or "").upper() in _PASSED:
            passed += 1
        else:
            failed.append(name)
    return passed, failed, running


def pr_status(ref: str, run: blockers.Gh | None = None) -> dict:
    """`{status, merged, detail}` of the regeneration pull request *ref* (`owner/repo#N`), from
    its checks as `gh pr view` reports them.

    `green`: no check failed or is running, and at least one passed (or it is merged).
    `pending`: a check is running, or none has reported yet. `failing`: a check failed, or the
    pull request was closed without merging. `error`: GitHub could not tell; never a guess.
    """
    m = _PR_REF.match(ref or "")
    if not m:
        return {"status": ERROR, "merged": None, "detail": f"{ref!r} is not owner/repo#N"}
    try:
        text = (run or blockers.gh)(["pr", "view", m.group("number"), "--repo", m.group("repo"),
                                     "--json", "state,mergedAt,headRefName,url,statusCheckRollup"])
    except blockers.BlockerError as exc:
        return {"status": ERROR, "merged": None, "detail": str(exc)}
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        data = None
    if not isinstance(data, dict):
        return {"status": ERROR, "merged": None, "detail": f"{ref}: unreadable gh output"}
    state = str(data.get("state") or "").upper()
    merged = state == "MERGED"
    passed, failed, running = _rollup(data.get("statusCheckRollup") or [])
    branch = f" on {data['headRefName']}" if data.get("headRefName") else ""
    where = f"merged {data.get('mergedAt') or ''}".strip() + "; " if merged else ""
    if state == "CLOSED":
        return {"status": FAILING, "merged": False,
                "detail": "closed without merging: the regeneration will not land as it stands"}
    if failed:
        return {"status": FAILING, "merged": merged,
                "detail": f"{where}failed{branch}: {_named(failed)}"}
    if running:
        return {"status": PENDING, "merged": merged,
                "detail": f"{where}still running{branch}: {_named(running)}"}
    if not passed and not merged:
        return {"status": PENDING, "merged": False,
                "detail": f"no check has reported{branch} yet"}
    count = f"{passed} check{'s' if passed != 1 else ''} passed" if passed else "no check reported"
    return {"status": GREEN, "merged": merged, "detail": f"{where}{count}{branch}"}


def done(view: dict | None) -> bool:
    """Whether a regen entry's pull request makes it done: merged, with no failed or running
    check. An entry without a pull request is done when its issue is, like any feature."""
    return bool(view) and view.get("merged") is True and view.get("status") == GREEN


def view(entry: dict, *, github: bool = False, run: blockers.Gh | None = None,
         blocked_by: list[dict] | None = None) -> dict | None:
    """A regen entry as `specfuse pm status` shows it, or None for any other entry.

    Offline the status is `unchecked`. With *github* the entry's pull request is read; an entry
    that names none stays `unchecked` and says so. *blocked_by* are the step's external
    blockers; those whose `feature` is this entry are listed by ref."""
    value = entry.get(FIELD)
    if not isinstance(value, dict):
        return None
    ref = pr_ref(entry)
    out = {"groups": groups(entry), "specs_ref": value.get("specs_ref"),
           "generator_version": value.get("generator_version"), "pr": ref,
           "owner": value.get("owner"), "acceptance": value.get("acceptance"),
           "status": UNCHECKED, "merged": None, "detail": None,
           "blocked_by": [b.get("ref") for b in blocked_by or []
                          if isinstance(b, dict) and b.get("feature") == entry.get("id")]}
    if github and ref:
        out.update(pr_status(ref, run))
    elif github:
        out["detail"] = "no pull request recorded on the entry: it is done when its issue is"
    return out


def describe(fid: str, entry_view: dict) -> str:
    """`F01 Orders, Billing @ 3f2a9c1 via acme/api#412: failing — failed: build` for a human."""
    via = f" via {entry_view['pr']}" if entry_view.get("pr") else ""
    detail = f" — {entry_view['detail']}" if entry_view.get("detail") else ""
    merged = ", merged" if entry_view.get("merged") else ""
    return (f"{fid} {', '.join(entry_view.get('groups') or []) or '?'} @ "
            f"{entry_view.get('specs_ref') or '?'}{via}: {entry_view.get('status')}{merged}{detail}")


def report_against(fid: str, waiting: list[str]) -> str:
    """The one line that says where a regen failure is reported."""
    held = f"; {', '.join(waiting)} wait{'s' if len(waiting) == 1 else ''} for it" if waiting else ""
    return (f"report it against {fid}, not against a work unit of a feature that waits for it: "
            f"record the generator issue in next_step.blocked_by "
            f"({{ref: owner/repo#N, kind: issue, until: closed, feature: {fid}}}){held}")
