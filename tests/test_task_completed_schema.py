"""Contract tests for shared/schemas/events/task_completed.schema.json (#150).

The schema pins the human's `in_review → done` closure of a task with no PR to
watch (shared/rules/state-vocabulary.md §"Closing a task with no PR to watch")
without invalidating any payload `task_completed` already carries: it is open
and types only the fields it names.

Loads the schema directly from shared/schemas/, not paths.substrate(...), which
can be a stale build artifact in a source checkout.
"""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = REPO_ROOT / "shared" / "schemas" / "events" / "task_completed.schema.json"
SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture(scope="module")
def validator():
    return jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


# Every shape task_completed is emitted with today, by emitter.
EXISTING_SHAPES = {
    "qa-empty": {},
    "qa-issue": {"issue": "acme/api-sample#21"},
    "qa-empty-curation": {"issue": "acme/api-sample#16", "empty_curation": True},
    "merge-watcher": {"pr_url": "https://github.com/acme/api-sample/pull/28", "merge_commit_sha": SHA},
    "merge-watcher-with-issue": {"pr_url": "https://github.com/acme/api-sample/pull/28",
                                 "merge_commit_sha": SHA, "issue": "acme/api-sample#24"},
    "component-verification": {"pr_url": "https://github.com/acme/api-sample/pull/22",
                               "branch": "feat/FEAT-2026-0007-T01-widgets",
                               "verification": {"overall_status": "pass", "gates": []}},
    "driver": {"attempts": 1, "attempts_usage": []},
}

HUMAN_CLOSURES = {
    "no-pr": {"to_state": "done", "issue": "acme/api-sample#211"},
    "no-pr-with-note": {"to_state": "done", "issue": "acme/api-sample#211", "note": "accepted"},
    "pr-on-unwatched-repo": {"to_state": "done", "issue": "acme/api-sample#58",
                             "pr_url": "https://github.com/acme/specs-sample/pull/12",
                             "merge_commit_sha": SHA, "note": "specs repo runs no merge watcher"},
}

REJECTED = {
    "closure-without-issue": {"to_state": "done"},
    "closure-to-other-state": {"to_state": "in_review", "issue": "acme/api-sample#211"},
    "issue-not-owner-repo-number": {"to_state": "done", "issue": "211"},
    "empty-note": {"to_state": "done", "issue": "acme/api-sample#211", "note": ""},
    "sha-without-pr": {"to_state": "done", "issue": "acme/api-sample#211", "merge_commit_sha": SHA},
    "short-sha": {"pr_url": "https://github.com/acme/api-sample/pull/28", "merge_commit_sha": "c8bf623"},
    "pr-url-not-a-pull": {"pr_url": "https://github.com/acme/api-sample/issues/28"},
}


# --- #229: the loop's close verdict ----------------------------------------------------------

MERGED = {"pr_url": "https://github.com/acme/api-sample/pull/28", "merge_commit_sha": SHA}
CLOSURE = {"to_state": "done", "issue": "acme/api-sample#211"}

WITH_CLOSE = {
    "watcher-met-judged": {**MERGED, "close": {"verdict": "met", "judged": True,
                                               "judge_disabled": False, "source": "loop"}},
    "watcher-not-met": {**MERGED, "close": {"verdict": "not_met", "judged": True,
                                            "judge_disabled": False, "source": "loop"}},
    "watcher-judge-disabled": {**MERGED, "close": {"verdict": "met", "judged": False,
                                                   "judge_disabled": True, "source": "loop"}},
    "watcher-legacy-hedged-verdict": {**MERGED, "close": {"verdict": "met_locally", "judged": False,
                                                          "judge_disabled": False, "source": "loop"}},
    "human-override-no-verdict": {**CLOSURE, "note": "accepted with F03's two gaps open",
                                  "close": {"source": "human"}},
    "pm-override-with-verdict": {**CLOSURE, "note": "the human said: close it, the gaps are tracked",
                                 "close": {"verdict": "not_met", "judged": True, "source": "pm"}},
}

BAD_CLOSE = {
    "close-not-an-object": {**MERGED, "close": "not_met"},
    "close-without-source": {**MERGED, "close": {"verdict": "met", "judged": True, "judge_disabled": False}},
    "close-unknown-source": {**MERGED, "close": {"verdict": "met", "judged": True,
                                                 "judge_disabled": False, "source": "merge-watcher"}},
    "loop-close-without-verdict": {**MERGED, "close": {"judged": False, "judge_disabled": False,
                                                       "source": "loop"}},
    "loop-close-without-judged": {**MERGED, "close": {"verdict": "met", "judge_disabled": False,
                                                      "source": "loop"}},
    "loop-close-without-judge-disabled": {**MERGED, "close": {"verdict": "met", "judged": True,
                                                              "source": "loop"}},
    "verdict-not-a-token": {**MERGED, "close": {"verdict": "Mostly met", "judged": True,
                                                "judge_disabled": False, "source": "loop"}},
    "judged-not-a-boolean": {**MERGED, "close": {"verdict": "met", "judged": "yes",
                                                 "judge_disabled": False, "source": "loop"}},
    "close-unknown-field": {**MERGED, "close": {"verdict": "met", "judged": True, "judge_disabled": False,
                                                "source": "loop", "gaps": 2}},
}


@pytest.mark.parametrize("payload", WITH_CLOSE.values(), ids=WITH_CLOSE.keys())
def test_close_verdict_validates(validator, payload):
    validator.validate(payload)


@pytest.mark.parametrize("payload", BAD_CLOSE.values(), ids=BAD_CLOSE.keys())
def test_malformed_close_rejected(validator, payload):
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(payload)


def test_examples_show_a_close(validator):
    example = json.loads((REPO_ROOT / "shared" / "schemas" / "examples"
                          / "task_completed.json").read_text(encoding="utf-8"))
    assert example["payload"]["close"]["source"] in ("human", "pm")
    assert any("close" in e for e in validator.schema["examples"])
    for e in validator.schema["examples"]:
        validator.validate(e)


@pytest.mark.parametrize("payload", EXISTING_SHAPES.values(), ids=EXISTING_SHAPES.keys())
def test_existing_shapes_still_validate(validator, payload):
    validator.validate(payload)


@pytest.mark.parametrize("payload", HUMAN_CLOSURES.values(), ids=HUMAN_CLOSURES.keys())
def test_human_closure_validates(validator, payload):
    validator.validate(payload)


@pytest.mark.parametrize("payload", REJECTED.values(), ids=REJECTED.keys())
def test_malformed_closure_rejected(validator, payload):
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(payload)


def test_every_logged_task_completed_validates(validator):
    """Every task_completed this repo's event logs hold still validates (additive contract)."""
    checked = 0
    for log in sorted((REPO_ROOT / "events").glob("*.jsonl")):
        for line in log.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("event_type") == "task_completed":
                validator.validate(event["payload"])
                checked += 1
    assert checked > 0
