"""Spend and safety limits, and the stop switch (#249).

`project/limits.yml` caps what one initiative may spend (agent cost, agent hours) and how many
features run at once; `specfuse pm stop` / `resume` stop and restart every driver. The runner
and the QA dispatcher start nothing more for an initiative at a limit or under a stop.
"""

from __future__ import annotations

import argparse
import json

import pytest

from specfuse.orchestrator import cli, limits, qa_dispatcher, resources, runner, status

A = "INIT-2026-0081"
B = "INIT-2026-0082"

REGISTRY = f"""---
correlation_id: {A}
state: in_progress
involved_repos: [acme/api]
autonomy_default: review
next_step:
  summary: "Run the runner"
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
    depends_on: []
    assigned_repo: acme/api
---

# A
"""


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / f"{A}.md").write_text(REGISTRY)
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    return root


def _limits(state, text):
    (state / "project" / "limits.yml").write_text(text)


def _spent(tmp_path, fid, *, cost=0.0, seconds=0.0, judge=0.0, init=A):
    """Record spend in the feature's loop folder in the main checkout of acme/api."""
    folder = tmp_path / "api" / ".specfuse" / "features" / f"{init}-{fid}-x"
    folder.mkdir(parents=True, exist_ok=True)
    events = [
        {"event_type": "attempt_outcome", "correlation_id": f"{init}/{fid}/T01",
         "payload": {"outcome": "passed", "cost_usd": cost, "duration_seconds": seconds}},
        {"event_type": "task_completed", "correlation_id": f"{init}/{fid}/T01",
         "payload": {"cost_usd": 999}},  # a summary, not a second session: not counted
        {"event_type": "judged", "correlation_id": f"{init}/{fid}/G1-CLOSE",
         "payload": {"usage": {"cost_usd": judge}}},
    ]
    with (folder / "events.jsonl").open("a") as fh:
        for e in events:
            fh.write(json.dumps(e) + "\n")
        fh.write("not json\n")
    return folder


# ---- configuration ---------------------------------------------------------


def test_no_file_means_no_limits(state):
    caps, problems = limits.load_config(state)
    assert problems == [] and caps.for_initiative(A) == {} and caps.max_running is None


def test_values_and_per_initiative_override(state):
    _limits(state, "initiative: {max_cost_usd: 100, max_agent_hours: 10}\n"
                   f"initiatives:\n  {A}: {{max_cost_usd: 250}}\nrunning: {{max_features: 2}}\n")
    caps, problems = limits.load_config(state)
    assert problems == []
    assert caps.for_initiative(A) == {"max_cost_usd": 250.0, "max_agent_hours": 10.0}
    assert caps.for_initiative(B) == {"max_cost_usd": 100.0, "max_agent_hours": 10.0}
    assert caps.max_running == 2


def test_the_seeded_template_limits_nothing(state):
    from specfuse.orchestrator import paths
    (state / "project" / "limits.yml").write_text(
        paths.substrate("templates", "limits.yml").read_text())
    caps, problems = limits.load_config(state)
    assert problems == [] and caps.for_initiative(A) == {} and caps.max_running is None


@pytest.mark.parametrize("text, needle", [
    ("initiative: {max_cost_usd: -5}\n", "initiative.max_cost_usd"),
    ("initiative: {max_cost_usd: lots}\n", "initiative.max_cost_usd"),
    ("initiative: {max_tokens: 5}\n", "max_tokens` is not a limit"),
    ("running: {max_features: 1.5}\n", "running.max_features"),
    ("running: {max_features: true}\n", "running.max_features"),
    ("initiatives: [x]\n", "`initiatives` must be a mapping"),
    ("- a list\n", "not a mapping"),
])
def test_a_bad_value_is_a_problem_and_ignored(state, text, needle):
    _limits(state, text)
    caps, problems = limits.load_config(state)
    assert any(needle in p for p in problems), problems
    assert caps.for_initiative(A) == {} and caps.max_running is None


# ---- spend -----------------------------------------------------------------


def test_spend_counts_attempts_and_the_judge_only(state, tmp_path):
    _spent(tmp_path, "F01", cost=2.5, seconds=1800, judge=0.5)
    _spent(tmp_path, "F01", cost=1.0, seconds=1800)
    _spent(tmp_path, "F03", cost=4.0, seconds=3600)
    spend = limits.initiative_spend(state, tmp_path, A)
    assert spend.cost_usd == pytest.approx(8.0)
    assert spend.agent_hours == pytest.approx(2.0)
    assert spend.features["F01"]["attempts"] == 2
    assert "F02" not in spend.features  # a QA feature has no loop folder to read


