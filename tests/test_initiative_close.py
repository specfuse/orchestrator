"""The poller's initiative close (#297): an open needs_human item holds it; abandoned features drain."""
from __future__ import annotations

import pytest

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
  owner: {owner}
  updated: "2026-12-20"
{needs}---

# Pilot
"""

NEEDS = """  needs_human:
    - what: "Schedule the test-plan run or waive it?"
      level: call
      since: "2026-12-20"
"""


def _init(tmp_path, monkeypatch, labels, needs=""):
    for d in ("events", "features", "project"):
        (tmp_path / d).mkdir(exist_ok=True)
    reg = tmp_path / "features" / f"{INIT}.md"
    reg.write_text(REGISTRY.format(owner="human" if needs else "runner", needs=needs))
    monkeypatch.setattr(paths, "state_root", lambda explicit=None: tmp_path)
    init = poller.load_initiative(reg)
    for fid, label in labels.items():
        init.features[fid].state_label = label
    return init


def _closed(tmp_path):
    log = tmp_path / "events" / f"{INIT}.jsonl"
    return log.is_file() and '"to_state": "done"' in log.read_text()


def test_open_needs_human_holds_the_close(tmp_path, monkeypatch, capsys):
    init = _init(tmp_path, monkeypatch, {"F01": "state:done", "F02": "state:done"}, NEEDS)
    poller.progress_initiative(init, dry_run=False, version="1.0.0")
    out = capsys.readouterr().out
    assert "1 item(s) owed by a person" in out and "Schedule the test-plan run" in out
    assert not _closed(tmp_path)
    assert "state: in_progress" in (tmp_path / "features" / f"{INIT}.md").read_text()


def test_abandoned_feature_counts_as_drained(tmp_path, monkeypatch, capsys):
    init = _init(tmp_path, monkeypatch, {"F01": "state:done", "F02": "state:abandoned"})
    poller.progress_initiative(init, dry_run=False, version="1.0.0")
    assert _closed(tmp_path)


@pytest.mark.parametrize("label", ["state:blocked-human", "state:pending", "state:ready", "state:in-review"])
def test_unfinished_feature_holds_the_close(tmp_path, monkeypatch, label):
    init = _init(tmp_path, monkeypatch, {"F01": "state:done", "F02": label})
    poller.progress_initiative(init, dry_run=False, version="1.0.0")
    assert not _closed(tmp_path)


def test_every_feature_abandoned_does_not_close_as_done(tmp_path, monkeypatch, capsys):
    """Nothing was delivered: abandoning the initiative is the human's call, not a `done`."""
    init = _init(tmp_path, monkeypatch, {"F01": "state:abandoned", "F02": "state:abandoned"})
    poller.progress_initiative(init, dry_run=False, version="1.0.0")
    assert not _closed(tmp_path)
    assert "every feature is abandoned" in capsys.readouterr().out


def test_abandoned_does_not_satisfy_a_dependency():
    feat = poller.Feature.__new__(poller.Feature)
    feat.state_label, feat.gh_state, feat.regen_status = "state:abandoned", "OPEN", None
    assert not poller.is_done(feat) and poller.is_drained(feat)


def test_transition_to_done_refuses_an_open_needs_human(tmp_path, monkeypatch):
    from specfuse.orchestrator import transition

    _init(tmp_path, monkeypatch, {}, NEEDS)
    with pytest.raises(transition.TransitionError) as exc:
        transition.run(tmp_path, INIT, to="done", trigger="all_features_done", commit=False, dry_run=True)
    assert exc.value.args[1] == 1
    assert "owed by a person" in str(exc.value) and "specfuse pm answer" in str(exc.value)
