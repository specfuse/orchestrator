"""Default-branch evidence per implementation feature (#223).

A plan built from the handoff manifest alone can ask for behaviour the component's default
branch already ships. `task-decomposition` records, per implementation feature, what it found
on the assigned repo's default branch (`main_evidence` on the graph entry: paths and a commit,
or an explicit not-found with what was searched), and `specfuse pm evidence --check`, which
plan-review Phase A runs, refuses a plan with an implementation feature that has none.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from specfuse.orchestrator import cli, evidence, validate_frontmatter

INIT = "INIT-2026-0060"
SHA = "f35d0533f"


def _f(fid, repo="acme/api", deps=(), ftype="implementation", ev=None):
    entry = {"id": fid, "type": ftype, "depends_on": list(deps), "assigned_repo": repo}
    if ev is not None:
        entry["main_evidence"] = ev
    return entry


def _exists(**over):
    return {"status": "exists", "commit": SHA, "paths": ["src/Widgets/ExportHandler.cs"],
            "approach": "validate-and-pin", **over}


def _not_found(**over):
    return {"status": "not-found", "commit": SHA, "searched": "git grep -i 'WidgetExport'",
            "approach": "build", **over}


def _partial(**over):
    return {"status": "partial", "commit": SHA, "paths": ["src/Widgets/ExportHandler.cs"],
            "approach": "build", "note": "handler exists; the CSV quoting does not", **over}


def _fm(graph, state="planning", repos=("acme/api", "acme/web")):
    return {"correlation_id": INIT, "state": state, "involved_repos": list(repos),
            "autonomy_default": "review", "feature_graph": graph}


def _messages(report):
    return [f["message"] for f in report["findings"]]


# ---- the check -------------------------------------------------------------


def test_every_implementation_feature_with_evidence_passes():
    report = evidence.check(_fm([_f("F01", ev=_exists()), _f("F02", ev=_not_found()),
                                 _f("F03", ev=_partial())]))
    assert report["ok"] is True and report["findings"] == []
    assert [f["id"] for f in report["features"]] == ["F01", "F02", "F03"]


def test_an_implementation_feature_without_evidence_is_refused_and_named():
    report = evidence.check(_fm([_f("F01", ev=_exists()), _f("F02")]))
    assert report["ok"] is False
    (finding,) = report["findings"]
    assert finding["feature"] == "F02"
    assert "F02" in finding["message"] and "acme/api" in finding["message"]
    assert "default branch" in finding["message"]


def test_qa_features_need_no_evidence():
    # A qa_execution feature names its environment instead (#224, tests/test_environment.py).
    execution = _f("F03", ftype="qa_execution", deps=["F01", "F02"])
    execution["preflight"] = ["api-up"]
    execution["environment"] = {"host": {"needs": "the local API", "exists": True},
                                "auth": {"needs": "none"}, "data": {"needs": "none"}}
    execution["close_judge"] = {"mode": "default"}  # a live-host feature says so (#225)
    report = evidence.check(_fm([_f("F01", ev=_exists()), _f("F02", ftype="qa_authoring"),
                                 execution, _f("F04", ftype="qa_curation", deps=["F03"])]))
    assert report["ok"] is True
    assert [f["id"] for f in report["features"]] == ["F01"]


def test_legacy_task_graph_is_checked_too():
    fm = _fm([])
    del fm["feature_graph"]
    fm["task_graph"] = [_f("T01")]
    report = evidence.check(fm)
    assert report["ok"] is False and report["findings"][0]["feature"] == "T01"


@pytest.mark.parametrize("ev, phrase", [
    ({"status": "exists", "commit": SHA, "approach": "validate-and-pin"}, "paths"),
    ({"status": "exists", "commit": SHA, "paths": [], "approach": "validate-and-pin"}, "paths"),
    ({"status": "partial", "commit": SHA, "approach": "build", "note": "n"}, "paths"),
    ({"status": "partial", "commit": SHA, "paths": ["a"], "approach": "build"}, "note"),
    ({"status": "not-found", "commit": SHA, "approach": "build"}, "searched"),
    ({"status": "exists", "paths": ["a"], "approach": "validate-and-pin"}, "commit"),
    ({"status": "exists", "commit": "main", "paths": ["a"], "approach": "validate-and-pin"}, "commit"),
    ({"status": "maybe", "commit": SHA, "paths": ["a"], "approach": "build"}, "status"),
    ({"status": "exists", "commit": SHA, "paths": ["a"]}, "approach"),
    ("looked, it is fine", "mapping"),
])
def test_incomplete_evidence_is_refused(ev, phrase):
    report = evidence.check(_fm([_f("F01", ev=ev)]))
    assert report["ok"] is False
    assert any("F01" in m and phrase in m for m in _messages(report)), _messages(report)


def test_behaviour_that_exists_is_validate_and_pin_not_build():
    report = evidence.check(_fm([_f("F01", ev=_exists(approach="build"))]))
    assert report["ok"] is False
    assert "validate-and-pin" in _messages(report)[0] and "F01" in _messages(report)[0]


def test_nothing_found_cannot_be_validate_and_pin():
    report = evidence.check(_fm([_f("F01", ev=_not_found(approach="validate-and-pin"))]))
    assert report["ok"] is False and "build" in _messages(report)[0]


def test_two_validate_and_pin_features_on_one_repo_is_a_warning():
    report = evidence.check(_fm([_f("F01", ev=_exists()), _f("F02", ev=_exists()),
                                 _f("F03", repo="acme/web", ev=_exists())]))
    assert report["ok"] is True
    # The other warnings are the missing size estimates (#226, tests/test_feature_size.py).
    (warning,) = [w for w in report["warnings"] if "validate-and-pin" in w]
    assert "acme/api" in warning and "F01" in warning and "F02" in warning


# ---- only a plan not yet approved is refused -------------------------------


@pytest.mark.parametrize("state", ["planning", "plan_review"])
def test_enforced_until_the_plan_is_approved(state):
    report = evidence.check(_fm([_f("F01")], state=state))
    assert report["enforced"] is True and report["ok"] is False


@pytest.mark.parametrize("state", ["generating", "in_progress", "done", "abandoned", "blocked"])
def test_an_approved_plan_without_evidence_is_reported_not_refused(state):
    report = evidence.check(_fm([_f("F01")], state=state))
    assert report["enforced"] is False and report["ok"] is True
    assert report["findings"] and report["findings"][0]["feature"] == "F01"


def test_strict_enforces_whatever_the_state():
    report = evidence.check(_fm([_f("F01")], state="in_progress"), strict=True)
    assert report["enforced"] is True and report["ok"] is False


# ---- the plan's "How the graph was derived" --------------------------------


def test_render_section_lists_each_implementation_feature():
    text = evidence.render_section(_fm([_f("F01", ev=_exists()), _f("F02", ev=_not_found()),
                                        _f("F03", ftype="qa_curation"), _f("F04")]))
    assert text.startswith("## How the graph was derived\n")
    assert "**F01**" in text and "validate-and-pin" in text
    assert "`src/Widgets/ExportHandler.cs`" in text and f"`{SHA}`" in text
    assert "**F02**" in text and "not found on main" in text and "git grep -i 'WidgetExport'" in text
    assert "F03" not in text
    assert "**F04**" in text and "no evidence recorded" in text


def test_render_names_the_recorded_branch():
    text = evidence.render_section(_fm([_f("F01", ev=_not_found(branch="develop"))]))
    assert "not found on develop" in text


PLAN = """---
feature_correlation_id: {init}
plan_pass: 1
---

