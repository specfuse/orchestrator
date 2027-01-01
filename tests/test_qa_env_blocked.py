"""#303: a QA run blocked by the environment is recorded, and shown as such."""
from __future__ import annotations

import json
import subprocess
import sys

from specfuse.orchestrator import poller, status

INIT = "INIT-2026-0040"

REGISTRY = """---
correlation_id: INIT-2026-0040
state: in_progress
involved_repos: [acme/api]
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
  - id: F02
    type: qa_execution
    depends_on: [F01]
    assigned_repo: acme/api
next_step:
  summary: "Run the plan"
  owner: qa-agent
  owner_repo: acme/api
  updated: "2026-12-20"
---

# Pilot
"""


def _blocked(ts="2026-12-21T10:00:00Z"):
    ev = poller.event_skeleton(f"{INIT}/F02", "task_blocked", "qa", "1.10.0", {
        "reason": "environment",
        "detail": "identity provider unreachable: connection refused on every test",
        "plan_path": "/product/test-plans/INIT-2026-0040-F02.md",
        "plan_hash": "b" * 40,
        "commit_sha": "c" * 40,
        "blocked_tests": 7,
    })
    ev["timestamp"] = ts
    return ev


def _root(tmp_path, events):
    for d in ("features", "events", "project"):
        (tmp_path / d).mkdir(exist_ok=True)
    (tmp_path / "features" / f"{INIT}.md").write_text(REGISTRY)
    (tmp_path / "events" / f"{INIT}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return tmp_path


def test_the_event_validates(tmp_path):
    f = tmp_path / "ev.json"
    f.write_text(json.dumps(_blocked()))
    r = subprocess.run([sys.executable, "-m", "specfuse.orchestrator.validate_event", "--file", str(f)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_status_shows_blocked_by_the_environment_with_the_attempt_time(tmp_path):
    root = _root(tmp_path, [_blocked()])
    view = status.initiative_view(root / "features" / f"{INIT}.md", root, tmp_path)
    f02 = next(f for f in view["features"] if f["id"] == "F02")
    assert f02["label"]["state"] == "state:blocked-human"
    assert f02["blocked"] == {"reason": "environment", "at": "2026-12-21T10:00:00Z",
                              "detail": "identity provider unreachable: connection refused on every test"}
    text = status.render_text(status.build_status(root, tmp_path, initiative=INIT))
    assert "blocked by the environment (last attempt 2026-12-21T10:00:00Z)" in text


def test_a_later_start_clears_the_blocked_view(tmp_path):
    started = poller.event_skeleton(f"{INIT}/F02", "task_started", "qa", "1.10.0", {"issue": "acme/api#2"})
    started["timestamp"] = "2026-12-22T10:00:00Z"
    root = _root(tmp_path, [_blocked(), started])
    view = status.initiative_view(root / "features" / f"{INIT}.md", root, tmp_path)
    assert next(f for f in view["features"] if f["id"] == "F02")["blocked"] is None


def test_an_environment_block_is_not_a_regression_signal():
    """qa-regression reacts to qa_execution_failed only; the QA close predicate sees no run."""
    from specfuse.orchestrator import qa_close

    assert qa_close.latest_run([_blocked()], f"{INIT}/F02") is None
    ok, _ = qa_close.verdict([_blocked()], f"{INIT}/F02")
    assert not ok
