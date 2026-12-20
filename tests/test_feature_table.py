"""The registry's feature-states table is generated, never kept by hand (#156).

A registry opts in by carrying the markers; the poller regenerates the block after each
pass from the event log and the labels it read from GitHub; `specfuse pm status
--feature-table` prints it read only. Content outside the markers is untouched, and a
registry without markers is left alone.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from specfuse.orchestrator import paths, poller, status

REGISTRY = """---
correlation_id: INIT-2026-0036
state: in_progress
involved_repos:
  - acme/Backend
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/Backend
  - id: F02
    type: implementation
    depends_on: [F01]
    assigned_repo: acme/Backend
next_step:
  summary: "Runner"
  owner: runner
  updated: "2026-12-19"
---

# Banking

Prose before.

## Feature issues

{block}

## Assurance

Prose after.
"""

STALE = """<!-- specfuse:feature-states:begin -->
| F01 | hand-edited | ready |
<!-- specfuse:feature-states:end -->"""


def _ev(ts, cid, etype, payload, source="pm"):
    return {"timestamp": ts, "correlation_id": cid, "event_type": etype, "source": source,
            "source_version": "1.0.0", "payload": payload}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / "INIT-2026-0036.md").write_text(REGISTRY.replace("{block}", STALE))
    events = [
        _ev("2026-12-10T10:00:00Z", "INIT-2026-0036/F01", "task_ready", {"issue": "acme/Backend#1"}),
        _ev("2026-12-12T09:30:00Z", "INIT-2026-0036/F01", "feature_label_changed",
            {"feature": "INIT-2026-0036/F01", "from": "state:ready", "to": "state:in-progress",
             "observed_via": "github_timeline"}),
        _ev("2026-12-10T10:00:00Z", "INIT-2026-0036/F02", "task_created", {"issue": "acme/Backend#2"}),
    ]
    (root / "events" / "INIT-2026-0036.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
    monkeypatch.setattr(paths, "state_root", lambda explicit=None: root)
    return root


def _registry(repo: Path) -> Path:
    return repo / "features" / "INIT-2026-0036.md"


EXPECTED_ROWS = [
    "| Feature | Type | Repo | Issue | State | Since | Depends on |",
    "|---|---|---|---|---|---|---|",
    "| F01 | implementation | acme/Backend | acme/Backend#1 | in-progress | 2026-12-12 | - |",
    "| F02 | implementation | acme/Backend | acme/Backend#2 | pending | 2026-12-10 | F01 |",
]


def test_regenerates_only_inside_the_markers(repo):
    before = _registry(repo).read_text()
    assert status.update_feature_table(_registry(repo), repo) is True
    after = _registry(repo).read_text()
    for row in EXPECTED_ROWS:
        assert row in after
    assert "hand-edited" not in after
    head, tail = before.split(status.TABLE_BEGIN)[0], before.split(status.TABLE_END)[1]
    assert after.startswith(head) and after.endswith(tail)


def test_second_run_is_a_no_op(repo):
    status.update_feature_table(_registry(repo), repo)
    text = _registry(repo).read_text()
    assert status.update_feature_table(_registry(repo), repo) is False
    assert _registry(repo).read_text() == text


def test_registry_without_markers_is_left_alone(repo):
    _registry(repo).write_text(REGISTRY.replace("{block}", "| F01 | x |"))
    before = _registry(repo).read_text()
    assert status.update_feature_table(_registry(repo), repo) is False
    assert _registry(repo).read_text() == before


def test_dry_run_writes_nothing(repo):
    before = _registry(repo).read_text()
    assert status.update_feature_table(_registry(repo), repo, dry_run=True) is True
    assert _registry(repo).read_text() == before


def test_live_github_labels_win(repo):
    status.update_feature_table(_registry(repo), repo, live={
        "F01": {"state": "state:done", "issue": "acme/Backend#1"}, "F02": {"state": None, "issue": None}})
    text = _registry(repo).read_text()
    assert "| F01 | implementation | acme/Backend | acme/Backend#1 | done | - | - |" in text
    assert "| F02 | implementation | acme/Backend | acme/Backend#2 | pending | 2026-12-10 | F01 |" in text


def test_poller_refreshes_after_its_pass(repo):
    init = poller.load_initiative(_registry(repo))
    init.features["F01"].state_label = "state:in-review"
    init.features["F01"].issue_repo, init.features["F01"].issue_number = "acme/Backend", 1
    poller.refresh_feature_table(init, dry_run=False)
    assert "| F01 | implementation | acme/Backend | acme/Backend#1 | in-review |" in _registry(repo).read_text()


def test_status_prints_the_table_read_only(repo, capsys):
    before = _registry(repo).read_text()
    assert status.main(["--state-root", str(repo), "--feature-table"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("## INIT-2026-0036\n\n" + status.TABLE_BEGIN)
    for row in EXPECTED_ROWS:
        assert row in out
    assert _registry(repo).read_text() == before
