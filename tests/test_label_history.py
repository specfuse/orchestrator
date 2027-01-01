"""`feature_label_changed`: one event per change of a feature issue's `state:*` label (#155).

The poller records the flips it makes (`observed_via: poller_write`) and, on each pass,
the changes made elsewhere, read from the issue's GitHub timeline with GitHub's own
timestamps (`observed_via: github_timeline`). Each change is recorded once.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from specfuse.orchestrator import paths, poller, validate_event

INIT = "INIT-2026-0036"


@pytest.fixture
def init(tmp_path, monkeypatch):
    root = tmp_path / "state"
    (root / "events").mkdir(parents=True)
    monkeypatch.setattr(paths, "state_root", lambda: root)
    i = poller.Initiative(correlation_id=INIT, involved_repos=["acme/api"], autonomy_default="review")
    for fid, num, label in (("F01", 11, "state:done"), ("F02", 12, "state:pending"), ("F03", None, None)):
        f = poller.Feature(fid=fid, ftype="implementation", depends_on=[], assigned_repo="acme/api")
        f.issue_repo, f.issue_number, f.state_label = ("acme/api", num, label) if num else (None, None, None)
        i.features[fid] = f
    return i


def _log(init) -> list[dict]:
    path = paths.state_root() / "events" / f"{INIT}.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()] if path.is_file() else []


TIMELINE = {
    11: [{"at": "2026-12-10T10:00:00Z", "label": "state:pending"},
         {"at": "2026-12-11T10:00:00Z", "label": "state:ready"},
         {"at": "2026-12-12T10:00:00Z", "label": "state:in-progress"},
         {"at": "2026-12-14T10:00:00Z", "label": "state:done"}],
    12: [{"at": "2026-12-10T10:00:00Z", "label": "state:pending"}],
}


def _timeline(repo, number):
    return TIMELINE[number]


# --------------------------------------------------------------------------- #
# timeline reconciliation
# --------------------------------------------------------------------------- #


def test_reconcile_records_external_changes_with_github_time(init):
    assert poller.reconcile_label_history(init, "1.0.0", dry_run=False, timeline=_timeline) == 5
    f01 = [e for e in _log(init) if e["correlation_id"] == f"{INIT}/F01"]
    assert [(e["timestamp"], e["payload"]["from"], e["payload"]["to"]) for e in f01] == [
        ("2026-12-10T10:00:00Z", None, "state:pending"),
        ("2026-12-11T10:00:00Z", "state:pending", "state:ready"),
        ("2026-12-12T10:00:00Z", "state:ready", "state:in-progress"),
        ("2026-12-14T10:00:00Z", "state:in-progress", "state:done"),
    ]
    assert {e["payload"]["observed_via"] for e in f01} == {"github_timeline"}
    assert all(e["event_type"] == "feature_label_changed" and e["source"] == "pm" for e in f01)


def test_reconcile_is_idempotent(init):
    poller.reconcile_label_history(init, "1.0.0", dry_run=False, timeline=_timeline)
    assert poller.reconcile_label_history(init, "1.0.0", dry_run=False, timeline=_timeline) == 0
    assert len(_log(init)) == 5


def test_reconcile_dry_run_writes_nothing(init):
    assert poller.reconcile_label_history(init, "1.0.0", dry_run=True, timeline=_timeline) == 5
    assert _log(init) == []


def test_unreadable_timeline_is_skipped_not_fatal(init, capsys):
    def flaky(repo, number):
        if number == 11:
            raise RuntimeError("boom")
        return TIMELINE[number]

    assert poller.reconcile_label_history(init, "1.0.0", dry_run=False, timeline=flaky) == 1
    assert "label history not read" in capsys.readouterr().out


def test_window_dedups_poller_write_but_not_a_later_repeat():
    recorded = [{"timestamp": "2026-12-11T10:00:00Z", "payload": {"to": "state:ready"}}]
    timeline = [{"at": "2026-12-11T10:00:05Z", "label": "state:ready"},     # same change
                {"at": "2026-12-11T10:00:30Z", "label": "state:blocked-human"},
                {"at": "2026-12-12T10:00:00Z", "label": "state:ready"}]     # ready again, later
    assert poller.unrecorded_label_changes(timeline, recorded) == [
        {"at": "2026-12-11T10:00:30Z", "from": "state:ready", "to": "state:blocked-human"},
        {"at": "2026-12-12T10:00:00Z", "from": "state:blocked-human", "to": "state:ready"},
    ]


# --------------------------------------------------------------------------- #
# poller's own flips
# --------------------------------------------------------------------------- #


def test_flip_records_poller_write_and_timeline_does_not_repeat_it(init, monkeypatch):
    calls = []
    monkeypatch.setattr(poller.subprocess, "run",
                        lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))
    feat = init.features["F02"]
    poller.flip_state_label(init, feat, "state:ready", dry_run=False, version="1.0.0")
    assert calls and calls[0][:3] == ["gh", "issue", "edit"]
    (ev,) = _log(init)
    assert ev["payload"] == {"feature": f"{INIT}/F02", "from": "state:pending", "to": "state:ready",
                             "observed_via": "poller_write"}
    # GitHub stamps the same change a few seconds later
    timeline = {12: TIMELINE[12] + [{"at": ev["timestamp"][:-3] + "07Z", "label": "state:ready"}],
                11: []}
    assert poller.reconcile_label_history(init, "1.0.0", dry_run=False,
                                          timeline=lambda r, n: timeline[n]) == 1  # only `pending`
    assert [e["payload"]["to"] for e in _log(init)] == ["state:ready", "state:pending"]


# --------------------------------------------------------------------------- #
# reading the timeline
# --------------------------------------------------------------------------- #


def test_label_timeline_filters_and_sorts(monkeypatch):
    out = "\n".join(json.dumps(x) for x in [
        {"at": "2026-12-12T10:00:00Z", "label": "state:done"},
        {"at": "2026-12-11T10:00:00Z", "label": "state:ready"},
        {"at": "2026-12-11T11:00:00Z", "label": "state:bogus"},
    ])
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, out + "\n", "")

    monkeypatch.setattr(poller.subprocess, "run", fake_run)
    assert poller.label_timeline("acme/api", 7) == [
        {"at": "2026-12-11T10:00:00Z", "label": "state:ready"},
        {"at": "2026-12-12T10:00:00Z", "label": "state:done"},
    ]
    assert "repos/acme/api/issues/7/timeline" in seen["cmd"]
    assert "--paginate" in seen["cmd"]


def test_label_timeline_failure_raises(monkeypatch):
    monkeypatch.setattr(poller.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "HTTP 404"))
    with pytest.raises(RuntimeError, match="404"):
        poller.label_timeline("acme/api", 7)


# --------------------------------------------------------------------------- #
# schema
# --------------------------------------------------------------------------- #


def test_emitted_events_validate(init, tmp_path):
    poller.reconcile_label_history(init, "1.0.0", dry_run=False, timeline=_timeline)
    path = Path(paths.state_root()) / "events" / f"{INIT}.jsonl"
    assert validate_event.validate(path) == []


@pytest.mark.parametrize("payload", [
    {"feature": f"{INIT}/F01", "from": None, "to": "state:nope", "observed_via": "poller_write"},
    {"feature": f"{INIT}/F01", "from": "state:ready", "to": "state:done", "observed_via": "guess"},
    {"feature": INIT, "from": None, "to": "state:done", "observed_via": "poller_write"},
    {"feature": f"{INIT}/F01", "to": "state:done", "observed_via": "poller_write"},
    {"feature": f"{INIT}/F01", "from": None, "to": "state:done", "observed_via": "poller_write", "x": 1},
])
def test_payload_schema_rejects(payload):
    v = validate_event.load_per_type_validator("feature_label_changed")
    assert list(v.iter_errors(payload))


# --------------------------------------------------------------------------- #
# #306: repeats collapsed, and a summary of what a pass would record
# --------------------------------------------------------------------------- #


def test_back_to_back_same_label_is_one_change():
    timeline = [{"at": "2026-12-10T10:00:00Z", "label": "state:ready"},
                {"at": "2026-12-10T10:05:00Z", "label": "state:ready"},
                {"at": "2026-12-11T10:00:00Z", "label": "state:in-progress"}]
    changes = poller.unrecorded_label_changes(timeline, [])
    assert [(c["from"], c["to"]) for c in changes] == [(None, "state:ready"), ("state:ready", "state:in-progress")]


def test_the_pass_summarises_what_it_records(init, capsys):
    poller.reconcile_label_history(init, "1.0.0", dry_run=True, timeline=_timeline)
    out = capsys.readouterr().out
    assert "5 label change(s) to record, with GitHub's own times (oldest 2026-12-10T10:00:00Z)" in out
