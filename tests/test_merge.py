"""Merge-ready notices and native auto-merge, gated on measured trust (#255 A and C)."""

from __future__ import annotations

import json
import subprocess

import pytest

from specfuse.orchestrator import limits, merge, paths

A = "INIT-2026-0161"
URL = "https://github.com/acme/api/pull/9"

REGISTRY = f"""---
correlation_id: {A}
state: in_progress
involved_repos: [acme/api]
autonomy_default: auto
next_step:
  summary: "go"
  owner: runner
  updated: "2026-12-20"
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
---

# A
"""

GOOD = """repos:
  acme/api:
    auto_merge: true
    thresholds:
      since: 2026-12-01
      min_closes_judged: 2
      max_disagreement_rate: 0.1
      max_human_overrides: 0
      max_regressions: 0
"""


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / f"{A}.md").write_text(REGISTRY)
    (root / "events" / f"{A}.jsonl").write_text(json.dumps({
        "timestamp": "2026-12-20T00:00:00Z", "correlation_id": f"{A}/F01", "event_type": "feature_dispatched",
        "payload": {"repo": "acme/api", "worktree": str(tmp_path / "wt"), "branch": f"feat/{A}-F01-x"}}) + "\n")
    fdir = tmp_path / "wt" / ".specfuse" / "features" / f"{A}-F01-x"
    fdir.mkdir(parents=True)
    for _ in range(2):
        with (fdir / "events.jsonl").open("a") as fh:
            fh.write(json.dumps({"timestamp": "2026-12-10T00:00:00Z", "event_type": "judged",
                                 "payload": {"verdict": "met", "disagreed": False, "lowered": False}}) + "\n")
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    return root, tmp_path, fdir


@pytest.fixture
def github(monkeypatch):
    calls = []
    pr = {"number": 9, "url": URL, "isDraft": False, "headRefOid": "abc", "autoMergeRequest": None,
          "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}]}

    def fake(args):
        calls.append(args)
        if args[:2] == ["pr", "list"]:
            return subprocess.CompletedProcess(args, 0, json.dumps([pr]), "")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(merge, "gh", fake)
    return calls, pr


def _merge_calls(calls):
    return [c for c in calls if c[:2] == ["pr", "merge"]]


def test_the_seed_lists_no_repo(state):
    root, _tmp, _f = state
    (root / "project" / "merge.yml").write_text(paths.substrate("templates", "merge.yml").read_text())
    assert merge.load_config(root) == ({}, [])


def test_a_repo_needs_every_threshold(state):
    root, _tmp, _f = state
    (root / "project" / "merge.yml").write_text(GOOD.replace("      max_regressions: 0\n", ""))
    config, problems = merge.load_config(root)
    assert config["acme/api"]["auto_merge"] is False and config["acme/api"]["thresholds"] is None
    assert "needs max_regressions" in problems[0]


def test_notice_without_config_and_no_auto_merge(state, github):
    root, tmp, _f = state
    calls, _pr = github
    (notice,) = merge.review(root, tmp, A)
    assert notice.key == f"merge-ready:{URL}:abc"
    assert "ready to merge" in notice.message and "thresholds not set" in notice.message
    assert _merge_calls(calls) == []


def test_auto_merge_when_under_every_threshold(state, github):
    root, tmp, _f = state
    calls, _pr = github
    (root / "project" / "merge.yml").write_text(GOOD)
    notices = merge.review(root, tmp, A)
    assert [n.key.split(":")[0] for n in notices] == ["merge-ready", "auto-merge"]
    assert "under its thresholds" in notices[0].message
    assert _merge_calls(calls) == [["pr", "merge", URL, "--auto", "--squash"]]
    # Not enabled twice.
    merge.review(root, tmp, A)
    assert len(_merge_calls(calls)) == 1


@pytest.mark.parametrize("change", [
    lambda root, fdir, pr: (root / "features" / f"{A}.md").write_text(REGISTRY.replace("autonomy_default: auto", "autonomy_default: review")),
    lambda root, fdir, pr: (root / "project" / "merge.yml").write_text(GOOD.replace("min_closes_judged: 2", "min_closes_judged: 5")),
    lambda root, fdir, pr: (root / "project" / "merge.yml").write_text(GOOD.replace("auto_merge: true", "auto_merge: false")),
    lambda root, fdir, pr: limits.stop(root, A, "freeze"),
])
def test_no_auto_merge_otherwise(state, github, change):
    root, tmp, fdir = state
    calls, pr = github
    (root / "project" / "merge.yml").write_text(GOOD)
    change(root, fdir, pr)
    merge.review(root, tmp, A)
    assert not [c for c in _merge_calls(calls) if "--auto" in c]


@pytest.mark.parametrize("change", [
    lambda fdir, pr: pr.update(isDraft=True),
    lambda fdir, pr: pr.update(statusCheckRollup=[{"status": "IN_PROGRESS", "conclusion": None}]),
    lambda fdir, pr: pr.update(statusCheckRollup=[{"status": "COMPLETED", "conclusion": "FAILURE"}]),
    lambda fdir, pr: (fdir / "events.jsonl").open("a").write(json.dumps({"timestamp": "2026-12-11T00:00:00Z",
        "event_type": "judged", "payload": {"verdict": "met", "disagreed": True}}) + "\n"),
])
def test_not_ready_means_no_notice(state, github, change):
    root, tmp, fdir = state
    _calls, pr = github
    change(fdir, pr)
    assert merge.review(root, tmp, A) == []


def test_a_breach_cancels_auto_merge(state, github):
    root, tmp, fdir = state
    calls, _pr = github
    (root / "project" / "merge.yml").write_text(GOOD)
    merge.review(root, tmp, A)
    with (fdir / "events.jsonl").open("a") as fh:   # the judge starts disagreeing
        for _ in range(2):
            fh.write(json.dumps({"timestamp": "2026-12-12T00:00:00Z", "event_type": "judged",
                                 "payload": {"verdict": "not_met", "disagreed": True}}) + "\n")
    notices = merge.review(root, tmp, A)
    assert ["pr", "merge", URL, "--disable-auto"] in calls
    assert any(n.key == f"auto-merge-cancelled:{URL}" and "disagreement rate" in n.message for n in notices)


def test_a_stop_cancels_auto_merge(state, github):
    root, tmp, _f = state
    calls, _pr = github
    (root / "project" / "merge.yml").write_text(GOOD)
    merge.review(root, tmp, A)
    limits.stop(root, None, "freeze")
    merge.review(root, tmp, A)
    assert ["pr", "merge", URL, "--disable-auto"] in calls
