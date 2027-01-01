"""#300: a feature with no issue label takes its doneness from the initiative's event log."""
from __future__ import annotations

import json

from specfuse.orchestrator import paths, poller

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
    type: implementation
    depends_on: []
    assigned_repo: acme/api
next_step:
  summary: "Finish"
  owner: runner
  updated: "2026-12-20"
---

# Pilot
"""


def _ev(fid, etype, ts, payload=None):
    ev = poller.event_skeleton(f"{INIT}/{fid}", etype, "merge-watcher", "1.0.0", payload or {})
    ev["timestamp"] = ts
    return ev


def _done(fid, ts="2026-12-20T10:00:00Z"):
    return _ev(fid, "task_completed", ts, {"pr_url": "https://github.com/acme/api/pull/1",
                                           "merge_commit_sha": "a" * 40})


def _setup(tmp_path, monkeypatch, events):
    for d in ("events", "features", "project"):
        (tmp_path / d).mkdir(exist_ok=True)
    reg = tmp_path / "features" / f"{INIT}.md"
    reg.write_text(REGISTRY)
    (tmp_path / "events" / f"{INIT}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    monkeypatch.setattr(paths, "state_root", lambda explicit=None: tmp_path)
    return poller.load_initiative(reg)


def _closed(tmp_path):
    return '"to_state": "done"' in (tmp_path / "events" / f"{INIT}.jsonl").read_text()


def test_issueless_features_completed_in_the_log_close_the_initiative(tmp_path, monkeypatch, capsys):
    init = _setup(tmp_path, monkeypatch, [_done("F01"), _done("F02")])
    poller.hydrate_from_events(init)
    assert poller.is_done(init.features["F01"]) and poller.is_done(init.features["F02"])
    poller.progress_initiative(init, dry_run=False, version="1.0.0")
    assert _closed(tmp_path)


def test_one_feature_not_completed_holds(tmp_path, monkeypatch, capsys):
    init = _setup(tmp_path, monkeypatch, [_done("F01"), _ev("F02", "task_started", "2026-12-20T09:00:00Z")])
    poller.hydrate_from_events(init)
    poller.progress_initiative(init, dry_run=True, version="1.0.0")
    out = capsys.readouterr().out
    assert "1/2 features done or abandoned" in out and "1 from the event log" in out
    assert not _closed(tmp_path)


def test_the_label_wins_over_a_conflicting_event(tmp_path, monkeypatch):
    init = _setup(tmp_path, monkeypatch, [_done("F01"), _done("F02")])
    init.features["F01"].state_label = "state:in-progress"
    init.features["F01"].issue_number = 7
    poller.hydrate_from_events(init)
    assert init.features["F01"].event_state is None
    assert not poller.is_done(init.features["F01"])


def test_task_completed_is_final(tmp_path, monkeypatch):
    late = _ev("F01", "task_started", "2026-12-21T09:00:00Z")
    init = _setup(tmp_path, monkeypatch, [_done("F01"), late])
    poller.hydrate_from_events(init)
    assert poller.is_done(init.features["F01"])


def test_abandoned_in_the_log_drains(tmp_path, monkeypatch):
    abandoned = _ev("F02", "feature_label_changed", "2026-12-20T11:00:00Z",
                    {"from": "state:ready", "to": "state:abandoned", "issue": "acme/api#9"})
    init = _setup(tmp_path, monkeypatch, [_done("F01"), abandoned])
    poller.hydrate_from_events(init)
    assert poller.is_drained(init.features["F02"]) and not poller.is_done(init.features["F02"])


def test_the_report_names_the_source(tmp_path, monkeypatch, capsys):
    init = _setup(tmp_path, monkeypatch, [_done("F01")])
    init.features["F02"].state_label, init.features["F02"].issue_number = "state:ready", 3
    init.features["F02"].issue_repo = "acme/api"
    poller.hydrate_from_events(init)
    poller.report_features(init)
    out = capsys.readouterr().out
    assert "F01 state:done (event log)" in out and "(no issue)" in out
    assert "F02 state:ready" in out and "acme/api#3" in out
