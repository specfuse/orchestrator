#
# Copyright 2026 Specfuse contributors.
#
"""The terminal judge mode of a feature, settled at plan review (#225).

The loop's terminal judge re-runs a feature's oracle from its own sandbox. When the oracle
drives a live local host, or is a suite that runs longer than the judge's timeout, the judge
cannot reach it or times out, and the human turns the judge off for that feature. That was
settled at close time, after failed closes, in four consecutive initiatives, because nothing
in planning asked the question. `task-decomposition` therefore proposes the mode on the graph
entry, and plan-review has the human confirm it:

    feature_graph:
      - id: F05
        type: qa_execution
        depends_on: [F02, F03]
        assigned_repo: acme/api
        environment:
          host: {needs: "the API and the web app on the local HTTPS host", exists: true}
          auth: {needs: none}
          data: {needs: none}
        close_judge:
          mode: disabled                       # default | human-proof | disabled
          reason: "the oracle drives the local HTTPS host, which the judge's sandbox cannot reach"
          answer_ref: "INIT-2026-0035#needs_human/close-judge-f05"   # the human's recorded answer

- `default`: the judge runs as usual (it can re-run the oracle).
- `human-proof`: the judge stays on and the live proof moves to a human step.
- `disabled`: the loop's terminal judge is off for the feature.

A feature whose `environment.host` is needed (#224) must say one of the three; any other
feature may (a suite longer than the judge's timeout). A mode other than `default` needs a
`reason`, and, by the time the plan is approved, an `answer_ref` naming the human's recorded
answer to the `needs_human` item plan-review raised for it: `<INIT>#needs_human/<id>`, written
by `specfuse pm answer`. A standing authorization (`<INIT>#standing/<id>`) is refused: its one
scope is re-arming a unit after a failure that is not the code's fault, and changing how a
feature's close is judged is the human's answer for that feature.

This module is the check and the plan's "Close judge" section. Like
`specfuse.orchestrator.environment` it is not a command of its own: `specfuse pm evidence`
runs it at the same points of plan review, and `--approval` adds the answer requirement.
"""

from __future__ import annotations

from specfuse.orchestrator import answer, environment

FIELD = "close_judge"
DEFAULT = "default"
HUMAN_PROOF = "human-proof"
DISABLED = "disabled"
MODES = (DEFAULT, HUMAN_PROOF, DISABLED)
SECTION = "Close judge"
REF_FIELD = "answer_ref"
_MEANING = {
    DEFAULT: "default: the terminal judge runs as usual",
    HUMAN_PROOF: "human-proof: the terminal judge runs and the live proof is a human step",
    DISABLED: "disabled: the terminal judge is off for this feature",
}


def host_needed(entry: dict) -> bool:
    """The entry's `environment.host` names something it needs (not `needs: none`)."""
    env = entry.get(environment.FIELD)
    host = env.get("host") if isinstance(env, dict) else None
    return (isinstance(host, dict) and bool(str(host.get("needs") or "").strip())
            and not environment.not_needed(host))


def concerned(entry: dict) -> bool:
    """An entry that names a `close_judge`, or needs a live host and so must."""
    return FIELD in entry or host_needed(entry)


def mode_of(entry: dict) -> str | None:
    judge = entry.get(FIELD)
    mode = judge.get("mode") if isinstance(judge, dict) else None
    return mode if mode in MODES else None


def _ref_problem(ref, initiative: str | None, history: dict) -> str | None:
    """Why *ref* is not the human's recorded answer for this initiative; None when it is."""
    parsed = answer.parse_ref(ref)
    if parsed is None:
        return (f"`{FIELD}.{REF_FIELD}` {ref!r} is not a reference to a recorded answer: cite "
                "`<INIT>#needs_human/<id>`, as `specfuse pm answer show` prints it")
    kind, init, item_id = parsed
    if kind == answer.STANDING:
        return (f"`{FIELD}.{REF_FIELD}` {ref} is a standing authorization, which does not cover "
                "the terminal judge: its one scope is re-arming a unit after a failure that is "
                "not the code's fault. Changing how this feature's close is judged needs the "
                "human's answer for this feature: raise a needs_human item, record the reply "
                "with `specfuse pm answer`, and cite `<INIT>#needs_human/<id>`")
    if init != initiative:
        return (f"`{FIELD}.{REF_FIELD}` {ref} names another initiative; cite an answer recorded "
                f"in {initiative}")
    if answer.find_answer(history, item_id) is None:
        return (f"`{FIELD}.{REF_FIELD}` {ref} does not resolve: no answered needs_human item "
                f"`{item_id}` in the registry of {initiative}. Record the human's reply with "
                "`specfuse pm answer` first")
    return None


