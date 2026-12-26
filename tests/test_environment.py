"""The environment a QA-execution or live-host feature needs, named at decomposition (#224).

A `qa_execution` feature blocked after every implementation feature had merged, because the
host, the tokens and the seeded data it needed had never been asked about. `task-decomposition`
records them on the graph entry (`environment`: host, auth, data; per piece whether it exists
today and, when it does not, how the plan resolves it), the plan shows them in "Environment",
and `specfuse pm evidence --check`, which plan-review runs, refuses a plan whose `qa_execution`
feature has none, or has a missing piece with no resolution.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from specfuse.orchestrator import cli, environment, evidence, validate_frontmatter

INIT = "INIT-2026-0070"
SHA = "f35d0533f"
EVIDENCE = {"status": "not-found", "commit": SHA, "searched": "git grep -i 'Orders'", "approach": "build"}


def _piece(needs="the API on the local HTTPS host", exists=True, **over):
    return {"needs": needs, "exists": exists, **over}


def _env(**over):
    env = {
        "host": _piece(),
        "auth": _piece("tokens for the two standing users", identity_provider="password grant is enough"),
        "data": {"needs": "none"},
    }
    env.update(over)
    return {k: v for k, v in env.items() if v is not None}


def _f(fid, ftype="qa_execution", deps=(), env=None, preflight=None, repo="acme/api"):
    entry = {"id": fid, "type": ftype, "depends_on": list(deps), "assigned_repo": repo}
    if ftype == "implementation":
        entry["main_evidence"] = dict(EVIDENCE)
    if env is not None:
        entry["environment"] = env
        # A live-host feature also says how its close is judged (#225, tests/test_close_judge.py).
        entry["close_judge"] = {"mode": "default"}
    if preflight is not None:
        entry["preflight"] = preflight
    return entry


def _fm(graph, state="planning"):
    return {"correlation_id": INIT, "state": state, "involved_repos": ["acme/api"],
            "autonomy_default": "review", "feature_graph": graph}


def _messages(report):
    return [f["message"] for f in report["findings"]]


# ---- the check -------------------------------------------------------------


def test_a_qa_execution_feature_with_a_named_environment_passes():
    report = evidence.check(_fm([_f("F01", env=_env(), preflight=["dev-cert"])]))
    assert report["ok"] is True and report["findings"] == []
    (row,) = report["environment"]
    assert row["id"] == "F01" and row["preflight"] == ["dev-cert"]
    assert row["pieces"]["host"]["exists"] is True
    assert row["pieces"]["data"]["needed"] is False


def test_a_qa_execution_feature_without_an_environment_is_refused_and_named():
    report = evidence.check(_fm([_f("F01", ftype="implementation"), _f("F02", deps=["F01"])]))
    assert report["ok"] is False
    (finding,) = report["findings"]
    assert finding["feature"] == "F02"
    assert "F02" in finding["message"] and "acme/api" in finding["message"]
    assert "environment" in finding["message"]


@pytest.mark.parametrize("ftype", ["implementation", "qa_authoring", "qa_curation", "qa_regression"])
def test_other_types_need_no_environment(ftype):
    report = evidence.check(_fm([_f("F01", ftype=ftype)]))
    assert report["ok"] is True and report["environment"] == []


def test_a_live_host_feature_of_another_type_is_checked_when_it_names_one():
    env = _env(host=_piece(exists=False))
    report = evidence.check(_fm([_f("F01", ftype="implementation", env=env)]))
    assert report["ok"] is False
    assert any("F01" in m and "host" in m and "resolution" in m for m in _messages(report))


def test_a_feature_that_declares_preflight_checks_needs_an_environment():
    report = evidence.check(_fm([_f("F01", ftype="implementation", preflight=["dev-cert"])]))
    assert report["ok"] is False
    assert "F01" in _messages(report)[0] and "preflight" in _messages(report)[0]


@pytest.mark.parametrize("env, phrase", [
    ("a staging host", "mapping"),
    (_env(host=None), "host"),
    (_env(auth=None), "auth"),
    (_env(data=None), "data"),
    (_env(host={"exists": True}), "needs"),
    (_env(host={"needs": "the API"}), "exists"),
    (_env(host=_piece(exists="yes")), "exists"),
    (_env(auth=_piece("tokens for two users")), "identity_provider"),
])
def test_an_incomplete_environment_is_refused(env, phrase):
    report = evidence.check(_fm([_f("F01", env=env)]))
    assert report["ok"] is False
    assert any("F01" in m and phrase in m for m in _messages(report)), _messages(report)


def test_a_missing_piece_without_a_resolution_is_refused():
    env = _env(auth=_piece("consent-granted tokens", exists=False, identity_provider="authorization-code with consent"))
    report = evidence.check(_fm([_f("F01", env=env)]))
    assert report["ok"] is False
    (message,) = _messages(report)
    assert "F01" in message and "auth" in message and "resolution" in message


def _missing_auth(resolution):
    return _env(auth=_piece("consent-granted tokens", exists=False,
                            identity_provider="authorization-code with consent", resolution=resolution))


def test_a_missing_piece_built_by_a_feature_of_this_graph_passes():
    graph = [_f("F01", ftype="implementation"),
             _f("F02", deps=["F01"], env=_missing_auth({"kind": "feature", "feature": "F01"}))]
    report = evidence.check(_fm(graph))
    assert report["ok"] is True, _messages(report)
    assert report["environment"][0]["pieces"]["auth"]["resolution"] == {"kind": "feature", "feature": "F01"}


def test_the_builder_may_be_a_transitive_dependency():
    graph = [_f("F01", ftype="implementation"), _f("F02", ftype="implementation", deps=["F01"]),
             _f("F03", deps=["F02"], env=_missing_auth({"kind": "feature", "feature": "F01"}))]
    assert evidence.check(_fm(graph))["ok"] is True


@pytest.mark.parametrize("resolution, phrase", [
    ({"kind": "feature", "feature": "F09"}, "not in this graph"),
    ({"kind": "feature"}, "feature"),
    ({"kind": "feature", "feature": "F02"}, "itself"),
    ({"kind": "scoped"}, "note"),
    ({"kind": "moved"}, "note"),
    ({"kind": "later"}, "kind"),
    ("F01 builds it", "mapping"),
])
def test_a_resolution_that_resolves_nothing_is_refused(resolution, phrase):
    graph = [_f("F01", ftype="implementation"), _f("F02", deps=["F01"], env=_missing_auth(resolution))]
    report = evidence.check(_fm(graph))
    assert report["ok"] is False
    assert any("F02" in m and phrase in m for m in _messages(report)), _messages(report)


def test_the_feature_must_depend_on_the_feature_that_builds_its_environment():
    graph = [_f("F01", ftype="implementation"),
             _f("F02", env=_missing_auth({"kind": "feature", "feature": "F01"}))]
    report = evidence.check(_fm(graph))
    assert report["ok"] is False
    assert "depends_on" in _messages(report)[0] and "F01" in _messages(report)[0]


@pytest.mark.parametrize("kind", ["scoped", "moved"])
def test_a_scoped_or_moved_resolution_with_a_note_passes(kind):
    graph = [_f("F01", env=_missing_auth({"kind": kind, "note": "the consent assertion is out of this plan"}))]
    assert evidence.check(_fm(graph))["ok"] is True


def test_an_existing_host_without_a_preflight_check_is_a_warning():
    report = evidence.check(_fm([_f("F01", env=_env())]))
    assert report["ok"] is True
    assert any("F01" in w and "preflight" in w for w in report["warnings"])


def test_preflight_names_are_checked_against_the_project_file_when_given():
    graph = [_f("F01", env=_env(), preflight=["dev-cert", "test-users"])]
    assert evidence.check(_fm(graph), preflight_checks={"dev-cert", "test-users"})["ok"] is True
    report = evidence.check(_fm(graph), preflight_checks={"dev-cert"})
    assert report["ok"] is False
    assert "test-users" in _messages(report)[0] and "project/preflight.yml" in _messages(report)[0]


def test_preflight_must_be_a_list_of_names():
    report = evidence.check(_fm([_f("F01", env=_env(), preflight="dev-cert")]))
    assert report["ok"] is False and "preflight" in _messages(report)[0]


def test_an_approved_plan_is_reported_not_refused():
    report = evidence.check(_fm([_f("F01")], state="in_progress"))
    assert report["enforced"] is False and report["ok"] is True and report["findings"]
    assert evidence.check(_fm([_f("F01")], state="in_progress"), strict=True)["ok"] is False


# ---- the plan's "Environment" section --------------------------------------


def test_render_section_shows_each_piece_and_its_resolution():
    graph = [_f("F01", ftype="implementation"),
             _f("F02", deps=["F01"], preflight=["dev-cert"],
                env=_missing_auth({"kind": "feature", "feature": "F01"})),
             _f("F03")]
    text = environment.render_section(_fm(graph))
    assert text.startswith("## Environment\n")
    assert "**F02**" in text and "`acme/api`" in text and "dev-cert" in text
    assert "host: the API on the local HTTPS host" in text and "exists today" in text
    assert "authorization-code with consent" in text
    assert "does not exist today" in text and "built by F01" in text
    assert "data: not needed" in text
    assert "**F03**" in text and "no environment recorded" in text
    assert "**F01**" not in text


def test_render_section_says_so_when_nothing_needs_a_host():
    text = environment.render_section(_fm([_f("F01", ftype="implementation")]))
    assert "No feature in the graph needs a running host" in text


PLAN = """---
feature_correlation_id: {init}
plan_pass: 1
---

