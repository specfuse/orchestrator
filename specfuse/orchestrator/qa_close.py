#
# Copyright 2026 Specfuse contributors.
#
"""Close an all-pass `qa_execution` task without the human, when the operator opts in (#254).

A `qa_execution` task produces no pull request, so the merge watcher never closes it, and
`state-vocabulary.md` gives its `in_review -> done` to the human (#150). For a run that passed
there is nothing to decide, so with `qa_execution_close: auto-on-pass` in
`project/autonomy.yml` the poller takes that transition, on a deterministic predicate:

1. the task's issue is open and labelled `state:in-review`;
2. the latest `qa_execution_completed` / `qa_execution_failed` in the initiative's event log
   for the task (`payload.task_correlation_id` is the feature, `INIT-YYYY-NNNN/FNN`, or one of
   its tasks) is a `qa_execution_completed`;
3. no regression is open in the initiative's log: no `qa_regression_filed` without a
   `qa_regression_resolved` for the same `(implementation_task_correlation_id, test_id)` and
   filing time.

Then the poller rotates the label to `state:done`, closes the issue as completed and appends
`task_completed` (`source: pm`, `payload.to_state: done`, `payload.issue`, `payload.note`
naming the event it relied on and the dial). Dependency recomputation runs in the same pass,
so the run's dependants are released. A failed run, or a pass while a regression is open,
keeps today's path: the human closes it. With the dial at `human` (the default) nothing
changes.
"""

from __future__ import annotations

from specfuse.orchestrator import autonomy

DIAL = "qa_execution_close"
AUTO = "auto-on-pass"
_RUNS = ("qa_execution_completed", "qa_execution_failed")


def _covers(task_cid: str, feature_cid: str) -> bool:
    return task_cid == feature_cid or task_cid.startswith(feature_cid + "/")


def latest_run(events: list[dict], feature_cid: str) -> tuple[int, dict] | None:
    """`(line number, event)` of the latest QA run recorded for *feature_cid*, or None."""
    found = None
    for line, event in enumerate(events, 1):
        payload = event.get("payload") or {}
        if event.get("event_type") in _RUNS and isinstance(payload, dict) \
                and _covers(str(payload.get("task_correlation_id", "")), feature_cid):
            found = (line, event)
    return found


def open_regressions(events: list[dict]) -> list[dict]:
    """The `qa_regression_filed` payloads no `qa_regression_resolved` answers."""
    resolved = set()
    for event in events:
        p = event.get("payload") or {}
        if event.get("event_type") == "qa_regression_resolved" and isinstance(p, dict):
            resolved.add((p.get("implementation_task_correlation_id"), p.get("test_id"),
                          p.get("filed_event_ts")))
    out = []
    for event in events:
        p = event.get("payload") or {}
        if event.get("event_type") != "qa_regression_filed" or not isinstance(p, dict):
            continue
        key = (p.get("implementation_task_correlation_id"), p.get("test_id"), event.get("timestamp"))
        if key not in resolved:
            out.append(p)
    return out


def verdict(events: list[dict], feature_cid: str) -> tuple[bool, str]:
    """`(closable, why)` for a `qa_execution` task in review, from the event log alone."""
    run = latest_run(events, feature_cid)
    if run is None:
        return False, "no qa_execution_completed or qa_execution_failed recorded for it"
    line, event = run
    if event["event_type"] != "qa_execution_completed":
        return False, f"its latest run failed ({event['event_type']}, event log line {line})"
    still_open = open_regressions(events)
    if still_open:
        tests = ", ".join(sorted({str(p.get("test_id")) for p in still_open}))
        return False, f"{len(still_open)} regression(s) still open ({tests})"
    return True, (f"qa_execution_completed at event log line {line} "
                  f"({event.get('timestamp', '?')}), no regression open")


def close_passed(init, events: list[dict], state_root, dry_run: bool, version: str,
                 *, flip, close_issue, emit, skeleton) -> list[str]:
    """Close each closable `qa_execution` task of *init*; returns the closed feature ids.

    The poller passes its own label, issue and event writers, so this module holds the
    predicate and the poller keeps the writes."""
    if autonomy.setting(state_root, init.correlation_id, DIAL) != AUTO:
        return []
    closed = []
    for fid, feat in sorted(init.features.items()):
        if feat.ftype != "qa_execution" or feat.state_label != "state:in-review" \
                or feat.gh_state == "CLOSED" or not feat.issue_number:
            continue
        cid = f"{init.correlation_id}/{fid}"
        ok, why = verdict(events, cid)
        if not ok:
            print(f"    [human] {cid} stays in review for the human: {why}")
            continue
        issue = f"{feat.issue_repo}#{feat.issue_number}"
        flip(init, feat, "state:done", dry_run, version)
        close_issue(feat, dry_run)
        emit(init, skeleton(cid, "task_completed", "pm", version, {
            "to_state": "done", "issue": issue,
            "note": f"Closed by the poller under {DIAL}: {AUTO} (project/autonomy.yml, #254): {why}.",
        }), dry_run)
        print(f"    [closed] {cid} ({issue}): {why}")
        closed.append(fid)
    return closed
