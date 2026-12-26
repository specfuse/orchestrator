"""The size of an implementation feature, bounded at decomposition (#226).

`task-decomposition` had no rule about how large one feature may be, and the first Backend
feature of an initiative tended to take the whole API surface: 21 and 33 work units over 3 to
4 gates, most of the loop escalations, and every dependent waiting for the whole feature.
The PM now records an estimate on each implementation entry (`size`: work units, gates,
operations, hand-written surfaces), the project sets a bound in `project/planning.yml`
(default 12 work units, 2 gates), and a feature above it is split along the dependency seam
or accepted by the human with a reason. `specfuse pm evidence --check` warns about a feature
above the bound, and with `--approval` refuses it unless it is accepted. It is a warning with
an explicit acceptance, never a refusal of a plan that is merely missing estimates.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from specfuse.orchestrator import cli, evidence, feature_size, validate_frontmatter

INIT = "INIT-2026-0081"
REF = f"{INIT}#needs_human/feature-size-f01"
ANSWERED = {"id": "feature-size-f01", "what": "Accept F01 at 21 work units over 3 gates",
            "level": "stops", "since": "2026-12-20T10:00:00Z",
            "answer": {"text": "Yes, keep F01 whole: the surface cannot be cut.",
                       "at": "2026-12-21T09:00:00Z", "via": "chat"}}
OWED = {"id": "feature-size-f01", "what": "Accept F01 at 21 work units over 3 gates",
        "level": "stops", "since": "2026-12-20T10:00:00Z"}
STANDING = {"id": "sa-1", "text": "Accept your recommendations.", "at": "2026-12-01T09:00:00Z",
            "via": "chat", "scope": ["re-arm-non-code-failure"]}
EVIDENCE = {"status": "not-found", "commit": "f35d0533f", "searched": "git grep -i 'Orders'",
            "approach": "build"}
SMALL = {"work_units": 7, "gates": 1}
BIG = {"work_units": 21, "gates": 3, "operations": 14, "surfaces": 6,
       "basis": "14 operations of the orders API, 6 hand-written handlers"}


def _accepted(reason="the surface is one state machine and cannot be cut", ref=None):
    out = {"reason": reason}
    if ref is not None:
        out["answer_ref"] = ref
    return {**BIG, "accepted": out}


def _f(fid="F01", size=None, ftype="implementation", deps=(), repo="acme/api"):
    entry = {"id": fid, "type": ftype, "depends_on": list(deps), "assigned_repo": repo}
    if ftype == "implementation":
        entry["main_evidence"] = dict(EVIDENCE)
    if size is not None:
        entry["size"] = size
    return entry


def _fm(graph, state="plan_review", answered=(), standing=(), owed=()):
    fm = {"correlation_id": INIT, "state": state, "involved_repos": ["acme/api"],
          "autonomy_default": "review", "feature_graph": graph}
    history = {}
    if answered:
        history["needs_human_answered"] = list(answered)
    if standing:
        history["standing_authorizations"] = list(standing)
    if history:
        fm["history"] = history
    if owed:
        fm["next_step"] = {"summary": "Accept the size", "owner": "human",
                           "needs_human": list(owed), "updated": "2026-12-20"}
    return fm


def _messages(report):
    return [f["message"] for f in report["findings"]]


# ---- the estimate ----------------------------------------------------------


def test_a_feature_within_the_bound_passes_with_no_warning():
    report = evidence.check(_fm([_f(size=SMALL)]), approval=True)
    assert report["ok"] is True, _messages(report)
    assert report["warnings"] == []
    assert report["size_bound"] == {"work_units": 12, "gates": 2, "source": "default"}
    (row,) = report["size"]
    assert row == {"id": "F01", "type": "implementation", "assigned_repo": "acme/api",
                   "recorded": True, "work_units": 7, "gates": 1, "operations": None,
                   "surfaces": None, "basis": None, "over": [], "dependents": [],
                   "accepted": False, "reason": None, "answer_ref": None, "confirmed": False}


def test_the_bound_itself_is_within_the_bound():
    report = evidence.check(_fm([_f(size={"work_units": 12, "gates": 2})]), approval=True)
    assert report["ok"] is True and report["size"][0]["over"] == []
    assert report["warnings"] == []


@pytest.mark.parametrize("approval", [False, True])
def test_a_missing_estimate_is_a_warning_never_a_refusal(approval):
    report = evidence.check(_fm([_f()]), approval=approval)
    assert report["ok"] is True, _messages(report)
    (warning,) = report["warnings"]
    assert "F01" in warning and "acme/api" in warning and "`size`" in warning
    assert report["size"][0]["recorded"] is False


def test_only_implementation_features_owe_an_estimate():
    report = evidence.check(_fm([_f(size=SMALL), _f("F02", ftype="qa_authoring", deps=["F01"])]))
    assert report["warnings"] == []
    assert [r["id"] for r in report["size"]] == ["F01"]


def test_an_approved_plan_is_not_warned_about_missing_estimates():
    report = evidence.check(_fm([_f()], state="in_progress"))
    assert report["ok"] is True and report["warnings"] == []


@pytest.mark.parametrize("size, phrase", [
    ("large", "mapping"),
    ({"gates": 2}, "work_units"),
    ({"work_units": 0, "gates": 1}, "work_units"),
    ({"work_units": "many", "gates": 1}, "work_units"),
    ({"work_units": True, "gates": 1}, "work_units"),
    ({"work_units": 5}, "gates"),
    ({"work_units": 5, "gates": 0}, "gates"),
    ({"work_units": 5, "gates": 1, "operations": -1}, "operations"),
    ({"work_units": 5, "gates": 1, "surfaces": "six"}, "surfaces"),
    ({**BIG, "accepted": "yes"}, "accepted"),
    ({**BIG, "accepted": {"reason": "  "}}, "reason"),
])
def test_a_malformed_estimate_is_refused(size, phrase):
    report = evidence.check(_fm([_f(size=size)]))
    assert report["ok"] is False
    assert any("F01" in m and phrase in m for m in _messages(report)), _messages(report)


# ---- above the bound: a warning, a refusal at approval, unless accepted -----


@pytest.mark.parametrize("size, over", [
    ({"work_units": 13, "gates": 2}, ["work_units"]),
    ({"work_units": 9, "gates": 3}, ["gates"]),
    (BIG, ["work_units", "gates"]),
])
def test_a_feature_above_the_bound_is_a_warning_before_approval(size, over):
    report = evidence.check(_fm([_f(size=size)]))
    assert report["ok"] is True, _messages(report)
    (warning,) = report["warnings"]
    assert "F01" in warning and "acme/api" in warning and "bound" in warning
    assert "dependency seam" in warning and "--approval" in warning
    assert report["size"][0]["over"] == over


def test_at_approval_a_feature_above_the_bound_and_not_accepted_is_refused():
    report = evidence.check(_fm([_f(size=BIG)]), approval=True)
    assert report["ok"] is False
    (message,) = _messages(report)
    assert "F01" in message and "21 work units" in message and "3 gates" in message
    assert "12" in message and "dependency seam" in message and "accepted" in message


def test_at_approval_an_accepted_feature_with_the_recorded_answer_passes():
    report = evidence.check(_fm([_f(size=_accepted(ref=REF))], answered=[ANSWERED]), approval=True)
    assert report["ok"] is True, _messages(report)
    assert report["warnings"] == []
    (row,) = report["size"]
    assert row["accepted"] is True and row["confirmed"] is True and row["answer_ref"] == REF
    assert row["over"] == ["work_units", "gates"]


def test_an_accepted_feature_without_an_answer_ref_is_a_warning_also_at_approval():
    report = evidence.check(_fm([_f(size=_accepted())], owed=[OWED]), approval=True)
    assert report["ok"] is True, _messages(report)
    (warning,) = report["warnings"]
    assert "F01" in warning and "answer_ref" in warning and "specfuse pm answer" in warning
    assert report["size"][0]["accepted"] is True and report["size"][0]["confirmed"] is False


def test_an_answer_ref_to_an_item_not_answered_yet_is_refused():
    report = evidence.check(_fm([_f(size=_accepted(ref=REF))], owed=[OWED]))
    assert report["ok"] is False
    assert "does not resolve" in _messages(report)[0] and REF in _messages(report)[0]


def test_a_standing_authorization_does_not_accept_a_larger_feature():
    ref = f"{INIT}#standing/sa-1"
    report = evidence.check(_fm([_f(size=_accepted(ref=ref))], standing=[STANDING]))
    assert report["ok"] is False
    (message,) = _messages(report)
    assert "F01" in message and ref in message and "standing authorization" in message


def test_an_answer_of_another_initiative_is_refused():
    ref = "INIT-2026-0001#needs_human/feature-size-f01"
    report = evidence.check(_fm([_f(size=_accepted(ref=ref))], answered=[ANSWERED]))
    assert report["ok"] is False and "another initiative" in _messages(report)[0]


@pytest.mark.parametrize("ref", ["nh-1", "the human said yes", 7])
def test_an_answer_ref_that_is_not_a_reference_is_refused(ref):
    report = evidence.check(_fm([_f(size=_accepted(ref=ref))], answered=[ANSWERED]))
    assert report["ok"] is False and "answer_ref" in _messages(report)[0]


def test_an_approved_plan_above_the_bound_is_reported_not_refused():
    fm = _fm([_f(size=BIG)], state="in_progress")
    report = evidence.check(fm, approval=True)
    assert report["enforced"] is False and report["ok"] is True and report["findings"]
    assert evidence.check(fm, strict=True, approval=True)["ok"] is False


# ---- the case the issue describes: dependents wait for the whole feature ---


def test_a_feature_above_the_bound_that_others_depend_on_is_flagged():
    graph = [_f("F01", size=BIG), _f("F02", size=SMALL, deps=["F01"]),
             _f("F03", ftype="qa_authoring", deps=["F01"]), _f("F04", size=SMALL)]
    report = evidence.check(_fm(graph))
    assert report["ok"] is True
    assert report["size"][0]["dependents"] == ["F02", "F03"]
    waiting = [w for w in report["warnings"] if "wait" in w]
    assert len(waiting) == 1 and len(report["warnings"]) == 2
    assert "F01" in waiting[0] and "F02" in waiting[0] and "F03" in waiting[0]
    assert "F04" not in waiting[0] and "slice" in waiting[0]


def test_dependents_of_a_feature_within_the_bound_are_not_flagged():
    report = evidence.check(_fm([_f("F01", size=SMALL), _f("F02", size=SMALL, deps=["F01"])]))
    assert report["warnings"] == [] and report["size"][0]["dependents"] == ["F02"]


def test_an_accepted_feature_is_not_flagged_again_for_its_dependents():
    graph = [_f("F01", size=_accepted(ref=REF)), _f("F02", size=SMALL, deps=["F01"])]
    report = evidence.check(_fm(graph, answered=[ANSWERED]), approval=True)
    assert report["ok"] is True and report["warnings"] == []


# ---- the project's bound ---------------------------------------------------


def test_the_project_sets_the_bound():
    bound = feature_size.Bound(work_units=25, gates=4, source="project/planning.yml")
    report = evidence.check(_fm([_f(size=BIG)]), approval=True, size_bound=bound)
    assert report["ok"] is True and report["warnings"] == []
    assert report["size_bound"] == {"work_units": 25, "gates": 4, "source": "project/planning.yml"}
    tight = feature_size.Bound(work_units=5, gates=1)
    assert evidence.check(_fm([_f(size=SMALL)]), approval=True, size_bound=tight)["ok"] is False


def test_load_bound_defaults_when_the_file_or_the_key_is_missing(tmp_path):
    assert feature_size.load_bound(tmp_path) == (feature_size.Bound(12, 2, "default"), [])
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "planning.yml").write_text("# nothing set\n")
    assert feature_size.load_bound(tmp_path) == (feature_size.Bound(12, 2, "default"), [])


def test_load_bound_reads_the_project_file_and_defaults_each_value(tmp_path):
    (tmp_path / "project").mkdir()
    path = tmp_path / "project" / "planning.yml"
    path.write_text("feature_size:\n  max_work_units: 16\n  max_gates: 3\n")
    assert feature_size.load_bound(tmp_path) == (
        feature_size.Bound(16, 3, "project/planning.yml"), [])
    path.write_text("feature_size:\n  max_work_units: 8\n")
    assert feature_size.load_bound(tmp_path) == (
        feature_size.Bound(8, 2, "project/planning.yml"), [])


@pytest.mark.parametrize("text, phrase", [
    ("feature_size: [12, 2]\n", "feature_size"),
    ("feature_size:\n  max_work_units: twelve\n", "max_work_units"),
    ("feature_size:\n  max_gates: 0\n", "max_gates"),
    ("feature_size:\n  max_gates: true\n", "max_gates"),
    ("- a list\n", "mapping"),
    ("feature_size: {max_gates: [\n", "YAML"),
])
def test_load_bound_reports_a_malformed_file_and_keeps_the_default(tmp_path, text, phrase):
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "planning.yml").write_text(text)
    bound, problems = feature_size.load_bound(tmp_path)
    assert (bound.work_units, bound.gates) == (12, 2)
    assert len(problems) == 1 and phrase in problems[0] and "project/planning.yml" in problems[0]


def test_the_packaged_seed_states_the_defaults():
    seed = Path(__file__).resolve().parents[1] / "shared" / "templates" / "planning.yml"
    text = seed.read_text(encoding="utf-8")
    assert "max_work_units: 12" in text and "max_gates: 2" in text
    bound, problems = feature_size.load_bound_file(seed)
    assert (bound.work_units, bound.gates, problems) == (12, 2, [])


# ---- the plan's "Feature size" section -------------------------------------


def test_render_section_shows_the_estimate_per_feature_and_what_is_above_the_bound():
    graph = [_f("F01", size=BIG), _f("F02", size=SMALL, deps=["F01"]),
             _f("F03", size=_accepted(ref=REF)), _f("F04"), _f("F05", size=_accepted()),
             _f("F06", ftype="qa_authoring", deps=["F02"])]
    text = feature_size.render_section(_fm(graph))
    assert text.startswith("## Feature size\n")
    assert "12 work units" in text and "2 gates" in text and "#226" in text
    lines = {line.split("**")[1]: line for line in text.splitlines() if line.startswith("- **")}
    assert set(lines) == {"F01", "F02", "F03", "F04", "F05"}
    assert "`acme/api`" in lines["F01"] and "21 work units" in lines["F01"]
    assert "3 gates" in lines["F01"] and "14 operations" in lines["F01"]
    assert "6 hand-written surfaces" in lines["F01"] and "orders API" in lines["F01"]
    assert "Above the bound" in lines["F01"] and "F02" in lines["F01"] and "wait" in lines["F01"]
    assert "Not accepted" in lines["F01"]
    assert "7 work units" in lines["F02"] and "1 gate" in lines["F02"] and "1 gates" not in lines["F02"]
    assert "bound" not in lines["F02"]
    assert "Accepted" in lines["F03"] and "cannot be cut" in lines["F03"] and f"`{REF}`" in lines["F03"]
    assert "no estimate" in lines["F04"]
    assert "Accepted" in lines["F05"] and "owed" in lines["F05"]


def test_render_section_names_the_projects_bound_and_an_empty_graph():
    bound = feature_size.Bound(20, 3, "project/planning.yml")
    text = feature_size.render_section(_fm([_f(ftype="qa_authoring")]), bound)
    assert "20 work units" in text and "3 gates" in text and "project/planning.yml" in text
    assert "No implementation feature in the graph" in text


PLAN = """---
feature_correlation_id: {init}
plan_pass: 1
---