def test_spend_reads_the_branch_the_feature_runs_on_first(state, tmp_path):
    _spent(tmp_path, "F01", cost=1.0)                      # main checkout: stale copy
    wt = tmp_path / "api-wt" / f"{A}-F01"
    folder = wt / ".specfuse" / "features" / f"{A}-F01-x"
    folder.mkdir(parents=True)
    (folder / "events.jsonl").write_text(json.dumps(
        {"event_type": "attempt_outcome", "payload": {"cost_usd": 7.0}}) + "\n")
    events = [{"event_type": "feature_dispatched", "correlation_id": f"{A}/F01",
               "timestamp": "2026-12-20T00:00:00Z",
               "payload": {"repo": "acme/api", "worktree": str(wt), "branch": f"feat/{A}-F01-x"}}]
    assert limits.initiative_spend(state, tmp_path, A, events=events).cost_usd == pytest.approx(7.0)


def test_over_names_the_limit_and_the_value(state, tmp_path):
    _limits(state, "initiative: {max_cost_usd: 5, max_agent_hours: 1}\n")
    _spent(tmp_path, "F01", cost=5.0, seconds=1800)
    caps, _ = limits.load_config(state)
    reasons = limits.over(caps, A, limits.initiative_spend(state, tmp_path, A))
    assert reasons == ["spend $5.00 has reached max_cost_usd $5.00"]


# ---- the stop switch -------------------------------------------------------


def test_stop_and_resume_one_initiative(state):
    limits.stop(state, A, "maintenance")
    record = limits.stopped(state, A)
    assert record["initiative"] == A and record["reason"] == "maintenance" and record["at"]
    assert limits.stopped(state, B) is None
    assert (state / ".specfuse-run" / ".gitignore").is_file()  # runtime state, never committed
    assert [p.stem for p in limits.resume(state, A)] == [A]
    assert limits.stopped(state, A) is None


def test_a_stop_on_every_initiative_covers_each(state):
    limits.stop(state)
    assert limits.stopped(state, A)["initiative"] is None
    assert limits.stopped(state, B) is not None
    limits.stop(state, A)
    assert len(limits.resume(state)) == 2  # resume with no initiative lifts every stop
    assert limits.stopped(state, A) is None


def test_halt_puts_a_stop_before_a_limit(state, tmp_path):
    assert limits.halt(state, tmp_path, A) is None
    _limits(state, "initiative: {max_cost_usd: 1}\n")
    _spent(tmp_path, "F01", cost=3.0)
    assert limits.halt(state, tmp_path, A).status == limits.OVER_BUDGET
    limits.stop(state, A, "why not")
    held = limits.halt(state, tmp_path, A)
    assert held.status == limits.STOPPED and "why not" in held.reason


# ---- the running cap, where features are claimed ---------------------------


def test_the_running_cap_refuses_a_feature_while_others_run(state):
    first = resources.acquire(state, A, "F01", "acme/api", [], max_running=1)
    assert first.ok
    again = resources.acquire(state, A, "F01", "acme/api", [], max_running=1)  # its own claim
    assert again.ok
    second = resources.acquire(state, B, "F01", "acme/api", [], max_running=1)
    assert not second.ok
    assert "1 features already running" in second.message() and f"{A}/F01" in second.message()
    assert not resources.acquire(state, B, "F01", "acme/api", [], max_running=1, dry_run=True).ok
    first.release()
    assert resources.acquire(state, B, "F01", "acme/api", [], max_running=1).ok
    assert resources.acquire(state, B, "F03", "acme/api", []).ok  # no cap given: no cap


# ---- the runner ------------------------------------------------------------


class _Line:
    def update(self, *a):
        pass

    def note(self, *a):
        pass


@pytest.fixture
def drive(state, tmp_path, monkeypatch):
    calls = []
    wt = tmp_path / "wt"
    registry = state / "features" / f"{A}.md"

    def adopted(_path, cid, fid):
        fdir = wt / ".specfuse" / "features" / f"{cid}-{fid}-x"
        fdir.mkdir(parents=True, exist_ok=True)
        return fdir

    monkeypatch.setattr(runner, "run_poller", lambda *a, **k: 0)
    monkeypatch.setattr(runner.poller, "loop_command", lambda *a, **k: ["loop"])
    monkeypatch.setattr(runner, "feature_worktree", lambda *a, **k: (wt, "worktree"))
    monkeypatch.setattr(runner, "find_adopted_dir", adopted)
    monkeypatch.setattr(runner, "plan_complete", lambda *a, **k: False)
    monkeypatch.setattr(runner, "record_dispatch", lambda *a, **k: False)

    def fake_loop(path, name, dry_run):
        calls.append(name)
        return 1

    monkeypatch.setattr(runner, "run_loop", fake_loop)

    def run():
        return runner.drive(argparse.Namespace(dry_run=False, approve=False), registry, tmp_path,
                            A, ["acme/api"], _Line())

    return run, calls


def test_runner_without_limits_runs_as_before(drive):
    run, calls = drive
    assert run() == 0
    assert calls == [f"{A}-F01-x", f"{A}-F03-x"]