# Plan review — {init}

{derived}

## Feature graph

```yaml
involved_repos:
  - acme/api
autonomy_default: review
feature_graph:
{graph}
```

### Feature F01 — implementation, acme/api
"""

ENTRY_OK = f"""  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
    main_evidence:
      status: not-found
      commit: {SHA}
      searched: "git grep -i 'WidgetExport'"
      approach: build
"""
ENTRY_BARE = """  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
"""


def test_plan_graph_is_read_from_the_fenced_block():
    plan = PLAN.format(init=INIT, derived="", graph=ENTRY_OK)
    block = evidence.plan_graph(plan)
    assert block["feature_graph"][0]["main_evidence"]["commit"] == SHA


def test_from_plan_wants_the_derivation_section_to_name_each_feature():
    plan = PLAN.format(init=INIT, derived="", graph=ENTRY_OK)
    report = evidence.check(_fm([]), plan_text=plan)
    assert report["ok"] is False
    assert "How the graph was derived" in _messages(report)[0]

    plan = PLAN.format(init=INIT, derived="## How the graph was derived\n\nFrom the manifest.", graph=ENTRY_OK)
    report = evidence.check(_fm([]), plan_text=plan)
    assert report["ok"] is False and "F01" in _messages(report)[0]

    derived = evidence.render_section(evidence.plan_graph(plan))
    plan = PLAN.format(init=INIT, derived=derived, graph=ENTRY_OK)
    assert evidence.check(_fm([]), plan_text=plan)["ok"] is True


def test_from_plan_accepts_the_bold_paragraph_form():
    derived = "**How the graph was derived.**\n\n- **F01** nothing of the surface exists on main."
    plan = PLAN.format(init=INIT, derived=derived, graph=ENTRY_OK)
    assert evidence.check(_fm([]), plan_text=plan)["ok"] is True


def test_from_plan_refuses_a_feature_the_human_added_without_evidence():
    derived = "## How the graph was derived\n\n- **F01** added in review."
    plan = PLAN.format(init=INIT, derived=derived, graph=ENTRY_BARE)
    report = evidence.check(_fm([]), plan_text=plan)
    assert report["ok"] is False and "no evidence" in _messages(report)[0]


# ---- verifying against a clone ---------------------------------------------


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.com",
                           "-c", "commit.gpgsign=false", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def clone(tmp_path):
    repo = tmp_path / "api"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "src").mkdir()
    (repo / "src" / "handler.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "one")
    return repo, _git(repo, "rev-parse", "HEAD")


def test_clone_confirms_the_commit_and_paths(clone):
    repo, sha = clone
    fm = _fm([_f("F01", ev=_exists(commit=sha[:10], paths=["src/handler.py"]))])
    report = evidence.check(fm, clones={"acme/api": repo})
    assert report["ok"] is True and report["features"][0]["verified"] is True


def test_clone_refuses_a_path_that_is_not_at_the_commit(clone):
    repo, sha = clone
    fm = _fm([_f("F01", ev=_exists(commit=sha, paths=["src/handler.py", "src/missing.py"]))])
    report = evidence.check(fm, clones={"acme/api": repo})
    assert report["ok"] is False
    assert "src/missing.py" in _messages(report)[0] and "F01" in _messages(report)[0]


def test_clone_refuses_an_unknown_commit(clone):
    repo, _sha = clone
    fm = _fm([_f("F01", ev=_not_found(commit="0123456789abcdef"))])
    report = evidence.check(fm, clones={"acme/api": repo})
    assert report["ok"] is False and "0123456789abcdef" in _messages(report)[0]


def test_clone_refuses_a_commit_that_is_not_on_the_default_branch(clone):
    repo, _sha = clone
    _git(repo, "checkout", "-q", "-b", "side")
    (repo / "src" / "side.py").write_text("y = 2\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "side")
    side = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    fm = _fm([_f("F01", ev=_exists(commit=side, paths=["src/side.py"]))])
    report = evidence.check(fm, clones={"acme/api": repo})
    assert report["ok"] is False and "default branch" in _messages(report)[0]


def test_a_feature_without_a_clone_is_not_verified(clone):
    repo, _sha = clone
    fm = _fm([_f("F01", repo="acme/web", ev=_exists())])
    report = evidence.check(fm, clones={"acme/api": repo})
    assert report["ok"] is True and report["features"][0]["verified"] is False


# ---- the command -----------------------------------------------------------


def _registry(graph_yaml, state="planning"):
    return (f"---\ncorrelation_id: {INIT}\nstate: {state}\ninvolved_repos:\n  - acme/api\n"
            f"autonomy_default: review\nfeature_graph:\n{graph_yaml}---\n\n# Example\n")


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    return root


def _run(state, *args):
    return cli.main(["evidence", "--initiative", INIT, "--state-root", str(state), *args])


def test_cli_check_passes_with_evidence(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_OK))
    assert _run(state, "--check") == 0
    assert "F01" in capsys.readouterr().out


def test_cli_check_refuses_and_names_the_feature(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_BARE))
    assert _run(state, "--check") == 1
    err = capsys.readouterr().err
    assert "F01" in err and "acme/api" in err and "no evidence" in err


def test_cli_without_check_reports_and_exits_0(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_BARE))
    assert _run(state) == 0


def test_cli_check_does_not_refuse_an_approved_plan(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_BARE, state="in_progress"))
    assert _run(state, "--check") == 0
    assert "not enforced" in capsys.readouterr().out
    assert _run(state, "--check", "--strict") == 1


def test_cli_json(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_BARE))
    assert _run(state, "--check", "--json") == 1
    report = json.loads(capsys.readouterr().out)
    assert report["initiative"] == INIT and report["ok"] is False
    assert report["findings"][0]["feature"] == "F01"


def test_cli_markdown_prints_the_section(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_OK))
    assert _run(state, "--markdown") == 0
    assert capsys.readouterr().out.startswith("## How the graph was derived\n")


def test_cli_from_plan_reads_the_plan_file(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_OK, state="plan_review"))
    plan = PLAN.format(init=INIT, derived="## How the graph was derived\n\n- **F01** x", graph=ENTRY_BARE)
    (state / "features" / f"{INIT}-plan.md").write_text(plan)
    assert _run(state, "--check") == 0
    assert _run(state, "--check", "--from-plan") == 1
    assert "F01" in capsys.readouterr().err


def test_cli_from_plan_without_a_plan_file_exits_2(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_OK))
    assert _run(state, "--check", "--from-plan") == 2


def test_cli_clone_flag(state, clone, capsys):
    repo, sha = clone
    entry = ENTRY_OK.replace(SHA, sha)
    (state / "features" / f"{INIT}.md").write_text(_registry(entry))
    assert _run(state, "--check", "--clone", f"acme/api={repo}") == 0
    assert _run(state, "--check", "--clone", "acme/api") == 2


def test_cli_unknown_initiative_exits_2(state):
    assert cli.main(["evidence", "--initiative", "INIT-2026-0999", "--state-root", str(state)]) == 2


# ---- the schema ------------------------------------------------------------


def _errors(fm):
    # `drafting` needs no next_step, so only the graph entry is under test.
    fm = {**fm, "state": "drafting"}
    return validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "doc")


@pytest.mark.parametrize("ev", [_exists(), _not_found(), _partial(), _exists(branch="develop", note="n")])
def test_schema_accepts_main_evidence(ev):
    assert _errors(_fm([_f("F01", ev=ev)])) == []


@pytest.mark.parametrize("ev", [
    {"status": "maybe", "commit": SHA},
    {"status": "exists"},
    {"status": "exists", "commit": "main"},
    {"status": "exists", "commit": SHA, "files": ["a"]},
    "looked",
])
def test_schema_rejects_bad_main_evidence(ev):
    assert _errors(_fm([_f("F01", ev=ev)]))


def test_a_graph_entry_without_main_evidence_still_validates():
    assert _errors(_fm([_f("F01")])) == []


# ---- the skills say it -----------------------------------------------------


def test_skills_carry_the_rule():
    from pathlib import Path

    skills = Path(__file__).resolve().parents[1] / "agents" / "pm" / "skills"
    decomposition = (skills / "task-decomposition" / "SKILL.md").read_text(encoding="utf-8")
    review = (skills / "plan-review" / "SKILL.md").read_text(encoding="utf-8")
    for phrase in ("main_evidence", "validate-and-pin", "How the graph was derived", "#223",
                   "specfuse pm evidence"):
        assert phrase in decomposition, phrase
        assert phrase in review, phrase
    assert "specfuse pm evidence --initiative <correlation_id> --check" in review
