"""#315: `pm transition` keeps what is owed (open needs_human, blocked_by) unless told to drop it."""
from __future__ import annotations

import io

import pytest
import yaml

from specfuse.orchestrator import paths, transition, validate_frontmatter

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
next_step:
  summary: "Waiting on a release and a go"
  owner: human
  blocking_on: "generator release"
  updated: "2026-12-20"
  blocked_by:
    - ref: acme/generator@0.40.*
      kind: release
      until: published
  needs_human:
    - id: nh-1
      what: "Approve the partner contract"
      level: stops
      since: "2026-12-20T09:00:00Z"
    - id: nh-2
      what: "Say go for the launch"
      level: call
      since: "2026-12-20T09:00:00Z"
---

# Pilot
"""


@pytest.fixture
def reg(tmp_path, monkeypatch):
    for d in ("features", "events", "project"):
        (tmp_path / d).mkdir(exist_ok=True)
    path = tmp_path / "features" / f"{INIT}.md"
    path.write_text(REGISTRY)
    monkeypatch.setattr(paths, "state_root", lambda explicit=None: tmp_path)
    return path


def _step(path):
    return yaml.safe_load(path.read_text().split("---")[1]).get("next_step")


def test_parking_keeps_blocked_by_and_open_needs_human(reg, tmp_path):
    out = io.StringIO()
    assert transition.run(tmp_path, INIT, to="blocked", trigger="parked", summary="Parked", owner="human",
                          blocking_on="partner go", commit=False, out=out) == 0
    step = _step(reg)
    assert [b["ref"] for b in step["blocked_by"]] == ["acme/generator@0.40.*"]
    assert [i["id"] for i in step["needs_human"]] == ["nh-1", "nh-2"]
    assert "kept: 2 needs_human item(s) (nh-1, nh-2), 1 blocked_by entry" in out.getvalue()
    _, warnings = validate_frontmatter.check(reg)
    assert not any("needs_human is missing" in w for w in warnings)


def test_a_default_step_keeps_them_beside_its_own_item(reg, tmp_path):
    assert transition.run(tmp_path, INIT, to="blocked", trigger="x", commit=False) == 0
    ids = [i["id"] for i in _step(reg)["needs_human"]]
    assert ids[:2] == ["nh-1", "nh-2"] and "resolve-blocker" in ids


def test_dry_run_names_what_it_keeps(reg, tmp_path):
    out = io.StringIO()
    transition.run(tmp_path, INIT, to="blocked", trigger="x", commit=False, dry_run=True, out=out)
    assert "would keep: 2 needs_human item(s) (nh-1, nh-2), 1 blocked_by entry" in out.getvalue()


def test_drop_owed_drops_and_says_so(reg, tmp_path):
    out = io.StringIO()
    assert transition.run(tmp_path, INIT, to="blocked", trigger="x", summary="Parked", owner="human",
                          commit=False, drop_owed=True, out=out) == 0
    step = _step(reg)
    assert "blocked_by" not in step and "needs_human" not in step
    assert "dropped: 2 needs_human item(s) (nh-1, nh-2), 1 blocked_by entry" in out.getvalue()


def test_a_state_without_next_step_refuses_to_drop_silently(reg, tmp_path):
    with pytest.raises(transition.TransitionError) as exc:
        transition.run(tmp_path, INIT, to="abandoned", trigger="killed", commit=False, dry_run=True)
    assert "--drop-owed" in str(exc.value) and "nh-1" in str(exc.value)
    assert transition.run(tmp_path, INIT, to="abandoned", trigger="killed", commit=False,
                          drop_owed=True) == 0


def test_cli_flag(reg, tmp_path):
    assert transition.main(["--initiative", INIT, "--to", "abandoned", "--trigger", "killed",
                            "--drop-owed", "--no-commit", "--state-root", str(tmp_path)]) == 0


def test_leaving_a_state_satisfies_its_own_default_item(reg, tmp_path):
    assert transition.run(tmp_path, INIT, to="blocked", trigger="x", commit=False) == 0
    assert "resolve-blocker" in [i["id"] for i in _step(reg)["needs_human"]]
    assert transition.run(tmp_path, INIT, to="in_progress", trigger="blocker_resolved", commit=False) == 0
    ids = [i["id"] for i in _step(reg)["needs_human"]]
    assert ids == ["nh-1", "nh-2"], "resolve-blocker is done by leaving blocked; the rest is kept"