def test_runner_starts_nothing_at_a_limit(drive, state, tmp_path, capsys):
    run, calls = drive
    _limits(state, "initiative: {max_cost_usd: 10}\n")
    _spent(tmp_path, "F01", cost=12.0)
    assert run() == limits.EXIT_HALTED
    assert calls == []
    out = capsys.readouterr().out
    assert f"[over budget] {A}/F01: loop not started — spend $12.00 has reached max_cost_usd $10.00" in out
    assert "over_budget" in out and "OVER BUDGET F01, F03" in out
    assert f"initiatives.{A}" in out


def test_runner_starts_nothing_under_a_stop(drive, state, capsys):
    run, calls = drive
    limits.stop(state, None, "deploy freeze")
    assert run() == limits.EXIT_HALTED
    assert calls == []
    out = capsys.readouterr().out
    assert "STOPPED F01, F03" in out and "deploy freeze" in out and "specfuse pm resume" in out


def test_runner_leaves_a_feature_waiting_at_the_running_cap(drive, state, capsys):
    run, calls = drive
    _limits(state, "running: {max_features: 1}\n")
    other = resources.acquire(state, B, "F09", "acme/web", [])
    try:
        assert run() == 0
    finally:
        other.release()
    assert calls == []
    out = capsys.readouterr().out
    assert "waiting_resource" in out and "running.max_features" in out


def test_halted_statuses_show_as_stopped_in_herdr():
    for s in (limits.OVER_BUDGET, limits.STOPPED):
        assert s in runner.STOPPED_STATUSES and s in runner.STATUS_LABELS


# ---- the QA dispatcher -----------------------------------------------------


ISSUE = {"_repo": "acme/api", "number": 4, "title": f"[{A}/F02] run the plan"}


class _Proc:
    returncode = 1
    stdout = ""


def _recorder(ran):
    """Stand-in for subprocess.run: records gh / claude calls; git reads see no repo."""
    def fake(cmd, *a, **k):
        if cmd[0] != "git":
            ran.append(cmd)
        return _Proc()
    return fake


def test_qa_dispatcher_starts_no_session_under_a_stop(state, monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(qa_dispatcher.subprocess, "run", _recorder(ran))
    monkeypatch.setattr(qa_dispatcher, "ready_qa_issues", lambda slug: [ISSUE])
    limits.stop(state, A)
    assert qa_dispatcher.dispatch_one(ISSUE, dry=False) == qa_dispatcher.HALTED
    assert ran == []
    assert "left state:ready" in capsys.readouterr().out
    assert qa_dispatcher.run_pass(["acme/api"], dry=False) == limits.EXIT_HALTED


def test_qa_dispatcher_starts_no_session_at_a_limit(state, tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(qa_dispatcher.subprocess, "run", _recorder(ran))
    _limits(state, "initiative: {max_agent_hours: 1}\n")
    _spent(tmp_path, "F01", seconds=7200)
    assert qa_dispatcher.dispatch_one(ISSUE, dry=False) == qa_dispatcher.HALTED
    assert ran == []


def test_qa_dispatcher_waits_at_the_running_cap(state, monkeypatch):
    ran = []
    monkeypatch.setattr(qa_dispatcher.subprocess, "run", _recorder(ran))
    _limits(state, "running: {max_features: 1}\n")
    other = resources.acquire(state, B, "F09", "acme/web", [])
    try:
        assert qa_dispatcher.dispatch_one(ISSUE, dry=False) == qa_dispatcher.WAITING
    finally:
        other.release()
    assert ran == []


# ---- the commands and the status view -------------------------------------


def test_stop_limits_resume_commands(state, tmp_path, capsys):
    _limits(state, "initiative: {max_cost_usd: 20}\n")
    _spent(tmp_path, "F01", cost=4.0, seconds=360)
    assert cli.main(["stop", "--initiative", A, "--reason", "review spend"]) == 0
    assert "specfuse pm resume --initiative" in capsys.readouterr().out
    assert cli.main(["limits", "--json", "--repos-root", str(tmp_path)]) == 0
    view = json.loads(capsys.readouterr().out)["initiatives"][A]
    assert view["cost_usd"] == 4.0 and view["max_cost_usd"] == 20.0 and view["over"] == []
    assert view["stopped"]["reason"] == "review spend"
    assert cli.main(["limits", "--repos-root", str(tmp_path)]) == 0
    assert f"{A}: spend $4.00 / $20.00" in capsys.readouterr().out
    assert cli.main(["resume"]) == 0
    assert f"resumed: {A}" in capsys.readouterr().out
    assert cli.main(["resume"]) == 0
    assert "nothing to resume" in capsys.readouterr().out


def test_status_shows_spend_and_stop(state, tmp_path):
    _limits(state, "initiative: {max_cost_usd: 3}\n")
    _spent(tmp_path, "F03", cost=3.5)
    limits.stop(state, A, "too much")
    view = status.build_status(state, tmp_path)["initiatives"][0]["limits"]
    assert view["cost_usd"] == 3.5 and view["over"] and view["stopped"]["reason"] == "too much"
    text = status.render_text(status.build_status(state, tmp_path))
    assert "spend: $3.50 of $3.00" in text and "over budget:" in text and "pm resume" in text