# Plan review — {init}

{sections}

## Feature graph

```yaml
involved_repos:
  - acme/api
autonomy_default: review
feature_graph:
{graph}
```

### Feature F01 — qa_execution, acme/api
"""

ENTRY_OK = """  - id: F01
    type: qa_execution
    depends_on: []
    assigned_repo: acme/api
    preflight: [dev-cert]
    environment:
      host: {needs: "the API on the local HTTPS host", exists: true}
      auth:
        needs: "tokens for the two standing users"
        identity_provider: "password grant is enough"
        exists: true
      data: {needs: none}
    close_judge: {mode: default}
"""
ENTRY_BARE = """  - id: F01
    type: qa_execution
    depends_on: []
    assigned_repo: acme/api
"""
DERIVED = ("## How the graph was derived\n\nNo implementation feature in the graph.\n"
           "\n## Close judge\n\n- **F01** x\n")


def test_from_plan_wants_the_environment_section_to_name_each_feature():
    plan = PLAN.format(init=INIT, sections=DERIVED, graph=ENTRY_OK)
    report = evidence.check(_fm([]), plan_text=plan)
    assert report["ok"] is False and '"Environment"' in _messages(report)[0]
    plan = PLAN.format(init=INIT, sections=DERIVED + "\n## Environment\n\nnothing here\n", graph=ENTRY_OK)
    report = evidence.check(_fm([]), plan_text=plan)
    assert report["ok"] is False and "does not name F01" in _messages(report)[0]
    plan = PLAN.format(init=INIT, sections=DERIVED + "\n## Environment\n\n- **F01** x\n", graph=ENTRY_OK)
    assert evidence.check(_fm([]), plan_text=plan)["ok"] is True


def test_from_plan_refuses_a_qa_execution_feature_the_human_added_without_one():
    plan = PLAN.format(init=INIT, sections=DERIVED + "\n## Environment\n\n- **F01** x\n", graph=ENTRY_BARE)
    report = evidence.check(_fm([]), plan_text=plan)
    assert report["ok"] is False and report["findings"][0]["feature"] == "F01"


def test_a_plan_without_such_a_feature_needs_no_environment_section():
    entry = ("  - id: F01\n    type: implementation\n    depends_on: []\n    assigned_repo: acme/api\n"
             f"    main_evidence: {{status: not-found, commit: {SHA}, searched: grep, approach: build}}\n")
    plan = PLAN.format(init=INIT, sections="## How the graph was derived\n\n- **F01** x\n", graph=entry)
    assert evidence.check(_fm([]), plan_text=plan)["ok"] is True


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
    (root / "project" / "preflight.yml").write_text(
        "checks:\n  dev-cert:\n    description: the dev certificate is valid\n    command: 'true'\n")
    return root


def _run(state, *args):
    return cli.main(["evidence", "--initiative", INIT, "--state-root", str(state), *args])


def test_cli_check_passes_with_an_environment(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_OK))
    assert _run(state, "--check") == 0
    assert "F01" in capsys.readouterr().out


def test_cli_check_refuses_and_names_the_feature(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_BARE))
    assert _run(state, "--check") == 1
    err = capsys.readouterr().err
    assert "F01" in err and "acme/api" in err and "environment" in err


def test_cli_check_refuses_a_preflight_name_the_project_does_not_declare(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_OK.replace("dev-cert", "test-users")))
    assert _run(state, "--check") == 1
    assert "test-users" in capsys.readouterr().err


def test_cli_json_carries_the_environment_rows(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_OK))
    assert _run(state, "--check", "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert report["environment"][0]["id"] == "F01"


def test_cli_markdown_prints_both_sections(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ENTRY_OK))
    assert _run(state, "--markdown") == 0
    out = capsys.readouterr().out
    assert out.startswith("## How the graph was derived\n")
    assert "\n## Environment\n" in out and "**F01**" in out


# ---- the schema ------------------------------------------------------------


def _errors(fm):
    fm = {**fm, "state": "drafting"}
    return validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "doc")


@pytest.mark.parametrize("env", [
    _env(),
    _missing_auth({"kind": "feature", "feature": "F01"}),
    _missing_auth({"kind": "scoped", "note": "n"}),
    _env(host=_piece(note="checked by hand on 2026-12-20")),
])
def test_schema_accepts_an_environment_and_preflight_names(env):
    assert _errors(_fm([_f("F01", env=env, preflight=["dev-cert"])])) == []


@pytest.mark.parametrize("extra", [
    {"environment": "a host"},
    {"environment": {"host": {"exists": True}}},
    {"environment": {"host": {"needs": "x", "exists": "yes"}}},
    {"environment": {"network": {"needs": "x"}}},
    {"environment": {"host": {"needs": "x", "exists": False, "resolution": {"kind": "later"}}}},
    {"preflight": "dev-cert"},
    {"preflight": ["Dev Cert"]},
])
def test_schema_rejects_a_malformed_environment_or_preflight(extra):
    assert _errors(_fm([{**_f("F01"), **extra}]))


def test_a_graph_entry_without_either_field_still_validates():
    assert _errors(_fm([_f("F01")])) == []


# ---- the skills say it -----------------------------------------------------


def test_skills_carry_the_rule():
    skills = Path(__file__).resolve().parents[1] / "agents" / "pm" / "skills"
    decomposition = (skills / "task-decomposition" / "SKILL.md").read_text(encoding="utf-8")
    review = (skills / "plan-review" / "SKILL.md").read_text(encoding="utf-8")
    for phrase in ("environment", "identity_provider", "preflight", "#224", "## Environment"):
        assert phrase in decomposition, phrase
        assert phrase in review, phrase
    assert "Step 4a" in decomposition
    # Features that share standing users get the same `resources` entry (#209).
    assert "standing" in decomposition and "same `resources` entry" in decomposition
