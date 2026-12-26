#
# Copyright 2026 Specfuse contributors.
#
"""The size of an implementation feature, bounded at decomposition (#226).

`task-decomposition` had no rule about how large one feature may be, and the first Backend
feature of an initiative tended to take the whole API surface. In two initiatives that
feature had 21 and 33 work units across 3 to 4 gates; the two took 18 of 33 loop escalations
between them, one ran 21 hours, and every dependent feature waited for the whole feature to
merge. Fix features of up to 7 units closed with no escalation and no retry. So
`task-decomposition` estimates each implementation feature and records the estimate on the
graph entry:

    feature_graph:
      - id: F01
        type: implementation
        depends_on: []
        assigned_repo: acme/api
        size:
          work_units: 21                 # estimated work units of the loop feature
          gates: 3                       # gates those units imply
          operations: 14                 # optional: spec operations the feature covers
          surfaces: 6                    # optional: hand-written surfaces (overrides, handlers)
          basis: "14 operations of the orders API, 6 hand-written handlers"   # optional
          accepted:                      # only for a feature kept above the bound
            reason: "the surface is one state machine and cannot be cut"
            answer_ref: "INIT-2026-0035#needs_human/feature-size-f01"

The project sets the bound in `project/planning.yml` (`feature_size: {max_work_units,
max_gates}`); unset, it is 12 work units and 2 gates. A feature above either number is split
along the dependency seam, so each dependent hangs off the slice it needs, or the human
accepts it as it is, with a reason (`accepted.reason`), through a `needs_human` item whose
recorded answer `accepted.answer_ref` cites (`<INIT>#needs_human/<id>`, written by
`specfuse pm answer`).

This is a warning with an explicit acceptance, not a refusal: a feature above the bound and
not accepted is a warning until the plan is put forward for approval, and a finding with
`--approval`. A missing estimate is only ever a warning. An accepted feature without an
`answer_ref` is a warning too; an `answer_ref` that is given must be the human's recorded
answer for this initiative (a standing authorization is refused, as for `close_judge`).

This module is the check, the bound and the plan's "Feature size" section. Like
`specfuse.orchestrator.close_judge` it is not a command of its own: `specfuse pm evidence`
runs it at the same points of plan review.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from specfuse.orchestrator import answer

FIELD = "size"
ACCEPTED = "accepted"
REF_FIELD = "answer_ref"
SECTION = "Feature size"
CONFIG = Path("project") / "planning.yml"
CONFIG_KEY = "feature_size"
DEFAULT_WORK_UNITS = 12
DEFAULT_GATES = 2
DEFAULT_SOURCE = "default"
_SPLIT = ("Split it along the dependency seam (one slice per set of features that consume "
          "it, shared foundations first)")


@dataclass(frozen=True)
class Bound:
    """The largest implementation feature a project plans without the human's acceptance."""

    work_units: int = DEFAULT_WORK_UNITS
    gates: int = DEFAULT_GATES
    source: str = DEFAULT_SOURCE

    def to_json(self) -> dict:
        return asdict(self)


