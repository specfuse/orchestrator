"""What an initiative owes before done (#274)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from specfuse.orchestrator import assurance, cli, evidence, poller, transition
from specfuse.orchestrator.validate_frontmatter import errors_for, load_validator

INIT = "INIT-2026-0040"
POLICY = assurance.Policy()


def _fm(**block) -> dict:
    fm = {
        "correlation_id": INIT,
        "state": "plan_review",
        "involved_repos": ["acme/api"],
        "autonomy_default": "review",
        "feature_graph": [
            {"id": "F01", "type": "implementation", "depends_on": [], "assigned_repo": "acme/api"},
            {"id": "F02", "type": "qa_authoring", "depends_on": [], "assigned_repo": "acme/api",
             "delivers": ["test_plan"]},
            {"id": "F03", "type": "qa_execution", "depends_on": ["F01", "F02"],
             "assigned_repo": "acme/api", "delivers": ["test_execution"]},
        ],
    }
    if block:
        fm["assurance"] = block
    return fm


def _status(report: dict) -> dict[str, str]:
    return {r["item"]: r["status"] for r in report["owed"]}


# --------------------------------------------------------------------------- evaluate


def test_no_block_owes_nothing():
    report = assurance.evaluate(_fm(), POLICY)
    assert report["owed"] == [] and report["findings"] == []


def test_no_block_with_a_required_tier_is_a_finding():
    report = assurance.evaluate(_fm(), assurance.Policy(required=True))
    assert report["findings"] and "no assurance tier" in report["findings"][0]


def test_light_tier_planned_missing_met_waived():
    fm = _fm(tier="light",
             delivered=[{"item": "scenarios", "ref": "acme/specs#88"}],
             waivers=[{"item": "explainer", "by": "Dana", "at": "2026-12-10",
                       "reason": "no audience outside the team yet"}])
    report = assurance.evaluate(fm, POLICY)
    assert _status(report) == {"scenarios": "met", "product_doc": "missing",
                               "test_plan": "planned", "explainer": "waived"}
    assert report["findings"] == []


def test_a_done_entry_meets_its_item():
    report = assurance.evaluate(_fm(tier="light"), POLICY, done={"F02"})
    assert _status(report)["test_plan"] == "met"


def test_unknown_tier():
    report = assurance.evaluate(_fm(tier="gold"), POLICY)
    assert "not one of" in report["findings"][0]


def test_dropping_a_tier_item_needs_a_waiver():
    report = assurance.evaluate(_fm(tier="light", owed=["test_plan"]), POLICY)
    assert any("`scenarios` is owed by tier `light`" in f for f in report["findings"])
    assert "scenarios" in _status(report), "the dropped item is still owed"


def test_owed_can_add_items():
    report = assurance.evaluate(_fm(tier="minimal", owed=["test_plan"]), POLICY)
    assert _status(report) == {"test_plan": "planned"}


def test_a_malformed_waiver_is_a_finding_and_does_not_waive():
    fm = _fm(tier="light", waivers=[{"item": "explainer", "by": "", "at": "2026-12-10", "reason": "x"}])
    report = assurance.evaluate(fm, POLICY)
    assert any("has no by" in f for f in report["findings"])
    assert _status(report)["explainer"] == "missing"


def test_delivering_an_item_not_owed_is_a_warning():
    report = assurance.evaluate(_fm(tier="minimal"), POLICY)
    assert any("does not owe" in w for w in report["warnings"])


def test_project_tiers(tmp_path):
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "planning.yml").write_text(
        "assurance:\n  required: true\n  tiers:\n    strict: [test_plan, runbook]\n    none: []\n")
    policy, problems = assurance.load_policy(tmp_path)
    assert problems == [] and policy.required
    assert policy.tiers == {"strict": ("test_plan", "runbook"), "none": ()}
    assert _status(assurance.evaluate(_fm(tier="strict"), policy)) == {"test_plan": "planned",
                                                                        "runbook": "missing"}


def test_bad_policy_keeps_defaults(tmp_path):
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "planning.yml").write_text("assurance:\n  tiers: [full]\n")
    policy, problems = assurance.load_policy(tmp_path)
    assert problems and policy.tiers == assurance.DEFAULT_TIERS


def test_the_seeded_planning_file_keeps_the_defaults(tmp_path):
    (tmp_path / "project").mkdir()
    seed = Path(__file__).resolve().parent.parent / "shared" / "templates" / "planning.yml"
    (tmp_path / "project" / "planning.yml").write_text(seed.read_text())
    policy, problems = assurance.load_policy(tmp_path)
    assert problems == [] and policy.tiers == assurance.DEFAULT_TIERS and not policy.required


# --------------------------------------------------------------------------- schema


def test_schema_accepts_the_block_and_delivers():
    fm = _fm(tier="light", delivered=[{"item": "scenarios", "ref": "acme/specs#88"}],
             waivers=[{"item": "explainer", "by": "Dana", "at": "2026-12-10", "reason": "later"}])
    fm["next_step"] = {"summary": "Review", "owner": "human", "updated": "2026-12-20"}
    assert errors_for(load_validator(), fm, "features/x.md") == []


def test_schema_refuses_a_waiver_without_reason():
    fm = _fm(tier="light", waivers=[{"item": "explainer", "by": "Dana", "at": "2026-12-10"}])
    fm["next_step"] = {"summary": "Review", "owner": "human", "updated": "2026-12-20"}
    assert errors_for(load_validator(), fm, "features/x.md")


# --------------------------------------------------------------------------- plan review


def test_evidence_warns_before_approval_and_refuses_at_it():
    fm = _fm(tier="light", delivered=[{"item": "scenarios", "ref": "acme/specs#88"}],
             waivers=[{"item": "explainer", "by": "Dana", "at": "2026-12-10", "reason": "later"}])
    before = evidence.check(fm)
    assert not any("product_doc" in f["message"] for f in before["findings"])
    assert any("`product_doc` is owed" in w for w in before["warnings"])
    at = evidence.check(fm, approval=True)
    assert any("`product_doc` is owed" in f["message"] for f in at["findings"])
    assert at["assurance"]["tier"] == "light"


def test_evidence_without_a_tier_is_unchanged():
    report = evidence.check(_fm(), approval=True)
    assert report["assurance"]["owed"] == []
    assert not any("assurance" in f["message"] for f in report["findings"])


def test_render_section():
    text = assurance.render_section(assurance.evaluate(_fm(tier="light"), POLICY))
    assert text.startswith("## Assurance") and "| `test_plan` | planned | F02 |" in text


# --------------------------------------------------------------------------- done gate


REGISTRY = """---
correlation_id: INIT-2026-0040
state: in_progress
next_step:
  summary: "Run F03"
  owner: runner
  updated: "2026-12-20"
