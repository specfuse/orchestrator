"""#265: the runner commits the feature-folder edits it makes, or the loop refuses to start.

The loop hard-stops on tracked, uncommitted feature-folder changes (specfuse/loop#74), since
its per-attempt `git reset --hard` would discard them. Arming a gate (`--approve`, auto-arm)
and a standing re-arm each edit the folder; each must leave it committed.
"""

from __future__ import annotations

import json
import subprocess
import sys
import types
from dataclasses import dataclass, field

import pytest

from specfuse.orchestrator import feature_commit, rearm, runner

A = "INIT-2026-0141"


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def worktree(tmp_path):
    wt = tmp_path / "wt"
    fdir = wt / ".specfuse" / "features" / f"{A}-F01-x"
    fdir.mkdir(parents=True)
    (fdir / "GATE-01.md").write_text("---\ngate: 1\nstatus: awaiting_review\n---\n\n## Reflection notes\n")
    (fdir / "WU-03-next.md").write_text("---\nid: x/T03\nstatus: draft\n---\n")
    (fdir / "WU-02-x.md").write_text("---\nid: INIT-2026-0141/F01/T02\nstatus: blocked_human\nattempts: 1\n---\n")
    (fdir / "events.jsonl").write_text(json.dumps({
        "event_type": "arm_predicate_evaluated", "payload": {"gate": 1, "would_arm": True}}) + "\n"
        + json.dumps({"event_type": "attempt_outcome", "correlation_id": f"{A}/F01/T02",
                      "timestamp": "2026-12-20T10:00:00+00:00", "payload": {
                          "outcome": "could_not_run", "failure_class": "environment",
                          "command": "make test", "output": "connection refused"}}) + "\n")
    _git(wt, "init", "-q")
    _git(wt, "config", "user.email", "t@example.invalid")
    _git(wt, "config", "user.name", "t")
    _git(wt, "config", "commit.gpgsign", "false")
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", "seed")
    return wt, fdir


def _clean(wt):
    return _git(wt, "status", "--porcelain") == ""


def test_approve_gate_commits_its_edits(worktree):
    wt, fdir = worktree
    assert runner.approve_and_commit(fdir, f"{A}/F01", "approve gate (--approve)")
    assert _clean(wt)
    assert f"{A}/F01" in _git(wt, "log", "-1", "--format=%s")
    assert "status: passed" in (fdir / "GATE-01.md").read_text()


@dataclass
class _Decision:
    auto: bool = True
    reasons: list = field(default_factory=list)


def test_auto_arm_commits_its_edits(worktree, tmp_path, monkeypatch):
    wt, fdir = worktree
    state = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (state / d).mkdir(parents=True)
    (state / "project" / "autonomy.yml").write_text("gate_arm: auto-on-plan\n")
    gate_eval = types.ModuleType("specfuse.loop.gate_eval")
    gate_eval.evaluate_off_plan_signal = lambda *a: _Decision()
    pkg = types.ModuleType("specfuse.loop")
    pkg.gate_eval = gate_eval
    monkeypatch.setitem(sys.modules, "specfuse.loop", pkg)
    monkeypatch.setitem(sys.modules, "specfuse.loop.gate_eval", gate_eval)
    assert runner.auto_arm(state, A, {"id": "F01"}, fdir, "review", dry_run=False)
    assert _clean(wt)
    assert "auto-on-plan" in _git(wt, "log", "-1", "--format=%s")


def test_standing_rearm_commits_its_edits(worktree, tmp_path, monkeypatch):
    wt, fdir = worktree
    state = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (state / d).mkdir(parents=True)
    (state / "features" / f"{A}.md").write_text(f"""---
correlation_id: {A}
state: in_progress
involved_repos: [acme/api]
autonomy_default: review
next_step: {{summary: go, owner: runner, updated: "2026-12-20"}}
feature_graph:
  - {{id: F01, type: implementation, depends_on: [], assigned_repo: acme/api, preflight: [ok]}}
history:
  standing_authorizations:
    - {{id: sa-1, text: x, at: "2026-12-01T00:00:00Z", via: chat, scope: [re-arm-non-code-failure]}}
---
""")
    (state / "project" / "preflight.yml").write_text("checks:\n  ok:\n    command: 'true'\n")
    entry = {"id": "F01", "preflight": ["ok"]}
    assert rearm.standing_rearm(state, A, entry, fdir, dry_run=False) == [f"{A}/F01/T02"]
    assert _clean(wt)
    assert "re-arm" in _git(wt, "log", "-1", "--format=%s")


def test_a_commit_that_fails_is_reported(worktree, monkeypatch, capsys):
    wt, fdir = worktree
    (fdir / "GATE-01.md").write_text("changed\n")
    real = feature_commit.subprocess.run

    def failing(cmd, *a, **k):
        if "commit" in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "error: cannot sign")
        return real(cmd, *a, **k)

    monkeypatch.setattr(feature_commit.subprocess, "run", failing)
    assert feature_commit.commit_folder(fdir, "x") is False
    assert "cannot sign" in capsys.readouterr().out
