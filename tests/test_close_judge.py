"""The terminal judge mode of a feature, settled at plan review (#225).

The loop's terminal judge re-runs a feature's oracle from its own sandbox. It cannot reach a
live local host and it times out on an hour-long suite, so the judge was turned off at close
time, after failed closes. `task-decomposition` proposes the mode on the graph entry
(`close_judge`: default, human-proof or disabled, with a reason), plan-review asks the human
through a `needs_human` item and records the reply with `specfuse pm answer`, the entry cites
it in `answer_ref`, and `specfuse pm evidence --check` refuses a plan not yet approved in which
a live-host feature has no mode, a changed mode has no reason, or (with `--approval`) a changed
mode has no recorded answer of the human. A standing authorization never covers it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from specfuse.orchestrator import cli, close_judge, evidence, validate_frontmatter

INIT = "INIT-2026-0080"
REF = f"{INIT}#needs_human/close-judge-f01"
ANSWERED = {"id": "close-judge-f01", "what": "Confirm the terminal judge is disabled for F01",
            "level": "stops", "since": "2026-12-20T10:00:00Z",
            "answer": {"text": "Yes, turn the judge off for F01.", "at": "2026-12-21T09:00:00Z",
                       "via": "chat"}}
OWED = {"id": "close-judge-f01", "what": "Confirm the terminal judge is disabled for F01",
        "level": "stops", "since": "2026-12-20T10:00:00Z"}
STANDING = {"id": "sa-1", "text": "Accept your recommendations.", "at": "2026-12-01T09:00:00Z",
            "via": "chat", "scope": ["re-arm-non-code-failure"]}
HOST = {"host": {"needs": "the API on the local HTTPS host", "exists": True},
        "auth": {"needs": "none"}, "data": {"needs": "none"}}
NO_HOST = {"host": {"needs": "none"}, "auth": {"needs": "none"}, "data": {"needs": "none"}}


def _judge(mode="disabled", reason="the oracle drives the local HTTPS host", ref=None):
    out = {"mode": mode}
    if reason is not None:
        out["reason"] = reason
    if ref is not None:
        out["answer_ref"] = ref
    return out


def _f(fid="F01", ftype="qa_execution", env=HOST, judge=None, repo="acme/api", deps=()):
    entry = {"id": fid, "type": ftype, "depends_on": list(deps), "assigned_repo": repo}
    if ftype == "implementation":
        entry["main_evidence"] = {"status": "not-found", "commit": "f35d0533f",
                                  "searched": "git grep -i 'Orders'", "approach": "build"}
    if env is not None:
        entry["environment"] = env
        entry["preflight"] = ["api-up"]
    if judge is not None:
        entry["close_judge"] = judge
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
        fm["next_step"] = {"summary": "Confirm the judge mode", "owner": "human",
                           "needs_human": list(owed), "updated": "2026-12-20"}
    return fm


def _messages(report):
    return [f["message"] for f in report["findings"]]


# ---- (a) a live-host feature says how its close is judged ------------------


def test_a_live_host_feature_without_a_close_judge_is_refused_and_named():
    report = evidence.check(_fm([_f()]))
    assert report["ok"] is False
    (finding,) = report["findings"]
    assert finding["feature"] == "F01"
    assert "F01" in finding["message"] and "acme/api" in finding["message"]
    assert "close_judge" in finding["message"] and "host" in finding["message"]


def test_a_live_host_feature_may_say_default_without_a_reason():
    report = evidence.check(_fm([_f(judge={"mode": "default"})]), approval=True)
    assert report["ok"] is True, _messages(report)
    (row,) = report["close_judge"]
    assert row == {"id": "F01", "type": "qa_execution", "assigned_repo": "acme/api",
                   "host_needed": True, "recorded": True, "mode": "default", "reason": None,
                   "answer_ref": None, "confirmed": False}


@pytest.mark.parametrize("entry", [
    _f(env=NO_HOST),
    _f(ftype="implementation", env=None),
    _f(ftype="qa_authoring", env=None),
])
def test_a_feature_that_needs_no_host_needs_no_close_judge(entry):
    report = evidence.check(_fm([entry]))
    assert report["ok"] is True, _messages(report)
    assert report["close_judge"] == []


def test_any_feature_may_carry_one_for_a_suite_longer_than_the_judges_timeout():
    judge = _judge("disabled", "the full suite runs for an hour, longer than the judge's timeout", REF)
    report = evidence.check(_fm([_f(ftype="implementation", env=None, judge=judge)],
                                answered=[ANSWERED]), approval=True)
    assert report["ok"] is True, _messages(report)
    assert report["close_judge"][0]["host_needed"] is False


# ---- (b) a changed mode says why -------------------------------------------


@pytest.mark.parametrize("mode", ["human-proof", "disabled"])
def test_a_non_default_mode_without_a_reason_is_refused(mode):
    report = evidence.check(_fm([_f(judge=_judge(mode, reason=None))]))
    assert report["ok"] is False
    assert any("F01" in m and "reason" in m and mode in m for m in _messages(report))


@pytest.mark.parametrize("judge, phrase", [
    ("disabled", "mapping"),
    ({"reason": "no mode"}, "mode"),
    ({"mode": "off", "reason": "x"}, "mode"),
    ({"mode": "disabled", "reason": "   "}, "reason"),
])
def test_a_malformed_close_judge_is_refused(judge, phrase):
    report = evidence.check(_fm([_f(judge=judge)]))
    assert report["ok"] is False
    assert any("F01" in m and phrase in m for m in _messages(report)), _messages(report)


# ---- (c) at approval a changed mode cites the human's recorded answer ------


def test_before_the_answer_a_proposed_mode_is_a_warning_not_a_refusal():
    report = evidence.check(_fm([_f(judge=_judge())], owed=[OWED]))
    assert report["ok"] is True, _messages(report)
    assert any("F01" in w and "answer_ref" in w for w in report["warnings"])
    assert report["close_judge"][0]["confirmed"] is False


@pytest.mark.parametrize("mode", ["human-proof", "disabled"])
def test_at_approval_a_non_default_mode_without_an_answer_ref_is_refused(mode):
    report = evidence.check(_fm([_f(judge=_judge(mode))], owed=[OWED]), approval=True)
    assert report["ok"] is False
    (message,) = _messages(report)
    assert "F01" in message and "answer_ref" in message and "specfuse pm answer" in message


def test_at_approval_an_answer_ref_that_resolves_to_an_answered_item_passes():
    report = evidence.check(_fm([_f(judge=_judge(ref=REF))], answered=[ANSWERED]), approval=True)
    assert report["ok"] is True, _messages(report)
    (row,) = report["close_judge"]
    assert row["answer_ref"] == REF and row["confirmed"] is True
    assert not any("answer_ref" in w for w in report["warnings"])


def test_an_answer_ref_to_an_item_not_answered_yet_is_refused():
    report = evidence.check(_fm([_f(judge=_judge(ref=REF))], owed=[OWED]))
    assert report["ok"] is False
    assert "does not resolve" in _messages(report)[0] and REF in _messages(report)[0]


def test_a_standing_authorization_is_refused_and_the_message_says_why():
    ref = f"{INIT}#standing/sa-1"
    report = evidence.check(_fm([_f(judge=_judge(ref=ref))], standing=[STANDING]))
    assert report["ok"] is False
    (message,) = _messages(report)
    assert "F01" in message and ref in message and "standing authorization" in message
    assert "re-arm" in message and "needs_human" in message


def test_an_answer_of_another_initiative_is_refused():
    ref = "INIT-2026-0001#needs_human/close-judge-f01"
    report = evidence.check(_fm([_f(judge=_judge(ref=ref))], answered=[ANSWERED]))
    assert report["ok"] is False
    assert "another initiative" in _messages(report)[0]


@pytest.mark.parametrize("ref", ["nh-1", "the human said yes in chat", 7])
def test_an_answer_ref_that_is_not_a_reference_is_refused(ref):
    report = evidence.check(_fm([_f(judge=_judge(ref=ref))], answered=[ANSWERED]))
    assert report["ok"] is False
    assert "answer_ref" in _messages(report)[0] and "needs_human" in _messages(report)[0]


def test_an_approved_plan_is_reported_not_refused():
    fm = _fm([_f()], state="in_progress")
    report = evidence.check(fm, approval=True)
    assert report["enforced"] is False and report["ok"] is True and report["findings"]
    assert evidence.check(fm, strict=True)["ok"] is False


# ---- the plan's "Close judge" section --------------------------------------


def test_render_section_shows_the_mode_reason_and_answer_per_feature():
    graph = [_f("F01", judge=_judge(ref=REF)),
             _f("F02", judge=_judge("human-proof", "the journey needs the consent screen")),
             _f("F03", judge={"mode": "default"}),
             _f("F04"),
             _f("F05", ftype="implementation", env=None)]
    text = close_judge.render_section(_fm(graph))
    assert text.startswith("## Close judge\n")
    assert "**F01**" in text and "`acme/api`" in text and "disabled" in text
    assert "the oracle drives the local HTTPS host" in text and f"`{REF}`" in text
    assert "**F02**" in text and "human step" in text and "confirmation is owed" in text
    assert "**F03**" in text and "default" in text
    assert "**F04**" in text and "not settled" in text
    assert "**F05**" not in text


def test_render_section_says_so_when_no_feature_is_concerned():
    text = close_judge.render_section(_fm([_f(ftype="implementation", env=None)]))
    assert "No feature in the graph" in text


PLAN = """---
feature_correlation_id: {init}
plan_pass: 1
---