# Plan review — {init}

## How the graph was derived

- **F01** x

{section}
## Feature graph

```yaml
involved_repos:
  - acme/api
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
    main_evidence:
      status: not-found
      commit: f35d0533f
      searched: "git grep -i 'Orders'"
      approach: build
{size}```

### Feature F01 — implementation, acme/api
"""
SIZE = "    size: {work_units: 7, gates: 1}\n"


def test_from_plan_wants_the_feature_size_section_to_name_each_feature_at_approval():
    fm = _fm([])
    plan = PLAN.format(init=INIT, section="", size=SIZE)
    report = evidence.check(fm, plan_text=plan)
    assert report["ok"] is True and any('"Feature size"' in w for w in report["warnings"])
    report = evidence.check(fm, plan_text=plan, approval=True)
    assert report["ok"] is False and '"Feature size"' in _messages(report)[0]
    plan = PLAN.format(init=INIT, section="## Feature size\n\nnothing here\n\n", size=SIZE)
    report = evidence.check(fm, plan_text=plan)
    assert report["ok"] is True and any("does not name F01" in w for w in report["warnings"])
    report = evidence.check(fm, plan_text=plan, approval=True)
    assert report["ok"] is False and "does not name F01" in _messages(report)[0]
    plan = PLAN.format(init=INIT, section="## Feature size\n\n- **F01** x\n\n", size=SIZE)
    report = evidence.check(fm, plan_text=plan, approval=True)
    assert report["ok"] is True and report["warnings"] == []


def test_from_plan_reads_the_estimate_the_human_edited():
    section = "## Feature size\n\n- **F01** x\n\n"
    plan = PLAN.format(init=INIT, section=section, size="    size: {work_units: 30, gates: 4}\n")
    report = evidence.check(_fm([_f(size=SMALL)]), plan_text=plan, approval=True)
    assert report["ok"] is False and "30 work units" in _messages(report)[0]


# ---- the command -----------------------------------------------------------


def _registry(size_yaml="", state="plan_review", history=""):
    return (f"---\ncorrelation_id: {INIT}\nstate: {state}\ninvolved_repos:\n  - acme/api\n"
            "autonomy_default: review\n"
            "next_step:\n  summary: review the plan\n  owner: human\n  updated: '2026-12-20'\n"
            f"{history}"
            "feature_graph:\n  - id: F01\n    type: implementation\n    depends_on: []\n"
            "    assigned_repo: acme/api\n    main_evidence:\n      status: not-found\n"
            "      commit: f35d0533f\n      searched: git grep -i Orders\n      approach: build\n"
            f"{size_yaml}"
            "  - id: F02\n    type: qa_authoring\n    depends_on: [F01]\n"
            "    assigned_repo: acme/api\n---\n\n# Example\n")


HISTORY = ("history:\n  needs_human_answered:\n    - id: feature-size-f01\n"
           "      what: Accept F01 at 21 work units over 3 gates\n      level: stops\n"
           "      since: '2026-12-20T10:00:00Z'\n      answer:\n"
           "        text: Yes, keep F01 whole.\n        at: '2026-12-21T09:00:00Z'\n"
           "        via: chat\n")
BIG_YAML = "    size:\n      work_units: 21\n      gates: 3\n"
ACCEPTED_YAML = (BIG_YAML + "      accepted:\n        reason: one state machine\n"
                 f"        answer_ref: '{REF}'\n")


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    return root


def _run(state, *args):
    return cli.main(["evidence", "--initiative", INIT, "--state-root", str(state), *args])


def test_cli_a_feature_above_the_bound_warns_and_is_refused_at_approval(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(BIG_YAML))
    assert _run(state, "--check") == 0
    out = capsys.readouterr().out
    assert "size: 21 work units, 3 gates" in out and "above the bound" in out
    assert "warning:" in out and "F02" in out
    assert _run(state, "--check", "--approval") == 1
    err = capsys.readouterr().err
    assert "error:" in err and "F01" in err and "acme/api" in err and "dependency seam" in err


def test_cli_an_accepted_feature_passes_at_approval(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(ACCEPTED_YAML, history=HISTORY))
    assert _run(state, "--check", "--approval", "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert report["size"][0]["accepted"] is True and report["size"][0]["confirmed"] is True
    assert report["size_bound"] == {"work_units": 12, "gates": 2, "source": "default"}


def test_cli_reads_the_bound_from_the_project_file(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(BIG_YAML))
    (state / "project" / "planning.yml").write_text(
        "feature_size:\n  max_work_units: 24\n  max_gates: 3\n")
    assert _run(state, "--check", "--approval", "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert report["size_bound"] == {"work_units": 24, "gates": 3, "source": "project/planning.yml"}
    assert report["size"][0]["over"] == []
    assert _run(state, "--markdown") == 0
    assert "24 work units" in capsys.readouterr().out


def test_cli_a_malformed_project_file_is_a_warning_and_the_default_applies(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry("    size: {work_units: 7, gates: 1}\n"))
    (state / "project" / "planning.yml").write_text("feature_size:\n  max_gates: none\n")
    assert _run(state, "--check", "--approval") == 0
    out = capsys.readouterr().out
    assert "warning: project/planning.yml" in out and "max_gates" in out


def test_cli_markdown_prints_the_feature_size_section_last(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(BIG_YAML))
    assert _run(state, "--markdown") == 0
    out = capsys.readouterr().out
    assert out.index("\n## Close judge\n") < out.index("\n## Feature size\n")
    section = out.split("\n## Feature size\n")[1]
    assert "**F01**" in section and "Above the bound" in section and "**F02**" not in section


# ---- the schema ------------------------------------------------------------


def _errors(fm):
    fm = {**fm, "state": "drafting"}
    return validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "doc")


@pytest.mark.parametrize("size", [
    SMALL,
    BIG,
    _accepted(),
    _accepted(ref=REF),
    _accepted(ref=f"{INIT}#standing/sa-1"),  # the check refuses it, with the reason
])
def test_schema_accepts_a_size(size):
    assert _errors(_fm([_f(size=size)])) == []


@pytest.mark.parametrize("size", [
    "large",
    {"work_units": 7},
    {"gates": 1},
    {"work_units": 0, "gates": 1},
    {"work_units": 7.5, "gates": 1},
    {"work_units": 7, "gates": 1, "operations": -1},
    {"work_units": 7, "gates": 1, "basis": ""},
    {"work_units": 7, "gates": 1, "accepted": True},
    {"work_units": 7, "gates": 1, "accepted": {}},
    {"work_units": 7, "gates": 1, "accepted": {"reason": ""}},
    {"work_units": 7, "gates": 1, "accepted": {"reason": "x", "answer_ref": "nh-1"}},
    {"work_units": 7, "gates": 1, "units": 3},
])
def test_schema_rejects_a_malformed_size(size):
    assert _errors(_fm([_f(size=size)]))


def test_a_graph_entry_without_the_field_still_validates():
    assert _errors(_fm([_f()])) == []


# ---- the skills, the role and the docs say it ------------------------------


def test_skills_carry_the_rule():
    repo = Path(__file__).resolve().parents[1]
    skills = repo / "agents" / "pm" / "skills"
    decomposition = (skills / "task-decomposition" / "SKILL.md").read_text(encoding="utf-8")
    review = (skills / "plan-review" / "SKILL.md").read_text(encoding="utf-8")
    assert "(v1.8)" in decomposition.splitlines()[0] and "Step 5a" in decomposition
    for phrase in ("#226", "`size`", "work_units", "dependency seam", "project/planning.yml",
                   "12 work units", "2 gates", "consumer set", "shared foundation",
                   "`depends_on`", "the slice"):
        assert phrase in decomposition, phrase
    assert "(v1.7)" in review.splitlines()[0]
    for phrase in ("#226", "## Feature size", "`size`", "accepted", "feature-size-",
                   "specfuse pm answer", "--approval", "project/planning.yml"):
        assert phrase in review, phrase
    version = (repo / "agents" / "pm" / "version.md").read_text(encoding="utf-8")
    assert "Current version: **1.15.0**" in version
    entry = next(line for line in version.splitlines() if line.startswith("- `1.15.0`"))
    assert "#226" in entry and "Architectural justification:" in entry
    doc = (repo / "docs" / "feature-size.md").read_text(encoding="utf-8")
    for phrase in ("project/planning.yml", "max_work_units", "dependency seam", "--approval"):
        assert phrase in doc, phrase
    assert "feature-size.md" in (repo / "docs" / "operator-pipeline-reference.md").read_text(
        encoding="utf-8")
