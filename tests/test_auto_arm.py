"""Arm the next gate without the human when the gate ran on plan (#251).

With `gate_arm: auto-on-plan` in `project/autonomy.yml`, the runner arms a gate the loop
left awaiting review (or a drafted next gate) when the loop's off-plan signal says the gate
ran on plan and the loop's arm predicate recorded `would_arm: true`. Anything else stays the
human's, as before.
"""

from __future__ import annotations

import argparse
import json
import sys
import types
from dataclasses import dataclass, field

import pytest

from specfuse.orchestrator import autonomy, runner

A = "INIT-2026-0111"

REGISTRY = f"""---
correlation_id: {A}
state: in_progress
involved_repos: [acme/api]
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
---

# A
"""


@dataclass
class _Decision:
    auto: bool
    reasons: list = field(default_factory=list)


@pytest.fixture
def loop(monkeypatch):
    """A stand-in for `specfuse.loop.gate_eval`; set `verdict[gate]` to steer it."""
    verdict = {}
    gate_eval = types.ModuleType("specfuse.loop.gate_eval")
    gate_eval.evaluate_off_plan_signal = lambda fdir, gate: verdict.get(gate, _Decision(True))
    pkg = types.ModuleType("specfuse.loop")
    pkg.gate_eval = gate_eval
    monkeypatch.setitem(sys.modules, "specfuse.loop", pkg)
    monkeypatch.setitem(sys.modules, "specfuse.loop.gate_eval", gate_eval)
    return verdict


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / f"{A}.md").write_text(REGISTRY)
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    return root


@pytest.fixture
def feature(tmp_path):
    fdir = tmp_path / "wt" / ".specfuse" / "features" / f"{A}-F01-x"
    fdir.mkdir(parents=True)
    (fdir / "GATE-01.md").write_text("---\ngate: 1\nstatus: awaiting_review\n---\n\n# Gate 1\n\n"
                                     "## Reflection notes\n")
    (fdir / "GATE-01-REVIEW.md").write_text("---\nstatus: passed\n---\n")
    (fdir / "GATE-02.md").write_text("---\ngate: 2\nstatus: open\n---\n")
    (fdir / "WU-03-next.md").write_text("---\nid: x/T03\nstatus: draft\n---\n")
    return fdir


def _predicate(fdir, gate=1, would_arm=True, classes=None):
    with (fdir / "events.jsonl").open("a") as fh:
        fh.write(json.dumps({"event_type": "arm_predicate_evaluated", "payload": {
            "gate": gate, "would_arm": would_arm,
            "classes": classes or {"drift_caps": {"status": "clean", "reason": "ok"}}}}) + "\n")


def _dial(state, value="auto-on-plan"):
    (state / "project" / "autonomy.yml").write_text(f"gate_arm: {value}\n")


ENTRY = {"id": "F01", "type": "implementation"}


# ---- the dial --------------------------------------------------------------


def test_the_dial_defaults_to_review(state):
    assert autonomy.setting(state, A, "gate_arm") == "review"
    _dial(state, "whenever")
    assert autonomy.setting(state, A, "gate_arm") == "review"
    _dial(state)
    assert autonomy.setting(state, A, "gate_arm") == "auto-on-plan"


# ---- the verdict -----------------------------------------------------------


def test_just_closed_gate_skips_review_and_criteria_files(feature):
    gate, path = runner.just_closed_gate(feature)
    assert gate == 1 and path.name == "GATE-01.md"


def test_arms_an_on_plan_gate_whose_predicate_passed(state, feature, loop, capsys):
    _dial(state)
    _predicate(feature)
    why = runner.auto_arm(state, A, ENTRY, feature, "review", dry_run=False)
    assert why == "gate 1 ran on plan and the arm predicate passed"
    assert runner.parse_frontmatter(feature / "GATE-01.md")["status"] == "passed"
    assert runner.parse_frontmatter(feature / "WU-03-next.md")["status"] == "pending"
    assert "armed by the orchestrator under `gate_arm: auto-on-plan`" in (feature / "GATE-01.md").read_text()
    (record,) = (state / ".specfuse-run" / "auto-armed" / f"{A}-F01.jsonl").read_text().splitlines()
    assert json.loads(record)["gate"] == 1


