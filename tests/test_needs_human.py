"""Structured `next_step.needs_human` (#152).

Coordinators (the hub's Needs-you panel) read what a person owes an initiative from
`next_step.needs_human` — `{what, do?, level: stops|call, since}` — instead of parsing
`summary` / `blocking_on` prose. The field is optional and additive. `validate-frontmatter`
warns, without failing, when `owner: human` comes without it. The poller writes it on the
human-owned next_steps it produces, and the `feature_state_changed` snapshot accepts it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from specfuse.orchestrator import poller, validate_event, validate_frontmatter

REGISTRY = """---
correlation_id: INIT-2026-0042
state: plan_review
involved_repos:
  - acme/api
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
{next_step}---

# Fixture initiative
"""

NEEDS = """  needs_human:
    - what: "Release Backend #2379 to production"
      do: "gh workflow run deploy-release.yaml --repo acme/api"
      level: stops
      since: "2026-12-19T15:40:00Z"
"""

SINCE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _next_step(owner: str = "human", needs: str = NEEDS) -> str:
    return (
        "next_step:\n"
        '  summary: "Approve the plan"\n'
        f"  owner: {owner}\n"
        f"{needs}"
        '  updated: "2026-12-19"\n'
    )


def _write(tmp_path: Path, next_step: str) -> Path:
    path = tmp_path / "INIT-2026-0042.md"
    path.write_text(REGISTRY.format(next_step=next_step))
    return path


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #


def test_needs_human_validates(tmp_path):
    errors, warnings = validate_frontmatter.check(_write(tmp_path, _next_step()))
    assert errors == []
    assert all("has no `id`" in w for w in warnings), "an id-less owed item only warns (#305)"


def test_do_is_optional(tmp_path):
    needs = NEEDS.replace('      do: "gh workflow run deploy-release.yaml --repo acme/api"\n', "")
    assert validate_frontmatter.validate(_write(tmp_path, _next_step(needs=needs))) == []


def test_level_call_is_accepted(tmp_path):
    needs = NEEDS.replace("level: stops", "level: call")
    assert validate_frontmatter.validate(_write(tmp_path, _next_step(needs=needs))) == []


@pytest.mark.parametrize("needs", [
    NEEDS.replace("level: stops", "level: urgent"),                       # closed enum
    NEEDS.replace('      since: "2026-12-19T15:40:00Z"\n', ""),             # since required
    NEEDS.replace('    - what: "Release Backend #2379 to production"\n      do',
                  "    - do"),                                              # what required
    NEEDS.replace('"2026-12-19T15:40:00Z"', '"2026-12-19"'),                # date-time, not date
    NEEDS.replace('"2026-12-19T15:40:00Z"', "2026-12-19T15:40:00Z"),        # unquoted: a timestamp
    NEEDS + "      who: christian\n",                                       # closed item
    "  needs_human: []\n",                                                  # empty list
])
def test_invalid_needs_human_is_an_error(tmp_path, needs):
    errors = validate_frontmatter.validate(_write(tmp_path, _next_step(needs=needs)))
    assert errors, needs


# --------------------------------------------------------------------------- #
# Warning when a person owns the step but needs_human is missing
# --------------------------------------------------------------------------- #


def test_human_owner_without_needs_human_warns_not_errors(tmp_path):
    path = _write(tmp_path, _next_step(needs=""))
    errors, warnings = validate_frontmatter.check(path)
    assert errors == []
    assert len(warnings) == 1
    assert "needs_human" in warnings[0]
    assert validate_frontmatter.validate(path) == []


def test_non_human_owner_without_needs_human_does_not_warn(tmp_path):
    step = _next_step(owner="runner", needs="")
    assert validate_frontmatter.check(_write(tmp_path, step)) == ([], [])


def test_no_next_step_does_not_warn():
    assert validate_frontmatter.needs_human_findings({"state": "done"}, "x") == []


def test_cli_prints_warning_and_exits_zero(tmp_path, monkeypatch, capsys):
    path = _write(tmp_path, _next_step(needs=""))
    monkeypatch.setattr("sys.argv", ["validate-frontmatter", "--file", str(path)])
    assert validate_frontmatter.main() == 0
    assert "warning:" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# Poller writes it
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("state", sorted(poller.STATES_REQUIRING_NEXT_STEP))
def test_poller_default_needs_human_iff_human_owned(state):
    step = poller._default_next_step(state)
    if step["owner"] == "human":
        assert step["needs_human"], state
        for item in step["needs_human"]:
            assert item["level"] in {"stops", "call"}
            assert SINCE_RE.match(item["since"]), item["since"]
    else:
        assert "needs_human" not in step, state


def test_poller_default_does_not_share_items_between_calls():
    a = poller._default_next_step("blocked")
    a["needs_human"][0]["what"] = "mutated"
    assert poller._default_next_step("blocked")["needs_human"][0]["what"] != "mutated"
    assert "since" not in poller.NEXT_STEP_DEFAULTS["blocked"]["needs_human"][0]


@pytest.mark.parametrize("state", ["plan_review", "blocked"])
def test_poller_rewrite_round_trips_and_validates(tmp_path, state):
    path = _write(tmp_path, _next_step(owner="runner", needs=""))
    step = poller._default_next_step(state)
    poller._rewrite_registry(path, state, step)

    errors, warnings = validate_frontmatter.check(path)
    assert errors == []
    assert warnings == []
    fm = validate_frontmatter.extract_frontmatter(path.read_text(), str(path))
    assert fm["next_step"] == step


def test_yaml_block_escapes_quotes_and_backslashes():
    step = {
        "summary": "s", "owner": "human", "updated": "2026-12-19",
        "needs_human": [{"what": 'say "hi" \\ bye', "level": "call",
                         "since": "2026-12-19T00:00:00Z"}],
    }
    parsed = yaml.safe_load(poller._yaml_dump_block(step))
    assert parsed["next_step"] == step


def test_feature_state_changed_snapshot_accepts_needs_human():
    validator = validate_event.load_per_type_validator("feature_state_changed")
    payload = {
        "from_state": "planning", "to_state": "plan_review", "trigger": "plan_ready",
        "next_step": poller._default_next_step("plan_review"),
    }
    assert list(validator.iter_errors(payload)) == []