def _positive(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def load_bound_file(path: Path, name: str | None = None) -> tuple[Bound, list[str]]:
    """(bound, problems) from one planning file. A missing file, a missing `feature_size` or a
    missing value keeps the default; a malformed one keeps it too and says so."""
    name = name or str(CONFIG)
    if not path.is_file():
        return Bound(), []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return Bound(), [f"{name} is not valid YAML ({str(exc).splitlines()[0]}); the default "
                         f"bound applies ({DEFAULT_WORK_UNITS} work units, {DEFAULT_GATES} gates)"]
    if data is None:
        return Bound(), []
    if not isinstance(data, dict):
        return Bound(), [f"{name} is not a mapping; the default bound applies"]
    section = data.get(CONFIG_KEY)
    if section is None:
        return Bound(), []
    if not isinstance(section, dict):
        return Bound(), [f"{name}: `{CONFIG_KEY}` is not a mapping (max_work_units, max_gates); "
                         "the default bound applies"]
    problems = []
    values = {}
    for key, default in (("max_work_units", DEFAULT_WORK_UNITS), ("max_gates", DEFAULT_GATES)):
        value = section.get(key)
        if value is None:
            values[key] = default
        elif _positive(value):
            values[key] = value
        else:
            problems.append(f"`{CONFIG_KEY}.{key}` must be a whole number of 1 or more, "
                            f"got {value!r}")
    if problems:
        return Bound(), [f"{name}: {'; '.join(problems)}; the default bound applies"]
    return Bound(values["max_work_units"], values["max_gates"], name), []


def load_bound(state_root: Path) -> tuple[Bound, list[str]]:
    """The project's bound, from `project/planning.yml` of the orchestration repo."""
    return load_bound_file(Path(state_root) / CONFIG)


def concerned(entry: dict) -> bool:
    """An implementation entry, or any entry that carries an estimate. A regen entry (#228)
    is exempt unless it carries one: it has no loop, so no work units or gates to count."""
    return (entry.get("type") == "implementation" and "regen" not in entry) or FIELD in entry


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _measure(size: dict) -> str:
    return f"{_plural(size['work_units'], 'work unit')}, {_plural(size['gates'], 'gate')}"


def _over(size: dict, bound: Bound) -> list[str]:
    """Which of the two numbers is above the bound; empty when the estimate is not usable."""
    if not (isinstance(size, dict) and _positive(size.get("work_units")) and _positive(size.get("gates"))):
        return []
    over = []
    if size["work_units"] > bound.work_units:
        over.append("work_units")
    if size["gates"] > bound.gates:
        over.append("gates")
    return over


def _excess(size: dict, bound: Bound) -> str:
    parts = []
    if size["work_units"] > bound.work_units:
        parts.append(f"{_plural(size['work_units'], 'work unit')} > {bound.work_units}")
    if size["gates"] > bound.gates:
        parts.append(f"{_plural(size['gates'], 'gate')} > {bound.gates}")
    return ", ".join(parts)


def _acceptance(size) -> tuple[str, object]:
    """(reason, answer_ref) of the entry's acceptance; ("", None) when there is none."""
    accepted = size.get(ACCEPTED) if isinstance(size, dict) else None
    if not isinstance(accepted, dict):
        return "", None
    return str(accepted.get("reason") or "").strip(), accepted.get(REF_FIELD)


def dependents_of(graph: list[dict]) -> dict[str, list[str]]:
    """For each entry id, the ids of the entries that depend on it directly, in graph order."""
    out: dict[str, list[str]] = {}
    for entry in graph:
        for dep in entry.get("depends_on") or []:
            if isinstance(dep, str) and entry["id"] not in out.setdefault(dep, []):
                out[dep].append(entry["id"])
    return out


def _ref_problem(ref, initiative: str | None, history: dict) -> str | None:
    """Why *ref* is not the human's recorded acceptance for this initiative; None when it is."""
    name = f"`{FIELD}.{ACCEPTED}.{REF_FIELD}`"
    parsed = answer.parse_ref(ref)
    if parsed is None:
        return (f"{name} {ref!r} is not a reference to a recorded answer: cite "
                "`<INIT>#needs_human/<id>`, as `specfuse pm answer show` prints it")
    kind, init, item_id = parsed
    if kind == answer.STANDING:
        return (f"{name} {ref} is a standing authorization, which does not cover the size of a "
                "feature: its one scope is re-arming a unit after a failure that is not the "
                "code's fault. Keeping this feature above the bound needs the human's answer "
                "for this feature: raise a needs_human item, record the reply with "
                "`specfuse pm answer`, and cite `<INIT>#needs_human/<id>`")
    if init != initiative:
        return f"{name} {ref} names another initiative; cite an answer recorded in {initiative}"
    if answer.find_answer(history, item_id) is None:
        return (f"{name} {ref} does not resolve: no answered needs_human item `{item_id}` in "
                f"the registry of {initiative}. Record the human's reply with "
                "`specfuse pm answer` first")
    return None


def _row(entry: dict, bound: Bound, dependents: list[str]) -> dict:
    size = entry.get(FIELD)
    recorded = isinstance(size, dict)

    def number(key, ok):
        return size.get(key) if recorded and ok(size.get(key)) else None

    reason, ref = _acceptance(size)
    basis = str(size.get("basis") or "").strip() if recorded else ""
    return {"id": entry["id"], "type": entry.get("type"), "assigned_repo": entry.get("assigned_repo"),
            "recorded": recorded,
            "work_units": number("work_units", _positive), "gates": number("gates", _positive),
            "operations": number("operations", _count), "surfaces": number("surfaces", _count),
            "basis": basis or None, "over": _over(size, bound), "dependents": list(dependents),
            "accepted": bool(reason), "reason": reason or None,
            "answer_ref": ref if isinstance(ref, str) else None, "confirmed": False}


def _problems(size: dict) -> list[str]:
    """What is wrong with the shape of one `size` mapping; empty when it is usable."""
    out = []
    for key in ("work_units", "gates"):
        if not _positive(size.get(key)):
            out.append(f"`{FIELD}.{key}` must be a whole number of 1 or more (the estimate)")
    for key in ("operations", "surfaces"):
        if size.get(key) is not None and not _count(size[key]):
            out.append(f"`{FIELD}.{key}` must be a whole number of 0 or more")
    accepted = size.get(ACCEPTED)
    if accepted is not None:
        if not isinstance(accepted, dict):
            out.append(f"`{FIELD}.{ACCEPTED}` must be a mapping (reason, {REF_FIELD})")
        elif not str(accepted.get("reason") or "").strip():
            out.append(f"`{FIELD}.{ACCEPTED}` needs a `reason`: why the human keeps this feature "
                       "above the bound")
    return out


def check_graph(graph: list[dict], *, initiative: str | None, history: dict,
                bound: Bound | None = None, approval: bool = False,
                enforced: bool = True) -> tuple[list[dict], list[tuple[str, str]], list[str]]:
    """(rows, findings as (feature id, message), warnings) for every concerned entry.

    *bound* is the project's (`load_bound`); None is the default. *history* is the registry's
    history view (`registry_history.view`): where an `accepted.answer_ref` is resolved. With
    *approval*, a feature above the bound that the human has not accepted is a finding; before
    that it is a warning. A missing estimate is a warning, and only while the plan is not yet
    approved (*enforced*).
    """
    bound = bound or Bound()
    waiting = dependents_of(graph)
    limit = f"{_plural(bound.work_units, 'work unit')}, {_plural(bound.gates, 'gate')}"
    rows, findings, warnings = [], [], []
    for entry in graph:
        if not concerned(entry):
            continue
        fid, repo = entry["id"], entry.get("assigned_repo")
        head = f"{fid} ({repo})"
        row = _row(entry, bound, waiting.get(fid, []))
        rows.append(row)
        size = entry.get(FIELD)
        if size is None:
            if enforced:
                warnings.append(f"{head}: implementation feature has no `{FIELD}` estimate. "
                                "Record the work units and gates it implies (and the operations "
                                "and hand-written surfaces they come from), so the plan shows "
                                f"it against the bound ({limit})")
            continue
        if not isinstance(size, dict):
            findings.append((fid, f"{head}: `{FIELD}` must be a mapping (work_units, gates, "
                                  f"operations, surfaces, basis, {ACCEPTED})"))
            continue
        problems = _problems(size)
        for problem in problems:
            findings.append((fid, f"{head}: {problem}"))
        reason, ref = _acceptance(size)
        if ref is not None:
            problem = _ref_problem(ref, initiative, history)
            if problem:
                findings.append((fid, f"{head}: {problem}"))
            else:
                row["confirmed"] = True
        if not row["over"]:
            continue
        above = (f"estimated at {_measure(size)}, above the bound of {limit} ({bound.source}): "
                 f"{_excess(size, bound)}")
        if reason:
            if ref is None:
                warnings.append(f"{head}: {above}, accepted with a reason and no `{REF_FIELD}`. "
                                "The human accepts a larger feature through a needs_human item; "
                                "record the reply with `specfuse pm answer` and cite "
                                f"`<INIT>#needs_human/<id>` in `{FIELD}.{ACCEPTED}.{REF_FIELD}`")
            continue
        if any(ACCEPTED in p for p in problems):
            continue  # the acceptance is there and malformed: already a finding
        if approval:
            findings.append((fid, f"{head}: {above}. {_SPLIT}, or have the "
                                  f"human accept it as it is: `{FIELD}.{ACCEPTED}.reason`, with "
                                  "the recorded answer in "
                                  f"`{FIELD}.{ACCEPTED}.{REF_FIELD}`. A plan is not approved with "
                                  "a feature above the bound that is neither split nor accepted"))
        else:
            warnings.append(f"{head}: {above}. {_SPLIT}, or have the "
                            f"human accept it with a reason (`{FIELD}.{ACCEPTED}`; required at "
                            "approval: `--approval`)")
        if row["dependents"]:
            names = ", ".join(row["dependents"])
            verb = "depends" if len(row["dependents"]) == 1 else "depend"
            warnings.append(f"{head}: {names} {verb} on this feature above the bound and will "
                            "wait for the whole of it to merge. Split it so each dependent's "
                            "`depends_on` names the slice it needs")
    return rows, findings, warnings


def _line(entry: dict, bound: Bound, dependents: list[str]) -> str:
    head = f"- **{entry['id']}** (`{entry.get('assigned_repo')}`, {entry.get('type')}): "
    size = entry.get(FIELD)
    if size is None:
        return head + "no estimate recorded."
    if not isinstance(size, dict) or not (_positive(size.get("work_units"))
                                          and _positive(size.get("gates"))):
        return head + "the estimate is not usable: it needs `work_units` and `gates`."
    line = head + f"{_plural(size['work_units'], 'work unit')} over {_plural(size['gates'], 'gate')}"
    detail = []
    if _count(size.get("operations")):
        detail.append(_plural(size["operations"], "operation"))
    if _count(size.get("surfaces")):
        detail.append(_plural(size["surfaces"], "hand-written surface"))
    if detail:
        line += f" ({', '.join(detail)})"
    basis = str(size.get("basis") or "").strip()
    line += f" — {basis.rstrip('.')}." if basis else "."
    if not _over(size, bound):
        return line
    line += f" **Above the bound** ({_excess(size, bound)})."
    if dependents:
        verb = "depends on it and waits" if len(dependents) == 1 else "depend on it and wait"
        line += f" {', '.join(dependents)} {verb} for the whole feature."
    reason, ref = _acceptance(size)
    if not reason:
        return line + " Not accepted: split it along the dependency seam, or accept it with a reason."
    line += f" Accepted as it is: {reason.rstrip('.')}."
    if isinstance(ref, str) and ref:
        return line + f" The human's answer: `{ref}`."
    return line + " The reference to the human's recorded answer is owed."


def render_section(fm: dict, bound: Bound | None = None) -> str:
    """The plan's "Feature size" section, from the graph's `size` and the project's bound."""
    bound = bound or Bound()
    graph = [e for e in (fm.get("feature_graph") or fm.get("task_graph") or [])
             if isinstance(e, dict) and e.get("id")]
    where = f"`{bound.source}`" if bound.source != DEFAULT_SOURCE else (
        f"the default; set it in `{CONFIG}`")
    lines = [f"## {SECTION}", "",
             "The estimated size of each implementation feature (#226), against the project's "
             f"bound of {_plural(bound.work_units, 'work unit')} and {_plural(bound.gates, 'gate')} "
             f"per feature ({where}). A feature above the bound is split along the dependency "
             "seam, so each dependent waits only for the slice it needs, or the human accepts it "
             "as it is, with a reason.", ""]
    waiting = dependents_of(graph)
    rows = [e for e in graph if concerned(e)]
    lines.extend(_line(e, bound, waiting.get(e["id"], [])) for e in rows)
    if not rows:
        lines.append("No implementation feature in the graph.")
    return "\n".join(lines) + "\n"


def describe(row: dict, bound: Bound) -> str:
    """One row as the text report prints it, after `size: `."""
    if row["work_units"] is None or row["gates"] is None:
        return "no estimate" if not row["recorded"] else "estimate not usable"
    what = f"{_plural(row['work_units'], 'work unit')}, {_plural(row['gates'], 'gate')}"
    if not row["over"]:
        return what
    what += f"; above the bound ({bound.work_units}, {bound.gates})"
    if not row["accepted"]:
        return what + ", not accepted"
    return what + (f", accepted in {row['answer_ref']}" if row["confirmed"]
                   else ", accepted, the human's answer is not cited")