# Plan review — {init}

## How the graph was derived

No implementation feature in the graph.

## Environment

- **F01** x

{section}
## Feature graph

```yaml
involved_repos:
  - acme/api
autonomy_default: review
feature_graph:
  - id: F01
    type: qa_execution
    depends_on: []
    assigned_repo: acme/api
    preflight: [api-up]
    environment:
      host: {{needs: "the API on the local HTTPS host", exists: true}}
      auth: {{needs: none}}
      data: {{needs: none}}
{judge}```

### Feature F01 — qa_execution, acme/api
"""
JUDGE = ('    close_judge:\n      mode: disabled\n      reason: "the oracle drives the local HTTPS host"\n'
         f'      answer_ref: "{REF}"\n')


def test_from_plan_wants_the_close_judge_section_to_name_each_feature():
    fm = _fm([], answered=[ANSWERED])
    plan = PLAN.format(init=INIT, section="", judge=JUDGE)
    report = evidence.check(fm, plan_text=plan, approval=True)
    assert report["ok"] is False and '"Close judge"' in _messages(report)[0]
    plan = PLAN.format(init=INIT, section="## Close judge\n\nnothing here\n\n", judge=JUDGE)
    report = evidence.check(fm, plan_text=plan, approval=True)
    assert report["ok"] is False and "does not name F01" in _messages(report)[0]
    plan = PLAN.format(init=INIT, section="## Close judge\n\n- **F01** x\n\n", judge=JUDGE)
    assert evidence.check(fm, plan_text=plan, approval=True)["ok"] is True


def test_from_plan_refuses_a_live_host_feature_the_human_added_without_one():
    plan = PLAN.format(init=INIT, section="## Close judge\n\n- **F01** x\n\n", judge="")
    report = evidence.check(_fm([]), plan_text=plan)
    assert report["ok"] is False and report["findings"][0]["feature"] == "F01"
    assert "close_judge" in _messages(report)[0]


# ---- the command -----------------------------------------------------------


def _registry(judge_yaml="", state="plan_review", history=""):
    return (f"---\ncorrelation_id: {INIT}\nstate: {state}\ninvolved_repos:\n  - acme/api\n"
            "autonomy_default: review\n"
            "next_step:\n  summary: review the plan\n  owner: human\n  updated: '2026-12-20'\n"
            f"{history}"
            "feature_graph:\n  - id: F01\n    type: qa_execution\n    depends_on: []\n"
            "    assigned_repo: acme/api\n    preflight: [api-up]\n    environment:\n"
            "      host: {needs: 'the API on the local HTTPS host', exists: true}\n"
            "      auth: {needs: none}\n      data: {needs: none}\n"
            f"{judge_yaml}---\n\n# Example\n")


HISTORY = ("history:\n  needs_human_answered:\n    - id: close-judge-f01\n"
           "      what: Confirm the terminal judge is disabled for F01\n      level: stops\n"
           "      since: '2026-12-20T10:00:00Z'\n      answer:\n"
           "        text: Yes, turn the judge off for F01.\n        at: '2026-12-21T09:00:00Z'\n"
           "        via: chat\n")
PROPOSED = "    close_judge:\n      mode: disabled\n      reason: the oracle drives the local HTTPS host\n"


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "project" / "preflight.yml").write_text("checks:\n  api-up:\n    command: 'true'\n")
    return root


def _run(state, *args):
    return cli.main(["evidence", "--initiative", INIT, "--state-root", str(state), *args])


def test_cli_check_refuses_a_live_host_feature_without_a_close_judge(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry())
    assert _run(state, "--check") == 1
    err = capsys.readouterr().err
    assert "F01" in err and "acme/api" in err and "close_judge" in err


def test_cli_a_proposed_mode_passes_the_check_and_fails_it_at_approval(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(PROPOSED))
    assert _run(state, "--check") == 0
    out = capsys.readouterr().out
    assert "close judge: disabled" in out and "warning:" in out
    assert _run(state, "--check", "--approval") == 1
    assert "answer_ref" in capsys.readouterr().err


def test_cli_at_approval_the_recorded_answer_is_read_from_the_registry(state, capsys):
    judge = PROPOSED + f"      answer_ref: '{REF}'\n"
    (state / "features" / f"{INIT}.md").write_text(_registry(judge, history=HISTORY))
    assert _run(state, "--check", "--approval", "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert report["approval"] is True
    assert report["close_judge"][0]["confirmed"] is True


def test_cli_markdown_prints_the_close_judge_section_last(state, capsys):
    (state / "features" / f"{INIT}.md").write_text(_registry(PROPOSED))
    assert _run(state, "--markdown") == 0
    out = capsys.readouterr().out
    assert out.index("\n## Environment\n") < out.index("\n## Close judge\n")
    assert "**F01**" in out.split("\n## Close judge\n")[1]


# ---- the schema ------------------------------------------------------------


def _errors(fm):
    fm = {**fm, "state": "drafting"}
    return validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "doc")


@pytest.mark.parametrize("judge", [
    {"mode": "default"},
    _judge("human-proof"),
    _judge("disabled", ref=REF),
    _judge("disabled", ref=f"{INIT}#standing/sa-1"),  # the check refuses it, with the reason
])
def test_schema_accepts_a_close_judge(judge):
    assert _errors(_fm([_f(judge=judge)])) == []


@pytest.mark.parametrize("judge", [
    "disabled",
    {"reason": "no mode"},
    {"mode": "off"},
    {"mode": "disabled", "reason": ""},
    {"mode": "disabled", "answer_ref": "nh-1"},
    {"mode": "disabled", "why": "x"},
])
def test_schema_rejects_a_malformed_close_judge(judge):
    assert _errors(_fm([_f(judge=judge)]))


def test_a_graph_entry_without_the_field_still_validates():
    assert _errors(_fm([_f()])) == []


# ---- the skills say it -----------------------------------------------------


def test_skills_carry_the_rule():
    skills = Path(__file__).resolve().parents[1] / "agents" / "pm" / "skills"
    decomposition = (skills / "task-decomposition" / "SKILL.md").read_text(encoding="utf-8")
    review = (skills / "plan-review" / "SKILL.md").read_text(encoding="utf-8")
    drafting = (skills / "issue-drafting" / "SKILL.md").read_text(encoding="utf-8")
    for phrase in ("close_judge", "human-proof", "#225"):
        assert phrase in decomposition, phrase
        assert phrase in review, phrase
        assert phrase in drafting, phrase
    assert "(v2.1)" in decomposition.splitlines()[0] and "Step 4b" in decomposition
    assert "(v1.10)" in review.splitlines()[0]
    for phrase in ("## Close judge", "needs_human", "specfuse pm answer", "--approval", "#standing/"):
        assert phrase in review, phrase
    assert "(v2.0)" in drafting.splitlines()[0]
    for phrase in ("judge_disabled", "judge_disabled_reason", "answer_ref", "specfuse/loop#3869"):
        assert phrase in drafting, phrase
