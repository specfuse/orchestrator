"""`specfuse pm trust` (#255): the measure auto-merge would wait on, read from recorded events."""

from __future__ import annotations

import json

import pytest

from specfuse.orchestrator import cli, trust

A = "INIT-2026-0131"

REGISTRY = f"""---
correlation_id: {A}
state: in_progress
involved_repos: [acme/api, acme/web]
autonomy_default: review
next_step:
  summary: "go"
  owner: runner
  updated: "2026-12-20"
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
  - id: F02
    type: implementation
    depends_on: []
    assigned_repo: acme/web
  - id: F03
    type: qa_execution
    depends_on: [F01]
    assigned_repo: acme/api
---

# A
"""


def _judged(tmp_path, repo, fid, *, disagreed=False, lowered=False, verdict="met", ts="2026-12-10T00:00:00Z"):
    folder = tmp_path / repo / ".specfuse" / "features" / f"{A}-{fid}-x"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "events.jsonl").open("a") as fh:
        fh.write(json.dumps({"timestamp": ts, "event_type": "judged", "payload": {
            "gate": 1, "verdict": verdict, "disagreed": disagreed, "lowered": lowered}}) + "\n")


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / f"{A}.md").write_text(REGISTRY)
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    _judged(tmp_path, "api", "F01")
    _judged(tmp_path, "api", "F01", disagreed=True, lowered=True, verdict="not_met")
    _judged(tmp_path, "api", "F01", ts="2026-11-01T00:00:00Z")
    _judged(tmp_path, "web", "F02")
    log = [
        {"timestamp": "2026-12-11T00:00:00Z", "correlation_id": f"{A}/F01", "event_type": "task_completed",
         "payload": {"to_state": "done", "issue": "acme/api#1", "close": {"source": "human", "verdict": "not_met"}}},
        {"timestamp": "2026-12-11T00:00:00Z", "correlation_id": f"{A}/F02", "event_type": "task_completed",
         "payload": {"to_state": "done", "issue": "acme/web#2", "close": {"source": "loop", "verdict": "met"}}},
        {"timestamp": "2026-12-12T00:00:00Z", "correlation_id": f"{A}/F03", "event_type": "qa_regression_filed",
         "payload": {"implementation_task_correlation_id": f"{A}/F01/T02", "test_id": "t"}},
    ]
    (root / "events" / f"{A}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in log))
    return root


def test_measures_per_repo(state, tmp_path):
    repos = trust.measure(state, tmp_path)
    api, web = repos["acme/api"], repos["acme/web"]
    assert api["features"] == [f"{A}/F01"]        # the QA feature is not a close to trust
    assert (api["closes_judged"], api["judge_disagreed"], api["judge_lowered"], api["not_met"]) == (3, 1, 1, 1)
    assert api["human_overrides"] == 1 and api["regressions"] == 1
    assert api["disagreement_rate"] == pytest.approx(0.333)
    assert web["closes_judged"] == 1 and web["human_overrides"] == 0  # a loop close is no override
    assert web["disagreement_rate"] == 0.0


def test_since_counts_later_events_only(state, tmp_path):
    assert trust.measure(state, tmp_path, since="2026-12-01")["acme/api"]["closes_judged"] == 2


def test_a_repo_with_no_judged_close_has_no_rate(state, tmp_path):
    (state / "features" / f"{A}.md").write_text(REGISTRY.replace("acme/web", "acme/none"))
    assert trust.measure(state, tmp_path)["acme/none"]["disagreement_rate"] is None


def test_the_command(state, tmp_path, capsys):
    assert cli.main(["trust", "--repos-root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "acme/api: 1 feature(s), 3 close(s) judged; judge disagreed 1 (33%)" in out
    assert "nothing is merged" in out
    assert cli.main(["trust", "--json", "--repos-root", str(tmp_path), "--initiative", A]) == 0
    assert json.loads(capsys.readouterr().out)["repos"]["acme/web"]["closes_judged"] == 1
