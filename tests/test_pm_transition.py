# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""`specfuse pm transition`: one checked writer of an initiative's state (#272)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from specfuse.orchestrator import cli, poller, transition

REPO = Path(__file__).resolve().parent.parent
INIT = "INIT-2026-0040"

REGISTRY = """---
correlation_id: INIT-2026-0040
state: {state}
{next_step}involved_repos:
  - acme/api
autonomy_default: review
feature_graph:
- id: F01
  type: implementation
  depends_on: []
  assigned_repo: acme/api
---

# Banking change requests
"""

STEP = """next_step:
  summary: "Decompose the initiative"
  owner: pm-agent
  updated: "2026-12-19"
  needs_human_answered:
  - id: scope
    what: "Which banks?"
    level: call
    since: "2026-12-18T10:00:00Z"
    answer:
      text: "All of them"
      at: "2026-12-18T11:00:00Z"
      via: chat
"""


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout


@pytest.fixture
def repo(tmp_path):
    def make(state="planning", next_step=STEP, log_to=None):
        (tmp_path / "features").mkdir(exist_ok=True)
        (tmp_path / "events").mkdir(exist_ok=True)
        (tmp_path / "project").mkdir(exist_ok=True)
        (tmp_path / "features" / f"{INIT}.md").write_text(REGISTRY.format(state=state, next_step=next_step))
        if log_to:
            ev = poller.event_skeleton(INIT, "feature_state_changed", "pm", "1.0.0",
                                       {"from_state": "validating", "to_state": log_to, "trigger": "x"})
            (tmp_path / "events" / f"{INIT}.jsonl").write_text(json.dumps(ev) + "\n")
        _git(tmp_path, "init", "-q")
        _git(tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
        _git(tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "seed")
        return tmp_path
    return make


def _fm(root: Path) -> dict:
    text = (root / "features" / f"{INIT}.md").read_text()
    return yaml.safe_load(text.split("---\n")[1])


def _events(root: Path) -> list[dict]:
    log = root / "events" / f"{INIT}.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines() if line.strip()] if log.is_file() else []


def test_edges_are_read_from_the_vocabulary():
    found = transition.edges()
    assert ("planning", "plan_review") in found
    assert ("blocked", "in_progress") in found
    assert ("done", "in_progress") not in found
    assert not any("*" in a or "*" in b for a, b in found)


def test_edges_match_the_shipped_rule():
    found = transition.edges(REPO / "shared" / "rules" / "state-vocabulary.md")
    assert found == transition.edges()
    assert len(found) == 10


def test_a_legal_edge_writes_state_next_step_event_and_one_commit(repo, monkeypatch):
    root = repo()
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@t")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@t")
    rc = transition.run(root, INIT, to="plan_review", trigger="plan_ready")
    assert rc == 0
    fm = _fm(root)
    assert fm["state"] == "plan_review"
    assert fm["next_step"]["summary"] == poller.NEXT_STEP_DEFAULTS["plan_review"]["summary"]
    assert fm["history"]["needs_human_answered"][0]["id"] == "scope", "history kept"
    [ev] = _events(root)
    assert ev["event_type"] == "feature_state_changed"
    assert ev["payload"]["from_state"] == "planning" and ev["payload"]["to_state"] == "plan_review"
    assert ev["payload"]["trigger"] == "plan_ready"
    assert ev["payload"]["next_step"]["owner"] == fm["next_step"]["owner"]
    assert _git(root, "log", "--format=%s", "-1").strip() == \
        f"chore({INIT}): planning -> plan_review (plan_ready)"
    assert _git(root, "status", "--porcelain").strip() == ""


def test_a_given_next_step_is_used(repo):
    root = repo()
    rc = transition.run(root, INIT, to="plan_review", trigger="plan_ready", summary="Review F01",
                        owner="human", commit=False)
    assert rc == 0
    assert _fm(root)["next_step"]["summary"] == "Review F01"
    assert _fm(root)["next_step"]["owner"] == "human"


def test_a_terminal_state_removes_next_step(repo):
    root = repo(state="in_progress", next_step=STEP.replace("Decompose the initiative", "Run F01"))
    assert transition.run(root, INIT, to="done", trigger="all_features_done", commit=False) == 0
    fm = _fm(root)
    assert fm["state"] == "done" and "next_step" not in fm
    assert fm["history"]["needs_human_answered"], "history outlives next_step"
    assert "next_step" not in _events(root)[0]["payload"]


def test_a_next_step_on_a_terminal_state_is_refused(repo):
    root = repo(state="in_progress")
    with pytest.raises(transition.TransitionError):
        transition.run(root, INIT, to="done", trigger="x", summary="s", owner="human", commit=False)


def test_an_illegal_edge_is_refused_and_nothing_written(repo):
    root = repo()
    before = (root / "features" / f"{INIT}.md").read_text()
    with pytest.raises(transition.TransitionError) as exc:
        transition.run(root, INIT, to="done", trigger="x", commit=False)
    assert "not an edge" in exc.value.args[0] and "plan_review" in exc.value.args[0]
    assert (root / "features" / f"{INIT}.md").read_text() == before
    assert _events(root) == []


def test_drift_between_registry_and_log_is_refused(repo):
    root = repo(state="planning", log_to="plan_review")
    with pytest.raises(transition.TransitionError) as exc:
        transition.run(root, INIT, to="plan_review", trigger="x", commit=False)
    assert "event log" in exc.value.args[0]


def test_an_agreeing_log_is_accepted(repo):
    root = repo(state="planning", log_to="planning")
    assert transition.run(root, INIT, to="plan_review", trigger="plan_ready", commit=False) == 0
    assert len(_events(root)) == 2


def test_repo_scoped_owner_needs_a_repo(repo):
    root = repo(state="generating")
    with pytest.raises(transition.TransitionError):
        transition.run(root, INIT, to="in_progress", trigger="x", summary="s", owner="component-loop",
                       commit=False)


def test_dry_run_writes_nothing(repo, capsys):
    root = repo()
    before = (root / "features" / f"{INIT}.md").read_text()
    assert transition.run(root, INIT, to="plan_review", trigger="plan_ready", dry_run=True) == 0
    out = capsys.readouterr().out
    assert "would set" in out and "would commit" in out
    assert (root / "features" / f"{INIT}.md").read_text() == before
    assert _events(root) == []


def test_roadmap_block_is_projected_and_committed(repo):
    root = repo()
    (root / "roadmap.md").write_text(f"# Roadmap\n\n## {INIT} Banking\n\n**State: planning**\n")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "roadmap")
    out = []

    class W:
        def write(self, s):
            out.append(s)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "t"], check=True)
    assert transition.run(root, INIT, to="plan_review", trigger="plan_ready", out=W()) == 0
    assert "**Next step.**" in (root / "roadmap.md").read_text()
    assert "wrote roadmap.md\n" in out
    assert "roadmap.md" in _git(root, "show", "--name-only", "--format=", "HEAD")


def test_cli_routes_transition(repo, capsys):
    root = repo()
    rc = cli.main(["transition", "--initiative", INIT, "--to", "plan_review", "--trigger", "plan_ready",
                   "--state-root", str(root), "--dry-run"])
    assert rc == 0
    assert "would set" in capsys.readouterr().out


def test_cli_reports_an_illegal_edge_with_exit_2(repo, capsys):
    root = repo()
    rc = cli.main(["transition", "--initiative", INIT, "--to", "done", "--trigger", "x",
                   "--state-root", str(root), "--no-commit"])
    assert rc == 2
    assert "nothing written" in capsys.readouterr().err
