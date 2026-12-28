"""`specfuse pm supervise`: one driver over every approved initiative (#250).

Each pass runs the runner and the QA dispatcher for every initiative whose plan is approved,
sorts what it saw into stops a later pass resolves and stops that need a person, and reports
each of the second kind once.
"""

from __future__ import annotations

import argparse
import json
import os

import pytest

from specfuse.orchestrator import cli, limits, runner, supervisor

A, B, C, D = "INIT-2026-0101", "INIT-2026-0102", "INIT-2026-0103", "INIT-2026-0104"


def _registry(init, state, needs_human=""):
    return f"""---
correlation_id: {init}
state: {state}
involved_repos: [acme/api]
autonomy_default: review
next_step:
  summary: "go"
  owner: runner
  updated: "2026-12-20"
{needs_human}feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
---

# {init}
"""


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / f"{A}.md").write_text(_registry(A, "in_progress"))
    (root / "features" / f"{B}.md").write_text(_registry(B, "plan_review"))
    (root / "features" / f"{C}.md").write_text(_registry(C, "blocked"))
    (root / "features" / f"{D}.md").write_text(_registry(D, "generating", (
        "  needs_human:\n    - {id: pick-env, level: stops, what: Pick the test environment, "
        "do: specfuse pm answer}\n")))
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    return root


class _Proc:
    def __init__(self, rc):
        self.returncode = rc


@pytest.fixture
def drivers(monkeypatch):
    """Stand in for the runner and the QA dispatcher; returns the calls and the knobs."""
    calls = []
    knobs = {"summary": {}, "runner_rc": {}, "qa_rc": {}}

    def fake_run(cmd, *a, **k):
        module = cmd[2]
        init = os.path.basename(cmd[cmd.index("--feature") + 1])[:-3]
        calls.append((module.rsplit(".", 1)[1], init))
        if module.endswith("runner"):
            summary = knobs["summary"].get(init)
            if summary is not None:
                path = cmd[cmd.index("--summary-json") + 1]
                with open(path, "w") as fh:
                    json.dump({"initiative": init, "exit": 0, **summary}, fh)
            return _Proc(knobs["runner_rc"].get(init, 0))
        return _Proc(knobs["qa_rc"].get(init, 0))

    monkeypatch.setattr(supervisor.subprocess, "run", fake_run)
    return calls, knobs


def test_a_pass_drives_the_approved_initiatives_only(state, tmp_path, drivers):
    calls, _knobs = drivers
    result = supervisor.run_pass(state, tmp_path)
    assert result.driven == [A, D]
    assert calls == [("runner", A), ("qa_dispatcher", A), ("runner", D), ("qa_dispatcher", D)]
    keys = {s.key for s in result.stops}
    assert f"{C}:blocked" in keys                       # not driven, reported
    assert f"{D}:needs_human:pick-env" in keys          # a question the registry owes
    assert not any(k.startswith(B) for k in keys)       # plan not approved: not ours


def test_stops_are_sorted_by_who_resolves_them(state, tmp_path, drivers):
    _calls, knobs = drivers
    knobs["summary"][A] = {"feature_status": {
        "F01": "awaiting_review_now", "F02": "waiting_resource", "F03": "could_not_run",
        "F04": "stopped", "F05": "over_budget", "F06": "done", "F07": "not_adopted"},
        "stops": {"F03": "preflight check dev-cert failed"}, "halts": {"F05": "spend $9"}}
    result = supervisor.run_pass(state, tmp_path)
    mine = {s.key: s for s in result.stops if s.key.startswith(A)}
    assert set(mine) == {f"{A}/F01:awaiting_review", f"{A}/F03:could_not_run", f"{A}/F05:over_budget"}
    assert "dev-cert" in mine[f"{A}/F03:could_not_run"].message
    assert "spend $9" in mine[f"{A}/F05:over_budget"].message


def test_a_runner_error_without_a_summary_is_a_stop(state, tmp_path, drivers):
    _calls, knobs = drivers
    knobs["runner_rc"][A] = 3
    knobs["qa_rc"][A] = 1
    keys = {s.key for s in supervisor.run_pass(state, tmp_path).stops}
    assert f"{A}:runner:exit-3" in keys and f"{A}:qa:exit-1" in keys


def test_a_qa_dispatcher_held_back_by_a_limit_is_not_a_second_stop(state, tmp_path, drivers):
    _calls, knobs = drivers
    knobs["qa_rc"][A] = limits.EXIT_HALTED
    assert not any(s.key.startswith(f"{A}:qa") for s in supervisor.run_pass(state, tmp_path).stops)


