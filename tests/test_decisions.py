# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""Initiative decision log: schema, `specfuse pm decisions check | next-id` (#164)."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from specfuse.orchestrator import cli, decisions

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = json.loads((REPO / "shared" / "schemas" / "examples" / "decision.json").read_text())
INIT = "INIT-2026-0040"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "project").mkdir()
    (tmp_path / "features").mkdir()
    (tmp_path / "features" / f"{INIT}.md").write_text("---\ncorrelation_id: INIT-2026-0040\n---\n# Pilot\n")
    (tmp_path / "features" / f"{INIT}-decisions").mkdir()
    return tmp_path


def _decision(did: str = "D-001", **changes) -> dict:
    d = copy.deepcopy(EXAMPLE)
    d["id"] = did
    for k, v in changes.items():
        if v is None:
            d.pop(k, None)
        else:
            d[k] = v
    return d


def _write(root: Path, d: dict, name: str | None = None) -> Path:
    path = root / "features" / f"{INIT}-decisions" / (name or f"{d['id']}.json")
    path.write_text(json.dumps(d, indent=2))
    return path


def _messages(root: Path) -> list[str]:
    _, findings = decisions.check(root)
    return [f"{f['file']}: {f['message']}" for f in findings]


# --- the example and the doc ----------------------------------------------------------------

def test_doc_example_is_the_schema_example():
    doc = (REPO / "docs" / "decision-log.md").read_text()
    block = re.search(r"## Example\n\n```json\n(.*?)```", doc, re.S).group(1)
    assert json.loads(block) == EXAMPLE


def test_every_schema_field_is_in_the_doc_table():
    schema = json.loads((REPO / "shared" / "schemas" / "decision.schema.json").read_text())
    doc = (REPO / "docs" / "decision-log.md").read_text()
    table = doc.split("## Fields", 1)[1].split("\n## ", 1)[0]
    for field in schema["properties"]:
        assert f"`{field}" in table, field


def test_a_valid_log_checks_clean(root):
    _write(root, _decision("D-001"))
    _write(root, _decision("D-002", basis="human-answer", decided_by="human",
                           confidence=None, confidence_why=None))
    assert decisions.check(root) == (2, [])


# --- schema rules ---------------------------------------------------------------------------

def test_confidence_is_required_when_no_human_saw_it(root):
    _write(root, _decision(confidence=None))
    assert any("'confidence' is a required property" in m for m in _messages(root))


def test_confidence_is_optional_for_a_human_answer(root):
    _write(root, _decision(basis="human-answer", decided_by="human", confidence=None, confidence_why=None))
    assert _messages(root) == []


def test_coordinator_is_not_a_decider(root):
    _write(root, _decision(decided_by="coordinator"))
    assert any("decided_by" in m for m in _messages(root))


@pytest.mark.parametrize("field", ["recommended", "reversible", "rationale"])
def test_required_fields(root, field):
    _write(root, _decision(**{field: None}))
    assert any(f"'{field}' is a required property" in m for m in _messages(root))


def test_one_option_is_not_a_decision(root):
    d = _decision()
    d["options"] = d["options"][:1]
    _write(root, d)
    assert any("options" in m for m in _messages(root))


def test_superseded_needs_superseded_by_and_active_must_not_have_it(root):
    _write(root, _decision("D-001", status="superseded"))
    _write(root, _decision("D-002", superseded_by="D-001"))
    msgs = _messages(root)
    assert any("D-001.json" in m and "superseded_by" in m for m in msgs)
    assert any("D-002.json" in m for m in msgs)


def test_review_rules(root):
    issue_without_number = {"opened": "2026-12-20", "kind": "clarify", "channel": "issue",
                            "ask": "Why?", "outcome": "open"}
    closed_without_answer = {"opened": "2026-12-20", "kind": "clarify", "channel": "session",
                             "ask": "Why?", "outcome": "explained"}
    open_but_closed = {"opened": "2026-12-20", "kind": "change", "channel": "session",
                       "ask": "Drop it", "outcome": "open", "closed": "2026-12-21"}
    for i, review in enumerate((issue_without_number, closed_without_answer, open_but_closed), 1):
        _write(root, _decision(f"D-00{i}", status="under-review", reviews=[review]))
    files = {m.split(":")[0].rsplit("/", 1)[1] for m in _messages(root)}
    assert files == {"D-001.json", "D-002.json", "D-003.json"}


def test_a_session_review_with_its_answer_is_valid(root):
    review = {"opened": "2026-12-20", "kind": "change", "channel": "session",
              "ask": "What is the reason for holding it?", "answer": "Explained; dropped on request.",
              "outcome": "changed", "closed": "2026-12-20"}
    _write(root, _decision("D-001", status="superseded", superseded_by="D-002", reviews=[review]))
    _write(root, _decision("D-002", supersedes="D-001", basis="human-answer", decided_by="human",
                           chosen="self"))
    assert _messages(root) == []


# --- cross-file rules -----------------------------------------------------------------------

