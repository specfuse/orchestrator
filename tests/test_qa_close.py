"""Close an all-pass qa_execution task without the human, when the operator opts in (#254).

`project/autonomy.yml` `qa_execution_close: auto-on-pass` lets the poller move a
`qa_execution` task in review to done when its latest recorded run passed and no regression
is open. Everything else, and every project that did not opt in, keeps the human's closure.
"""

from __future__ import annotations

import json

import pytest

from specfuse.orchestrator import autonomy, cli, paths, poller, qa_close, validate_event

A = "INIT-2026-0091"
SHA = "a" * 40


def _ev(event_type, payload, ts="2026-12-20T10:00:00Z", cid=f"{A}/F02"):
    return {"timestamp": ts, "correlation_id": cid, "event_type": event_type, "source": "qa",
            "source_version": "1.8.1", "payload": payload}


def _run(kind="qa_execution_completed", task=f"{A}/F02", ts="2026-12-20T10:00:00Z"):
    payload = {"task_correlation_id": task, "commit_sha": SHA,
               "plan_path": f"/product/test-plans/{A}-F02.md", "test_count": 3}
    if kind == "qa_execution_failed":
        payload["failed_tests"] = [{"test_id": "t-one", "first_signal": "500"}]
    return _ev(kind, payload, ts)


def _filed(ts="2026-12-20T11:00:00Z", test_id="t-one"):
    return _ev("qa_regression_filed", {"implementation_task_correlation_id": f"{A}/F01",
                                       "test_id": test_id, "failing_qa_execution_event_ts": ts,
                                       "failing_commit_sha": SHA,
                                       "regression_inbox_file": f"/inbox/qa-regression/{A}-F02-{test_id}.md"}, ts)


def _resolved(filed_ts="2026-12-20T11:00:00Z", test_id="t-one"):
    return _ev("qa_regression_resolved", {"implementation_task_correlation_id": f"{A}/F01",
                                          "test_id": test_id, "filed_event_ts": filed_ts,
                                          "resolving_qa_execution_event_ts": "2026-12-21T10:00:00Z",
                                          "resolving_commit_sha": SHA}, "2026-12-21T10:00:01Z")


# ---- the dial --------------------------------------------------------------


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    return root


def _dial(state, text):
    (state / "project" / "autonomy.yml").write_text(text)


def test_no_file_and_the_seed_keep_the_human(state):
    assert autonomy.setting(state, A, "qa_execution_close") == "human"
    (state / "project" / "autonomy.yml").write_text(
        paths.substrate("templates", "autonomy.yml").read_text())
    config, problems = autonomy.load_config(state)
    assert problems == []
    assert autonomy.setting(state, A, "qa_execution_close", config) == "human"


def test_project_value_and_per_initiative_override(state):
    _dial(state, f"qa_execution_close: human\ninitiatives:\n  {A}: {{qa_execution_close: auto-on-pass}}\n")
    assert autonomy.setting(state, A, "qa_execution_close") == "auto-on-pass"
    assert autonomy.setting(state, "INIT-2026-0001", "qa_execution_close") == "human"


@pytest.mark.parametrize("text, needle", [
    ("qa_execution_close: always\n", "must be one of human, auto-on-pass"),
    ("merge: auto\n", "`merge` is not a dial"),
    ("initiatives: [x]\n", "`initiatives` must be a mapping"),
    ("- x\n", "not a mapping"),
])
def test_a_bad_value_is_reported_and_keeps_the_human(state, text, needle):
    _dial(state, text)
    _config, problems = autonomy.load_config(state)
    assert any(needle in p for p in problems), problems
    assert autonomy.setting(state, A, "qa_execution_close") == "human"


# ---- the predicate ---------------------------------------------------------


def test_a_passed_run_with_no_regression_is_closable():
    ok, why = qa_close.verdict([_run()], f"{A}/F02")
    assert ok and "qa_execution_completed at event log line 1" in why


def test_a_task_level_run_counts_for_its_feature():
    assert qa_close.verdict([_run(task=f"{A}/F02/T01")], f"{A}/F02")[0]
    assert not qa_close.verdict([_run(task=f"{A}/F20")], f"{A}/F02")[0]


def test_only_the_latest_run_decides():
    passed_then_failed = [_run(), _run("qa_execution_failed", ts="2026-12-20T12:00:00Z")]
    ok, why = qa_close.verdict(passed_then_failed, f"{A}/F02")
    assert not ok and "latest run failed" in why
    failed_then_passed = [_run("qa_execution_failed"), _run(ts="2026-12-21T12:00:00Z")]
    assert qa_close.verdict(failed_then_passed, f"{A}/F02")[0]


def test_no_run_recorded_is_not_closable():
    ok, why = qa_close.verdict([], f"{A}/F02")
    assert not ok and "no qa_execution_completed" in why


def test_an_open_regression_keeps_it_for_the_human():
    ok, why = qa_close.verdict([_filed(), _run(ts="2026-12-22T10:00:00Z")], f"{A}/F02")
    assert not ok and "1 regression(s) still open (t-one)" in why
    assert qa_close.verdict([_filed(), _resolved(), _run(ts="2026-12-22T10:00:00Z")], f"{A}/F02")[0]


