"""`specfuse pm triage` (#252 option B, #256 option A).

A unit its agent reported blocked is classified by the PM's skill (stubbed here). A plan
contradiction becomes an amendment the human approves; a spec or generator gap becomes a spec
issue, then a re-arm the human approves once it is closed; anything else stays the human's.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from specfuse.orchestrator import answer, cli, paths, triage

A = "INIT-2026-0151"
WU_REL = f".specfuse/features/{A}-F01-x/WU-21-levels.md"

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

WU = f"""---
id: {A}/F01/T21
type: implementation
status: blocked_human
attempts: 1
---

# T21

**Acceptance criteria.**

1. The shipped level for Microsoft.AspNetCore is Warning.
"""


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def setup(tmp_path, monkeypatch):
    state = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (state / d).mkdir(parents=True)
    (state / "features" / f"{A}.md").write_text(REGISTRY)
    (state / "project" / "specs-handoff-contract.md").write_text("| Specs repo | `acme/specs` |\n")
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(state))
    checkout = tmp_path / "api"          # the feature's folder, read from the main checkout
    fdir = checkout / ".specfuse" / "features" / f"{A}-F01-x"
    fdir.mkdir(parents=True)
    (fdir / "WU-21-levels.md").write_text(WU)
    (fdir / "events.jsonl").write_text(json.dumps({
        "timestamp": "2026-12-20T10:00:00+00:00", "correlation_id": f"{A}/F01/T21",
        "event_type": "human_escalation", "payload": {
            "reason": "agent_reported_blocked",
            "message": "The unit says Warning; values.yaml:55 deploys Debug."}}) + "\n")
    _git(checkout, "init", "-q")
    for k, v in (("user.email", "t@example.invalid"), ("user.name", "t"), ("commit.gpgsign", "false")):
        _git(checkout, "config", k, v)
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "seed")
    return state, tmp_path, checkout, fdir


PATCH = f"""--- a/{WU_REL}
+++ b/{WU_REL}
@@ -9,4 +9,4 @@

 **Acceptance criteria.**