def test_a_stop_on_every_initiative_skips_the_pass(state, tmp_path, drivers):
    calls, _knobs = drivers
    limits.stop(state, None, "freeze")
    result = supervisor.run_pass(state, tmp_path)
    assert calls == [] and "freeze" in result.skipped


def test_each_stop_is_reported_once_and_again_when_it_comes_back(state):
    one = supervisor.Stop("k1", "t", "m1")
    two = supervisor.Stop("k2", "t", "m2")
    assert [s.key for s in supervisor.new_stops(state, [one, two])] == ["k1", "k2"]
    assert supervisor.new_stops(state, [one, two]) == []
    assert supervisor.new_stops(state, [two]) == []          # k1 cleared
    assert [s.key for s in supervisor.new_stops(state, [one, two])] == ["k1"]


def test_the_notify_command_gets_the_message(state, tmp_path, capsys):
    out = tmp_path / "told.txt"
    supervisor.notify(supervisor.Stop("INIT/F01:blocked", "title here", "body here"),
                      f"cat > {out}; echo \"$SPECFUSE_NOTIFY_TITLE|$SPECFUSE_NOTIFY_KEY\" >> {out}")
    assert out.read_text() == "body here" + "title here|INIT/F01:blocked\n"
    assert "[needs you] body here" in capsys.readouterr().out
    supervisor.notify(supervisor.Stop("k", "t", "m"), "exit 7")
    assert "notify command exited 7" in capsys.readouterr().out


def test_one_supervisor_at_a_time(state):
    lock = supervisor.acquire_lock(state)
    assert lock is not None and supervisor.acquire_lock(state) is None
    supervisor.release_lock(lock)
    lock.write_text(json.dumps({"pid": 999999, "host": "elsewhere"}))  # stale
    taken = supervisor.acquire_lock(state)
    assert taken is not None
    supervisor.release_lock(taken)


def test_supervise_once_writes_a_heartbeat_and_frees_the_lock(state, tmp_path, drivers, capsys):
    assert cli.main(["supervise", "--once", "--repos-root", str(tmp_path)]) == 0
    beat = json.loads((state / ".specfuse-run" / "supervisor" / "heartbeat.json").read_text())
    assert beat["passes"] == 1 and beat["initiatives"] == [A, D]
    assert not (state / ".specfuse-run" / "supervisor" / "lock").exists()
    out = capsys.readouterr().out
    assert f"[needs you] {C} is blocked" in out and "Pick the test environment" in out


def test_supervise_refuses_while_another_runs(state, capsys):
    lock = supervisor.acquire_lock(state)
    try:
        assert cli.main(["supervise", "--once"]) == 3
    finally:
        supervisor.release_lock(lock)
    assert "another supervisor is running" in capsys.readouterr().err


# ---- the runner's machine-readable summary --------------------------------


def test_runner_writes_the_pass_summary(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    registry = root / "features" / f"{A}.md"
    registry.write_text(_registry(A, "in_progress"))
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    wt = tmp_path / "wt"

    def adopted(_p, cid, fid):
        d = wt / ".specfuse" / "features" / f"{cid}-{fid}-x"
        d.mkdir(parents=True, exist_ok=True)
        return d

    monkeypatch.setattr(runner, "run_poller", lambda *a, **k: 0)
    monkeypatch.setattr(runner.poller, "loop_command", lambda *a, **k: ["loop"])
    monkeypatch.setattr(runner, "feature_worktree", lambda *a, **k: (wt, "worktree"))
    monkeypatch.setattr(runner, "find_adopted_dir", adopted)
    monkeypatch.setattr(runner, "plan_complete", lambda *a, **k: False)
    monkeypatch.setattr(runner, "record_dispatch", lambda *a, **k: False)
    monkeypatch.setattr(runner, "run_loop", lambda *a, **k: 1)

    class _Line:
        def update(self, *a):
            pass

        def note(self, *a):
            pass

    out = tmp_path / "summary.json"
    args = argparse.Namespace(dry_run=False, approve=False, summary_json=str(out))
    assert runner.drive(args, registry, tmp_path, A, ["acme/api"], _Line()) == 0
    summary = json.loads(out.read_text())
    assert summary["initiative"] == A and summary["exit"] == 0
    assert summary["feature_status"] == {"F01": "blocked"}
    assert supervisor.runner_stops(A, summary, 0)[0].key == f"{A}/F01:blocked"