def test_id_must_match_the_file_name(root):
    _write(root, _decision("D-001"), name="D-002.json")
    assert any("does not match the file name" in m for m in _messages(root))


def test_stray_files_are_reported(root):
    _write(root, _decision("D-001"))
    (root / "features" / f"{INIT}-decisions" / "notes.md").write_text("x")
    (root / "features" / f"{INIT}-decisions" / "D-002.json").write_text("{not json")
    msgs = _messages(root)
    assert any("notes.md" in m and "not a decision file" in m for m in msgs)
    assert any("D-002.json" in m and "not valid JSON" in m for m in msgs)


@pytest.mark.parametrize("field", ["recommended", "chosen"])
def test_recommended_and_chosen_name_an_option(root, field):
    _write(root, _decision(**{field: "maybe"}))
    assert any(f"{field} 'maybe' is not an option key" in m for m in _messages(root))


def test_option_keys_are_unique(root):
    d = _decision()
    d["options"][1]["key"] = d["options"][0]["key"]
    _write(root, d)
    assert any("option keys repeat" in m for m in _messages(root))


def test_supersede_links_must_point_at_each_other(root):
    _write(root, _decision("D-001", status="superseded", superseded_by="D-002"))
    _write(root, _decision("D-002"))
    _write(root, _decision("D-003", supersedes="D-009"))
    msgs = _messages(root)
    assert any("D-001.json" in m and "D-002 does not supersede D-001" in m for m in msgs)
    assert any("D-003.json" in m and "D-009, which is not in this log" in m for m in msgs)


def test_a_link_to_an_invalid_file_is_not_reported_twice(root):
    _write(root, _decision("D-001", status="superseded", superseded_by="D-002"))
    _write(root, _decision("D-002", supersedes="D-001", recommended=None))
    msgs = _messages(root)
    assert len(msgs) == 1 and "D-002.json" in msgs[0] and "'recommended' is a required property" in msgs[0]


def test_review_status_agreement(root):
    open_review = {"opened": "2026-12-20", "kind": "clarify", "channel": "session",
                   "ask": "Why?", "outcome": "open"}
    _write(root, _decision("D-001", reviews=[open_review]))
    _write(root, _decision("D-002", status="under-review"))
    msgs = _messages(root)
    assert any("D-001.json" in m and "open review but status is 'active'" in m for m in msgs)
    assert any("D-002.json" in m and "no review is open" in m for m in msgs)


def test_a_log_without_its_registry_is_reported(root):
    (root / "features" / f"{INIT}.md").unlink()
    _write(root, _decision())
    assert any(f"no registry features/{INIT}.md" in m for m in _messages(root))


def test_paths_in_findings_are_relative_to_the_state_root(root):
    _write(root, _decision(chosen="maybe"))
    _, findings = decisions.check(root)
    assert findings[0]["file"] == f"features/{INIT}-decisions/D-001.json"


# --- next-id --------------------------------------------------------------------------------

def test_next_id(root):
    folder = root / "features" / f"{INIT}-decisions"
    assert decisions.next_id(folder) == "D-001"
    _write(root, _decision("D-001"))
    _write(root, _decision("D-007"))
    assert decisions.next_id(folder) == "D-008"
    assert decisions.next_id(root / "features" / "missing") == "D-001"


def test_ids_go_past_999(root):
    _write(root, _decision("D-999"))
    assert decisions.next_id(root / "features" / f"{INIT}-decisions") == "D-1000"
    _write(root, _decision("D-1000"))
    assert decisions.check(root) == (2, [])


# --- CLI ------------------------------------------------------------------------------------

def test_cli_check_clean(root, capsys):
    _write(root, _decision())
    assert cli.main(["decisions", "check", "--state-root", str(root)]) == 0
    assert "1 decision(s) checked: OK" in capsys.readouterr().out


def test_cli_check_findings_exit_1_and_json(root, capsys):
    _write(root, _decision(chosen="maybe"))
    assert cli.main(["decisions", "check", "--state-root", str(root), "--json",
                     "--initiative", INIT]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["decisions"] == 1 and len(out["findings"]) == 1


def test_cli_next_id(root, capsys):
    _write(root, _decision("D-004"))
    assert cli.main(["decisions", "next-id", "--initiative", INIT, "--state-root", str(root)]) == 0
    assert capsys.readouterr().out.strip() == "D-005"


@pytest.mark.parametrize("args", [["check", "--initiative", "INIT-2026-9999"],
                                  ["check", "--initiative", "nope"],
                                  ["next-id", "--initiative", "F01"]])
def test_cli_usage_errors_exit_2(root, args):
    assert decisions.main([*args, "--state-root", str(root)]) == 2


def test_check_writes_nothing(root):
    _write(root, _decision())
    _write(root, _decision("D-002", chosen="maybe"))
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    decisions.main(["check", "--state-root", str(root)])
    after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert before == after


def test_registries_ignore_the_decision_folders(root):
    from specfuse.orchestrator import status

    _write(root, _decision())
    assert [p.name for p in status.registries(root)] == [f"{INIT}.md"]