-1. The shipped level for Microsoft.AspNetCore is Warning.
+1. The shipped level for Microsoft.AspNetCore is Debug, as deployed (values.yaml:55).
"""


def _plan(patch=PATCH):
    return lambda unit: {"class": "plan", "why": "The unit names a level the deployed config does not use.",
                         "evidence": ["values.yaml:55"],
                         "amendment": {"summary": "Name the deployed level, Debug.", "patch": patch}}


def _owed(state):
    fm = yaml.safe_load((state / "features" / f"{A}.md").read_text().split("---")[1])
    return fm["next_step"].get("needs_human") or []


def _answer(state, item, text):
    assert cli.main(["answer", "--initiative", A, "--id", item, "--via", "chat", "--text", text,
                     "--no-commit"]) == 0


def test_finds_the_unit_its_agent_reported_blocked(setup):
    state, root, _checkout, _fdir = setup
    (unit,) = triage.blocked_units(state, root, A)
    assert unit["wu_id"] == f"{A}/F01/T21"
    assert "values.yaml:55" in unit["escalation"]["payload"]["message"]


def test_a_plan_contradiction_becomes_an_amendment_to_approve(setup, capsys):
    state, root, checkout, fdir = setup
    (record,) = triage.run_initiative(state, root, A, classify_fn=_plan())
    assert record["status"] == "proposed" and record["route"] == "amendment"
    (item,) = _owed(state)
    assert item["id"] == "amend-f01-t21" and "Approve it?" in item["what"]
    assert "specfuse pm answer" in item["do"]
    assert (state / record["patch"]).read_text() == PATCH
    # Triaged once per escalation.
    assert triage.run_initiative(state, root, A, classify_fn=_plan()) == []
    # Nothing is applied before the answer.
    assert "Warning" in (fdir / "WU-21-levels.md").read_text()

    _answer(state, item["id"], "Yes, Debug is the deployed level.")
    triage.run_initiative(state, root, A, classify_fn=_plan())
    text = (fdir / "WU-21-levels.md").read_text()
    fm = yaml.safe_load(text.split("---")[1])
    assert "Debug, as deployed" in text and fm["status"] == "pending" and fm["attempts"] == 0
    (entry,) = fm["re_arm_history"]
    assert entry["reason"] == "Yes, Debug is the deployed level."   # the answer, byte for byte
    assert entry["answer_ref"] == answer.reference(A, "amend-f01-t21")
    assert _git(checkout, "status", "--porcelain") == ""
    assert "amend and re-arm" in _git(checkout, "log", "-1", "--format=%s")
    assert triage.read_record(state, f"{A}/F01/T21")["status"] == "applied"


def test_a_no_declines_and_leaves_the_unit_blocked(setup):
    state, root, _checkout, fdir = setup
    triage.run_initiative(state, root, A, classify_fn=_plan())
    _answer(state, "amend-f01-t21", "No: the criterion is right, fix the values file.")
    triage.run_initiative(state, root, A, classify_fn=_plan())
    assert "status: blocked_human" in (fdir / "WU-21-levels.md").read_text()
    assert triage.read_record(state, f"{A}/F01/T21")["status"] == "declined"


@pytest.mark.parametrize("patch, needle", [
    (PATCH.replace(WU_REL, "src/Program.cs"), "must change only"),
    (PATCH.replace("Warning", "Information"), "does not apply"),
])
def test_an_amendment_outside_the_unit_or_that_does_not_apply_is_set_aside(setup, capsys, patch, needle):
    state, root, _checkout, _fdir = setup
    (record,) = triage.run_initiative(state, root, A, classify_fn=_plan(patch))
    assert record["status"] == "left" and needle in record["set_aside"]
    assert _owed(state) == []


def test_a_spec_gap_is_filed_then_rearmed_once_closed(setup, monkeypatch):
    state, root, checkout, fdir = setup
    calls = []
    real = subprocess.run

    def fake(cmd, *a, **k):
        if "specfuse.orchestrator.raise_spec_issue" in cmd:
            calls.append(Path(cmd[cmd.index("--file") + 1]).read_text())
            assert cmd[cmd.index("--specs-repo") + 1] == "acme/specs"
            return subprocess.CompletedProcess(cmd, 0, "filed spec-issue: https://github.com/acme/specs/issues/7\n", "")
        if cmd[:3] == ["gh", "issue", "view"]:
            return subprocess.CompletedProcess(cmd, 0, "CLOSED\n", "")
        return real(cmd, *a, **k)

    monkeypatch.setattr(triage.subprocess, "run", fake)
    def spec(unit):
        return {"class": "spec", "why": "The spec says four digits; the API masks three.",
                "evidence": [], "spec_issue": {"observation": "Masked to 3 digits.",
                                               "locations": ["api/x.yaml:12"],
                                               "suggested_resolution": "Say last four."}}
    (record,) = triage.run_initiative(state, root, A, classify_fn=spec)
    assert record["status"] == "filed" and record["spec_issue"].endswith("/issues/7")
    assert f"Correlation ID: {A}/F01/T21" in calls[0] and "api/x.yaml:12" in calls[0]
    triage.run_initiative(state, root, A, classify_fn=spec)        # the issue is now closed
    (item,) = _owed(state)
    assert item["id"] == "rearm-f01-t21" and "regeneration" in item["what"]
    _answer(state, item["id"], "yes")
    triage.run_initiative(state, root, A, classify_fn=spec)
    fm = yaml.safe_load((fdir / "WU-21-levels.md").read_text().split("---")[1])
    assert fm["status"] == "pending" and fm["re_arm_history"][0]["reason"] == "yes"


def test_other_classes_stay_with_the_person(setup, capsys):
    state, root, _checkout, _fdir = setup
    (record,) = triage.run_initiative(state, root, A, classify_fn=lambda u: {
        "class": "code", "why": "A 500 in a path the unit does not own.", "evidence": []})
    assert record["status"] == "left" and _owed(state) == []
    assert "[yours]" in capsys.readouterr().out


def test_classify_reads_the_skill_result_or_falls_back_to_other(setup, tmp_path):
    state, root, _checkout, _fdir = setup
    (unit,) = triage.blocked_units(state, root, A)

    def session(result):
        def run(cmd, cwd=None, timeout=None):
            assert cmd[0] == "claude" and str(paths.substrate(*triage.SKILL)) in cmd[2]
            out = cmd[2].rsplit("Write the result JSON to ", 1)[1].split(" and nothing else")[0]
            if result is not None:
                Path(out).write_text(json.dumps(result))
        return run

    good = {"class": "spec", "why": "w", "evidence": ["e"],
            "spec_issue": {"observation": "o", "locations": [], "suggested_resolution": "r"},
            "amendment": {"patch": "x"}}
    got = triage.classify(unit, run=session(good))
    assert got["class"] == "spec" and "amendment" not in got    # a patch only counts for plan
    assert triage.classify(unit, run=session({"class": "nonsense"}))["class"] == "other"
    assert triage.classify(unit, run=session(None))["class"] == "other"


def test_the_skill_is_a_pm_skill_the_build_mirrors():
    """The build mirrors agents/<role>/skills/* into the package; triage points at the copy."""
    source = Path(__file__).resolve().parent.parent / "agents" / "pm" / "skills" / "blocked-unit-triage" / "SKILL.md"
    text = source.read_text()
    assert triage.SKILL == ("skills", "pm", "blocked-unit-triage", "SKILL.md")
    for cls in triage.CLASSES:
        assert f"`{cls}`" in text
    assert "weaken" in text and "Definition of done" in text