# ---- the poller ------------------------------------------------------------


REGISTRY = f"""---
correlation_id: {A}
state: in_progress
involved_repos: [acme/api]
autonomy_default: review
next_step:
  summary: "QA"
  owner: runner
  updated: "2026-12-20"
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
  - id: F02
    type: qa_execution
    depends_on: [F01]
    assigned_repo: acme/api
  - id: F03
    type: implementation
    depends_on: [F02]
    assigned_repo: acme/api
---

# A
"""


@pytest.fixture
def init(state, monkeypatch):
    (state / "features" / f"{A}.md").write_text(REGISTRY)
    loaded = poller.load_initiative(state / "features" / f"{A}.md")
    labels = {"F01": "state:done", "F02": "state:in-review", "F03": "state:pending"}
    for n, (fid, feat) in enumerate(sorted(loaded.features.items()), 1):
        feat.issue_repo, feat.issue_number = "acme/api", n
        feat.state_label, feat.gh_state = labels[fid], "OPEN"
    writes = []

    def set_label(feat, new_state, dry_run):
        if dry_run:
            return
        writes.append(("label", feat.fid, new_state))
        feat.state_label = new_state

    def close_issue(feat, dry_run):
        if dry_run:
            return
        writes.append(("close", feat.fid))
        feat.gh_state = "CLOSED"

    monkeypatch.setattr(poller, "hydrate_from_github", lambda i: None)
    monkeypatch.setattr(poller, "set_state_label", set_label)
    monkeypatch.setattr(poller, "close_issue", close_issue)
    monkeypatch.setattr(poller, "reconcile_label_history", lambda *a, **k: 0)
    monkeypatch.setattr(poller, "progress_initiative", lambda *a, **k: None)
    monkeypatch.setattr(poller, "watch_blockers", lambda *a, **k: False)
    monkeypatch.setattr(poller, "pm_version", lambda: "1.17.0")
    return loaded, writes


def _log(state, *events):
    with (state / "events" / f"{A}.jsonl").open("a") as fh:
        for e in events:
            fh.write(json.dumps(e) + "\n")


def _events(state):
    return [json.loads(line) for line in (state / "events" / f"{A}.jsonl").read_text().splitlines()]


def test_poller_closes_a_passed_run_and_releases_its_dependants(state, init, capsys):
    loaded, writes = init
    _dial(state, "qa_execution_close: auto-on-pass\n")
    _log(state, _run())
    poller.run_pass(loaded, poller.StubDispatch(), dry_run=False)
    assert ("label", "F02", "state:done") in writes and ("close", "F02") in writes
    assert ("label", "F03", "state:ready") in writes  # released in the same pass
    closure = [e for e in _events(state) if e["event_type"] == "task_completed"]
    (event,) = closure
    assert event["source"] == "pm" and event["correlation_id"] == f"{A}/F02"
    assert event["payload"]["to_state"] == "done" and event["payload"]["issue"] == "acme/api#2"
    assert "qa_execution_close: auto-on-pass" in event["payload"]["note"]
    assert f"[closed] {A}/F02" in capsys.readouterr().out


def test_the_closure_event_validates(state, init, tmp_path):
    loaded, _writes = init
    _dial(state, "qa_execution_close: auto-on-pass\n")
    _log(state, _run())
    poller.run_pass(loaded, poller.StubDispatch(), dry_run=False)
    (event,) = [e for e in _events(state) if e["event_type"] == "task_completed"]
    path = tmp_path / "e.json"
    path.write_text(json.dumps(event))
    assert validate_event.validate(str(path)) == []


def test_poller_leaves_a_failed_run_to_the_human(state, init, capsys):
    loaded, writes = init
    _dial(state, "qa_execution_close: auto-on-pass\n")
    _log(state, _run("qa_execution_failed"))
    poller.run_pass(loaded, poller.StubDispatch(), dry_run=False)
    assert not [w for w in writes if w[1] == "F02"]
    assert f"[human] {A}/F02 stays in review for the human: its latest run failed" in capsys.readouterr().out


def test_without_the_dial_nothing_changes(state, init):
    loaded, writes = init
    _log(state, _run())
    poller.run_pass(loaded, poller.StubDispatch(), dry_run=False)
    assert writes == []
    assert not [e for e in _events(state) if e["event_type"] == "task_completed"]


def test_dry_run_writes_nothing(state, init, capsys):
    loaded, writes = init
    _dial(state, "qa_execution_close: auto-on-pass\n")
    _log(state, _run())
    poller.run_pass(loaded, poller.StubDispatch(), dry_run=True)
    assert writes == [] and len(_events(state)) == 1
    assert f"[closed] {A}/F02" in capsys.readouterr().out  # what it would do


def test_init_seeds_the_autonomy_file(tmp_path):
    target = tmp_path / "orch"
    assert cli.main(["init", str(target)]) == 0
    assert "qa_execution_close: human" in (target / "project" / "autonomy.yml").read_text()