@pytest.mark.parametrize("setup, needle", [
    (lambda f, loop: None, "recorded no arm predicate for gate 1"),
    (lambda f, loop: _predicate(f, would_arm=False, classes={
        "drift_caps": {"status": "fired", "reason": "3 WUs added"}}), "withheld gate 1 (drift_caps: 3 WUs added)"),
    (lambda f, loop: (_predicate(f), loop.__setitem__(1, _Decision(False, ["blocked_human: T02"]))),
     "gate 1 went off plan (blocked_human: T02)"),
    (lambda f, loop: _predicate(f, gate=2), "recorded no arm predicate for gate 1"),
])
def test_anything_short_of_on_plan_stays_for_the_human(state, feature, loop, capsys, setup, needle):
    _dial(state)
    setup(feature, loop)
    assert runner.auto_arm(state, A, ENTRY, feature, "review", dry_run=False) is None
    assert needle in capsys.readouterr().out
    assert runner.parse_frontmatter(feature / "GATE-01.md")["status"] == "awaiting_review"


def test_without_the_loop_nothing_is_armed(state, feature, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "specfuse.loop", None)  # import fails
    _dial(state)
    _predicate(feature)
    assert runner.auto_arm(state, A, ENTRY, feature, "review", dry_run=False) is None
    assert "off-plan signal could not be read" in capsys.readouterr().out


def test_supervised_features_and_the_default_dial_stay_human(state, feature, loop, capsys):
    _predicate(feature)
    assert runner.auto_arm(state, A, ENTRY, feature, "review", dry_run=False) is None  # no dial
    _dial(state)
    assert runner.auto_arm(state, A, {**ENTRY, "autonomy": "supervised"}, feature, "review",
                           dry_run=False) is None
    assert runner.auto_arm(state, A, ENTRY, feature, "supervised", dry_run=False) is None
    assert "supervised, so its gates stay yours" in capsys.readouterr().out
    assert runner.parse_frontmatter(feature / "GATE-01.md")["status"] == "awaiting_review"


def test_dry_run_arms_nothing(state, feature, loop, capsys):
    _dial(state)
    _predicate(feature)
    assert runner.auto_arm(state, A, ENTRY, feature, "review", dry_run=True) is None
    assert "would arm" in capsys.readouterr().out
    assert runner.parse_frontmatter(feature / "GATE-01.md")["status"] == "awaiting_review"


# ---- the runner ------------------------------------------------------------


class _Line:
    def update(self, *a):
        pass

    def note(self, *a):
        pass


def test_runner_arms_and_continues_the_feature(state, feature, loop, tmp_path, monkeypatch, capsys):
    _dial(state)
    _predicate(feature)
    loops = []

    def fake_loop(path, name, dry_run):
        loops.append(name)
        return 0 if len(loops) == 1 else 1   # first pass: gate awaiting review; second: blocked

    monkeypatch.setattr(runner, "run_poller", lambda *a, **k: 0)
    monkeypatch.setattr(runner.poller, "loop_command", lambda *a, **k: ["loop"])
    monkeypatch.setattr(runner, "feature_worktree", lambda *a, **k: (tmp_path / "wt", "worktree"))
    monkeypatch.setattr(runner, "find_adopted_dir", lambda *a: feature)
    monkeypatch.setattr(runner, "plan_complete", lambda *a, **k: False)
    monkeypatch.setattr(runner, "record_dispatch", lambda *a, **k: False)
    monkeypatch.setattr(runner, "run_loop", fake_loop)
    args = argparse.Namespace(dry_run=False, approve=False)
    assert runner.drive(args, state / "features" / f"{A}.md", tmp_path, A, ["acme/api"], _Line()) == 0
    assert len(loops) == 2  # armed, then the next gate ran in the same invocation
    assert f"[auto-arm] {A}/F01: gate 1 ran on plan" in capsys.readouterr().out
