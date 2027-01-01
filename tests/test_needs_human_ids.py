"""#305: every open needs_human item carries an id; pm tooling always writes one."""
from __future__ import annotations

import pytest
import yaml

from specfuse.orchestrator import answer, paths, poller, transition, validate_frontmatter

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
next_step:
  summary: "Waiting on you"
  owner: human
  updated: "2026-12-20"
  needs_human:
    - what: "Pick a date for the launch"
      level: call
      since: "2026-12-20T09:00:00Z"
{history}---

# Pilot
"""

HISTORY = """history:
  needs_human_answered:
    - id: plan-approval
      what: "Review and approve the initiative plan"
      level: stops
      since: "2026-12-01T09:00:00Z"
      answer: {text: "approved", at: "2026-12-02T09:00:00Z", via: chat}
"""


def _reg(tmp_path, monkeypatch, state="in_progress", history=""):
    for d in ("features", "events", "project"):
        (tmp_path / d).mkdir(exist_ok=True)
    reg = tmp_path / "features" / f"{INIT}.md"
    reg.write_text(REGISTRY.format(state=state, history=history))
    monkeypatch.setattr(paths, "state_root", lambda explicit=None: tmp_path)
    return reg


def _fm(reg):
    return yaml.safe_load(reg.read_text().split("---")[1])


def test_validate_warns_on_an_open_item_without_an_id(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    warnings = validate_frontmatter.needs_human_findings(_fm(reg), "features/x.md")
    assert any("needs_human[0] has no `id`" in w and "id: nh-1" in w for w in warnings)


def test_answer_by_what_names_the_fix_when_items_have_no_id(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    with pytest.raises(answer.AnswerError) as exc:
        answer.select(_fm(reg)["next_step"], what="something else")
    assert "give each item an `id`" in str(exc.value)


@pytest.mark.parametrize("to", ["plan_review", "blocked"])
def test_default_steps_carry_ids(to):
    step = poller._default_next_step(to)
    assert all(item.get("id") for item in step["needs_human"])


def test_transition_gives_a_fresh_id_when_history_holds_it(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch, state="in_progress", history=HISTORY)
    assert transition.run(tmp_path, INIT, to="blocked", trigger="x", commit=False) == 0
    fm = _fm(reg)
    ids = [i["id"] for i in fm["next_step"]["needs_human"]]
    assert ids and all(ids)
    errors, _ = validate_frontmatter.check(reg)
    assert errors == []
