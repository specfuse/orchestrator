"""#304: an initiative that is not generating or in_progress gets no recompute and no dispatch."""
from __future__ import annotations

import datetime as dt

import pytest
import yaml

from specfuse.orchestrator import paths, poller, transition

INIT = "INIT-2026-0040"

REGISTRY = """---
correlation_id: INIT-2026-0040
state: {state}
involved_repos: [acme/api]
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
  - id: F02
    type: implementation
    depends_on: [F01]
    assigned_repo: acme/api
next_step:
  summary: "Parked until the partner is ready"
  owner: human
  blocking_on: "partner go"
{hold}  updated: "2026-12-20"
  needs_human:
    - id: nh-1
      what: "Tell us when the partner is ready"
      level: call
      since: "2026-12-20T09:00:00Z"
---

# Pilot
"""


class _Backend(poller.StubDispatch):
    def __init__(self):
        self.calls = []

    def dispatch(self, init, feat, dry_run):
        self.calls.append(feat.fid)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    for d in ("events", "features", "project"):
        (tmp_path / d).mkdir(exist_ok=True)
    monkeypatch.setattr(paths, "state_root", lambda explicit=None: tmp_path)
    flips = []
    monkeypatch.setattr(poller, "hydrate_from_github", lambda i: None)
    monkeypatch.setattr(poller, "flip_state_label", lambda init, feat, new, dry, v: flips.append((feat.fid, new)))
    monkeypatch.setattr(poller, "reconcile_label_history", lambda *a, **k: 0)
    monkeypatch.setattr(poller, "watch_blockers", lambda *a, **k: False)
    monkeypatch.setattr(poller, "pm_version", lambda: "1.25.0")

    def make(state, hold=""):
        reg = tmp_path / "features" / f"{INIT}.md"
        reg.write_text(REGISTRY.format(state=state, hold=hold))
        init = poller.load_initiative(reg)
        init.features["F01"].state_label = "state:done"
        init.features["F02"].state_label = "state:pending"
        init.features["F02"].issue_number = 2
        return init, reg
    return make, flips, tmp_path


@pytest.mark.parametrize("state", ["blocked", "planning", "plan_review"])
def test_a_held_initiative_gets_no_recompute_and_no_dispatch(setup, capsys, state):
    make, flips, _ = setup
    init, _ = make(state)
    backend = _Backend()
    poller.run_pass(init, backend, dry_run=False)
    out = capsys.readouterr().out
    assert flips == [] and backend.calls == []
    assert f"held: initiative is {state}" in out and "partner go" in out


def test_an_in_progress_initiative_still_recomputes(setup):
    make, flips, _ = setup
    init, _ = make("in_progress")
    poller.run_pass(init, _Backend(), dry_run=False)
    assert ("F02", "state:ready") in flips


def test_a_passed_hold_date_asks_the_person_and_does_not_unblock(setup, capsys):
    make, flips, root = setup
    init, reg = make("blocked", hold='  hold_until: "2026-12-31"\n')
    poller.run_pass(init, _Backend(), dry_run=False)
    fm = yaml.safe_load(reg.read_text().split("---")[1])
    assert fm["state"] == "blocked" and flips == []
    items = fm["next_step"]["needs_human"]
    assert any(i["id"].startswith("hold-date") and "2026-12-31" in i["what"] for i in items)
    poller.run_pass(poller.load_initiative(reg), _Backend(), dry_run=False)
    fm = yaml.safe_load(reg.read_text().split("---")[1])
    assert sum(i["id"].startswith("hold-date") for i in fm["next_step"]["needs_human"]) == 1, "asked once"


def test_a_future_hold_date_asks_nothing(setup):
    make, _, _ = setup
    future = (dt.date.today() + dt.timedelta(days=30)).isoformat()
    init, reg = make("blocked", hold=f'  hold_until: "{future}"\n')
    poller.run_pass(init, _Backend(), dry_run=False)
    assert "hold-date" not in reg.read_text()


def test_transition_to_blocked_records_hold_until(setup):
    make, _, root = setup
    _, reg = make("in_progress")
    rc = transition.run(root, INIT, to="blocked", trigger="parked", summary="Parked", owner="human",
                        blocking_on="partner go", hold_until="2027-02-01", commit=False)
    assert rc == 0
    fm = yaml.safe_load(reg.read_text().split("---")[1])
    assert fm["state"] == "blocked" and fm["next_step"]["hold_until"] == "2027-02-01"


def test_hold_until_only_with_blocked(setup):
    make, _, root = setup
    make("in_progress")
    with pytest.raises(transition.TransitionError):
        transition.run(root, INIT, to="done", trigger="x", hold_until="2027-02-01", commit=False, dry_run=True)