def _row(entry: dict) -> dict:
    judge = entry.get(FIELD)
    recorded = isinstance(judge, dict)
    reason = str(judge.get("reason") or "").strip() if recorded else ""
    ref = judge.get(REF_FIELD) if recorded else None
    return {"id": entry["id"], "type": entry.get("type"), "assigned_repo": entry.get("assigned_repo"),
            "host_needed": host_needed(entry), "recorded": recorded, "mode": mode_of(entry),
            "reason": reason or None, "answer_ref": ref if isinstance(ref, str) else None,
            "confirmed": False}


def check_graph(graph: list[dict], *, initiative: str | None, history: dict,
                approval: bool = False) -> tuple[list[dict], list[tuple[str, str]], list[str]]:
    """(rows, findings as (feature id, message), warnings) for every concerned entry.

    *history* is the registry's history view (`registry_history.view`): where an `answer_ref`
    is resolved. With *approval*, a mode other than `default` without an `answer_ref` is a
    finding; before that it is a warning, because the human has not been asked yet.
    """
    rows, findings, warnings = [], [], []
    for entry in graph:
        if not concerned(entry):
            continue
        fid, repo = entry["id"], entry.get("assigned_repo")
        head = f"{fid} ({repo})"
        row = _row(entry)
        rows.append(row)
        if FIELD not in entry or entry[FIELD] is None:
            findings.append((fid, f"{head}: needs a live host (`{environment.FIELD}.host`) and has "
                                  f"no `{FIELD}`. The loop's terminal judge re-runs the oracle "
                                  "from its own sandbox and may not reach that host: say `mode: "
                                  f"{DEFAULT}` (the judge can run it), `{HUMAN_PROOF}` (the live "
                                  f"proof moves to a human step) or `{DISABLED}` (the judge is "
                                  "off for this feature), with a `reason`"))
            continue
        judge = entry[FIELD]
        if not isinstance(judge, dict):
            findings.append((fid, f"{head}: `{FIELD}` must be a mapping (mode, reason, {REF_FIELD})"))
            continue
        mode = judge.get("mode")
        if mode not in MODES:
            findings.append((fid, f"{head}: `{FIELD}.mode` must be one of {', '.join(MODES)}"))
            continue
        if mode != DEFAULT and not row["reason"]:
            findings.append((fid, f"{head}: `{FIELD}` mode `{mode}` needs a `reason`: why the "
                                  "terminal judge cannot judge this feature's close as usual"))
        ref = judge.get(REF_FIELD)
        if ref is not None:
            problem = _ref_problem(ref, initiative, history)
            if problem:
                findings.append((fid, f"{head}: {problem}"))
            else:
                row["confirmed"] = True
        elif mode != DEFAULT:
            owed = (f"`{FIELD}` mode `{mode}` has no `{REF_FIELD}`: the human confirms it through "
                    "a needs_human item, the reply is recorded with `specfuse pm answer`, and "
                    f"the entry cites `<INIT>#needs_human/<id>`")
            if approval:
                findings.append((fid, f"{head}: {owed}. A plan is not approved with a changed "
                                      "judge mode the human has not answered for"))
            else:
                warnings.append(f"{head}: {owed} (required at approval: `--approval`)")
    return rows, findings, warnings


def _line(entry: dict) -> str:
    head = f"- **{entry['id']}** (`{entry.get('assigned_repo')}`, {entry.get('type')}): "
    judge = entry.get(FIELD)
    mode = mode_of(entry)
    if mode is None:
        if judge is None:
            return head + "not settled: it needs a live host and names no judge mode."
        return head + "not settled: the judge mode is not one of " + ", ".join(MODES) + "."
    line = head + _MEANING[mode]
    reason = str(judge.get("reason") or "").strip()
    line += f" — {reason.rstrip('.')}." if reason else "."
    ref = judge.get(REF_FIELD)
    if isinstance(ref, str) and ref:
        line += f" The human's answer: `{ref}`."
    elif mode != DEFAULT:
        line += " Proposed; the human's confirmation is owed."
    return line


def render_section(fm: dict) -> str:
    """The plan's "Close judge" section, from the graph's `close_judge`."""
    graph = [e for e in (fm.get("feature_graph") or fm.get("task_graph") or [])
             if isinstance(e, dict) and e.get("id")]
    lines = [f"## {SECTION}", "",
             "How the close of each feature that needs a live host, or whose suite outlasts the "
             "judge's timeout, is judged (#225). A mode other than default is the human's "
             "decision: it is proposed here and cites the recorded answer once given.", ""]
    rows = [e for e in graph if concerned(e)]
    lines.extend(_line(e) for e in rows)
    if not rows:
        lines.append("No feature in the graph needs a live host or changes the terminal judge.")
    return "\n".join(lines) + "\n"