involved_repos:
  - acme/api
autonomy_default: review
assurance:
  tier: light
  delivered:
    - item: scenarios
      ref: acme/specs#88
    - item: product_doc
      ref: acme/specs#89
  waivers:
    - item: explainer
      by: Dana
      at: "2026-12-10"
      reason: "no audience outside the team yet"
feature_graph:
- id: F01
  type: implementation
  depends_on: []
  assigned_repo: acme/api
- id: F02
  type: qa_authoring
  depends_on: []
  assigned_repo: acme/api
  delivers: [test_plan]
---

# Banking
"""


@pytest.fixture
def repo(tmp_path):
    for d in ("features", "events", "project"):
        (tmp_path / d).mkdir()
    (tmp_path / "features" / f"{INIT}.md").write_text(REGISTRY)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def _done(root: Path, fid: str) -> None:
    ev = poller.event_skeleton(f"{INIT}/{fid}", "task_completed", "merge-watcher", "1.0.0",
                               {"pr_url": "https://github.com/acme/api/pull/1",
                                "merge_commit_sha": "a" * 40})
    with (root / "events" / f"{INIT}.jsonl").open("a") as fh:
        fh.write(json.dumps(ev) + "\n")


def test_transition_to_done_is_refused_while_an_item_is_owed(repo):
    _done(repo, "F01")
    with pytest.raises(transition.TransitionError) as exc:
        transition.run(repo, INIT, to="done", trigger="all_features_done", commit=False)
    assert "`test_plan` (planned)" in exc.value.args[0]


def test_transition_to_done_once_everything_is_met(repo):
    _done(repo, "F01")
    _done(repo, "F02")
    assert transition.run(repo, INIT, to="done", trigger="all_features_done", commit=False) == 0
    assert yaml.safe_load((repo / "features" / f"{INIT}.md").read_text().split("---\n")[1])["state"] == "done"


def test_poller_holds_done_while_owed(repo, monkeypatch, capsys):
    monkeypatch.setattr(poller.paths, "state_root", lambda *a: repo)
    init = poller.Initiative(INIT, ["acme/api"], "review", state="in_progress",
                             registry_path=repo / "features" / f"{INIT}.md")
    for fid, label in (("F01", "state:done"), ("F02", "state:in-review")):
        init.features[fid] = poller.Feature(fid, "implementation", [], "acme/api", issue_number=1,
                                            issue_repo="acme/api", gh_state="OPEN", state_label=label)
    monkeypatch.setattr(poller, "is_done", lambda f: True)  # every feature done by GitHub's view
    called = []
    monkeypatch.setattr(poller, "transition_initiative", lambda *a, **k: called.append(a))
    monkeypatch.setattr(poller, "decisions_under_review", lambda i: 0)
    assert poller.assurance_owed(init) == []  # every feature done: F02 meets test_plan
    poller.progress_initiative(init, dry_run=True, version="1.0.0")
    assert len(called) == 1, "nothing owed: the initiative closes"
    called.clear()
    capsys.readouterr()
    # A deliverable made outside the graph that was never recorded: done is held.
    path = repo / "features" / f"{INIT}.md"
    path.write_text(path.read_text().replace("    - item: product_doc\n      ref: acme/specs#89\n", ""))
    poller.progress_initiative(init, dry_run=True, version="1.0.0")
    assert called == []
    assert "still owes product_doc (missing)" in capsys.readouterr().out


def test_cli(repo, capsys):
    assert cli.main(["assurance", "--initiative", INIT, "--state-root", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "tier light" in out and "test_plan" in out and "planned" in out
    assert cli.main(["assurance", "--json", "--state-root", str(repo)]) == 0
    [view] = json.loads(capsys.readouterr().out)
    assert view["initiative"] == INIT and {r["status"] for r in view["owed"]} == {"met", "planned", "waived"}


def test_cli_exit_1_on_missing(repo, capsys):
    text = (repo / "features" / f"{INIT}.md").read_text().replace("      ref: acme/specs#89\n", "      ref: acme/specs#89\n", 1)
    text = text.replace("    - item: product_doc\n      ref: acme/specs#89\n", "")
    (repo / "features" / f"{INIT}.md").write_text(text)
    assert cli.main(["assurance", "--state-root", str(repo)]) == 1
