"""A regeneration is its own graph entry, and gates the features that need it (#228).

`pm drift check` says which generated groups are behind and #207 lets a plan consume an
in-flight regeneration, but neither said whether the regenerated branch builds before features
are dispatched on top of it: the first work unit after a regeneration was, in effect, "make the
branch build", and a generator defect was attributed to a feature's work unit. So the
regeneration is planned as an entry of the graph (`regen` on an `implementation` entry), the
features that need the regenerated groups name them (`needs_regen`) and depend on it,
`specfuse pm evidence --check` refuses a plan not yet approved in which one does not, the
poller and the runner hold the dependents until the entry is done, and `--github` shows
whether the regen pull request's checks are green.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest
import yaml

from specfuse.orchestrator import (
    blockers,
    cli,
    evidence,
    poller,
    regen,
    runner,
    status,
    validate_event,
    validate_frontmatter,
)

INIT = "INIT-2026-0080"
SHA = "3f2a9c1d0"
EVIDENCE = {"status": "not-found", "commit": "f35d0533f", "searched": "git grep -i 'Orders'",
            "approach": "build"}
ACCEPTANCE = "build, generated suites and format are green on the regen branch"


def _regen(groups=("Orders",), **over):
    value = {"groups": list(groups), "specs_ref": SHA, "acceptance": ACCEPTANCE}
    value.update(over)
    return {k: v for k, v in value.items() if v is not None}


def _f(fid, deps=(), ftype="implementation", repo="acme/api", regen_=None, needs=None,
       evidence_=True):
    entry = {"id": fid, "type": ftype, "depends_on": list(deps), "assigned_repo": repo}
    if regen_ is not None:
        entry["regen"] = regen_
    elif ftype == "implementation" and evidence_:
        entry["main_evidence"] = dict(EVIDENCE)
    if needs is not None:
        entry["needs_regen"] = list(needs)
    return entry


def _fm(graph, state="planning", **extra):
    return {"correlation_id": INIT, "state": state, "involved_repos": ["acme/api", "acme/web"],
            "autonomy_default": "review", "feature_graph": graph, **extra}


def _messages(report):
    return [f["message"] for f in report["findings"]]


GATED = [_f("F01", regen_=_regen(("Orders", "Billing"))), _f("F02", deps=["F01"], needs=["Orders"])]


# ---- the check -------------------------------------------------------------


def test_a_feature_that_depends_on_the_regen_entry_passes():
    report = evidence.check(_fm(GATED))
    assert report["ok"] is True and report["findings"] == []
    regen_row, consumer = report["regen"]
    assert regen_row == {"id": "F01", "assigned_repo": "acme/api", "role": "regen",
                         "groups": ["Orders", "Billing"], "specs_ref": SHA, "pr": None,
                         "gated_by": [], "gates": ["F02"]}
    assert consumer["id"] == "F02" and consumer["role"] == "consumer"
    assert consumer["groups"] == ["Orders"] and consumer["gated_by"] == ["F01"]


def test_a_feature_that_needs_regenerated_groups_and_does_not_depend_on_the_entry_is_refused():
    graph = [_f("F01", regen_=_regen()), _f("F02", needs=["Orders"])]
    report = evidence.check(_fm(graph))
    assert report["ok"] is False
    (finding,) = report["findings"]
    assert finding["feature"] == "F02"
    assert "F02" in finding["message"] and "acme/api" in finding["message"]
    assert "Orders" in finding["message"] and "F01" in finding["message"]
    assert "depends_on" in finding["message"]


def test_a_plan_with_no_regen_entry_for_the_groups_is_refused():
    report = evidence.check(_fm([_f("F02", needs=["Orders"])]))
    assert report["ok"] is False
    (message,) = _messages(report)
    assert "F02" in message and "Orders" in message and "no regen entry" in message
    assert "covering" in message  # or the entry points at the pull request that covers it


def test_a_dependency_through_another_feature_counts():
    graph = [_f("F01", regen_=_regen()), _f("F02", deps=["F01"]), _f("F03", deps=["F02"], needs=["Orders"])]
    assert evidence.check(_fm(graph))["ok"] is True


def test_a_regen_entry_of_another_repo_does_not_count():
    graph = [_f("F01", repo="acme/web", regen_=_regen()), _f("F02", deps=["F01"], needs=["Orders"])]
    report = evidence.check(_fm(graph))
    assert report["ok"] is False
    assert "F02" in _messages(report)[0] and "acme/api" in _messages(report)[0]


def test_every_needed_group_must_be_regenerated_by_an_entry_it_depends_on():
    graph = [_f("F01", regen_=_regen(("Orders",))), _f("F02", deps=["F01"], needs=["Orders", "Billing"])]
    report = evidence.check(_fm(graph))
    assert report["ok"] is False
    (message,) = _messages(report)
    assert "Billing" in message and "Orders" not in message  # only what is not covered


def test_two_regen_entries_can_cover_the_groups_between_them():
    graph = [_f("F01", regen_=_regen(("Orders",))), _f("F02", regen_=_regen(("Billing",))),
             _f("F03", deps=["F01", "F02"], needs=["Orders", "Billing"])]
    assert evidence.check(_fm(graph))["ok"] is True


def test_an_entry_that_points_at_a_covering_pull_request_gates_the_same_way():
    graph = [_f("F01", regen_=_regen(pr="acme/api#412")), _f("F02", deps=["F01"], needs=["Orders"])]
    report = evidence.check(_fm(graph))
    assert report["ok"] is True
    assert report["regen"][0]["pr"] == "acme/api#412"


@pytest.mark.parametrize("state", ["generating", "in_progress", "blocked", "done"])
def test_an_approved_plan_is_reported_and_not_refused(state):
    report = evidence.check(_fm([_f("F02", needs=["Orders"])], state=state))
    assert report["ok"] is True and report["enforced"] is False
    assert report["findings"]  # still said


def test_strict_refuses_whatever_the_state():
    report = evidence.check(_fm([_f("F02", needs=["Orders"])], state="in_progress"), strict=True)
    assert report["ok"] is False


def test_a_regen_entry_needs_no_default_branch_evidence():
    # It regenerates; it does not build behaviour a default branch could already carry.
    report = evidence.check(_fm([_f("F01", regen_=_regen())]))
    assert report["findings"] == []
    assert report["features"] == []


def test_a_regen_entry_needs_no_size_estimate_and_no_close_judge():
    # #226 warns about an implementation entry with no estimate; a regen entry has no loop.
    report = evidence.check(_fm([_f("F01", regen_=_regen()), _f("F02", deps=["F01"], needs=["Orders"])]))
    assert [r["id"] for r in report["size"]] == ["F02"]
    assert not any("F01" in w and "size" in w for w in report["warnings"])
    assert any("F02" in w and "size" in w for w in report["warnings"])
    assert report["close_judge"] == []  # #225: no environment, so no judge mode is owed


def test_a_size_estimate_a_regen_entry_does_carry_is_still_checked():
    entry = {**_f("F01", regen_=_regen()), "size": {"work_units": 40, "gates": 1}}
    report = evidence.check(_fm([entry, _f("F02", deps=["F01"], needs=["Orders"])]))
    assert "F01" in [r["id"] for r in report["size"]]
    assert any("F01" in w for w in report["warnings"])


def test_a_graph_without_either_field_reports_no_regen_rows():
    report = evidence.check(_fm([_f("F01"), _f("F02", deps=["F01"])]))
    assert report["ok"] is True and report["regen"] == []


@pytest.mark.parametrize("value, phrase", [
    ("Orders at 3f2a9c1", "mapping"),
    (_regen(groups=()), "groups"),
    (_regen(specs_ref=None), "specs_ref"),
    (_regen(specs_ref="main"), "specs_ref"),
    (_regen(acceptance=None), "acceptance"),
    (_regen(pr="412"), "owner/repo#N"),
])
def test_an_incomplete_regen_entry_is_refused(value, phrase):
    report = evidence.check(_fm([_f("F01", regen_=value)]))
    assert report["ok"] is False
    assert any("F01" in m and phrase in m for m in _messages(report)), _messages(report)


def test_a_regen_entry_is_an_implementation_entry():
    report = evidence.check(_fm([_f("F01", ftype="qa_authoring", regen_=_regen())]))
    assert any("F01" in m and "implementation" in m for m in _messages(report))


def test_a_malformed_needs_regen_is_refused():
    graph = [_f("F01", regen_=_regen())]
    graph.append({**_f("F02", deps=["F01"]), "needs_regen": "Orders"})
    report = evidence.check(_fm(graph))
    assert any("F02" in m and "needs_regen" in m for m in _messages(report))


def test_a_regen_entry_nothing_depends_on_is_a_warning():
    report = evidence.check(_fm([_f("F01", regen_=_regen()), _f("F02")]))
    assert report["ok"] is True
    assert any("F01" in w and "nothing" in w for w in report["warnings"])


def test_unmet_names_the_regen_entries_a_feature_still_waits_for():
    graph = [_f("F01", regen_=_regen()), _f("F02", deps=["F01"]), _f("F03", deps=["F02"]), _f("F04")]
    assert regen.unmet("F03", graph, done=set()) == ["F01"]
    assert regen.unmet("F02", graph, done={"F01"}) == []
    assert regen.unmet("F04", graph, done=set()) == []
    assert regen.unmet("F01", graph, done=set()) == []  # the entry does not wait for itself


# ---- the plan section ------------------------------------------------------


def test_the_section_names_the_entry_its_acceptance_and_what_it_gates():
    graph = [_f("F01", regen_=_regen(("Orders", "Billing"), pr="acme/api#412", owner="pm-agent",
                                    generator_version="0.32.1")),
             _f("F02", deps=["F01"], needs=["Orders"])]
    text = regen.render_section(_fm(graph))
    assert text.startswith("## Regeneration\n")
    assert "**F01**" in text and "`acme/api`" in text and "Orders, Billing" in text
    assert SHA in text and "0.32.1" in text and "acme/api#412" in text and "pm-agent" in text
    assert ACCEPTANCE in text
    assert "**F02**" in text and "F01" in text.split("**F02**")[1]


def test_the_section_says_when_nothing_is_regenerated():
    assert "No feature in the graph" in regen.render_section(_fm([_f("F01")]))


PLAN = """# Plan

## How the graph was derived

- **F02** (`acme/api`, build): not found on main at `f35d0533f`; searched: x.

{section}## Feature graph

```yaml
{graph}```
"""


def _plan(graph, section=""):
    return PLAN.format(section=section, graph=yaml.safe_dump({"feature_graph": graph}, sort_keys=False))


def test_from_plan_wants_the_section_to_name_each_entry():
    report = evidence.check(_fm([]), plan_text=_plan(GATED))
    assert any("Regeneration" in m for m in _messages(report))
    section = "## Regeneration\n\n- **F01** regenerates Orders.\n\n"
    report = evidence.check(_fm([]), plan_text=_plan(GATED, section))
    assert any("F02" in m and "Regeneration" in m for m in _messages(report))
    section = "## Regeneration\n\n- **F01** regenerates Orders; **F02** waits for it.\n\n"
    assert evidence.check(_fm([]), plan_text=_plan(GATED, section))["findings"] == []


def test_from_plan_wants_no_section_when_nothing_is_regenerated():
    assert evidence.check(_fm([]), plan_text=_plan([_f("F02")]))["findings"] == []


# ---- the command -----------------------------------------------------------


REGISTRY = """---
correlation_id: {init}
state: {state}
involved_repos:
  - acme/api
autonomy_default: review
next_step:
  summary: "s"
  owner: pm-agent
{blocked_by}  updated: "2026-12-26"
feature_graph:
{graph}---

# Fixture
"""


def _registry(graph, state="planning", blocked_by=""):
    body = yaml.safe_dump(graph, sort_keys=False)
    return REGISTRY.format(init=INIT, state=state, graph=body, blocked_by=blocked_by)


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    return root


def _write(root, graph, **kw):
    path = root / "features" / f"{INIT}.md"
    path.write_text(_registry(graph, **kw), encoding="utf-8")
    return path


def _evidence(state, *args):
    return cli.main(["evidence", "--initiative", INIT, "--state-root", str(state), *args])


def test_cli_check_passes_when_the_feature_depends_on_the_regen_entry(state, capsys):
    _write(state, GATED)
    assert _evidence(state, "--check") == 0
    out = capsys.readouterr().out
    assert "F01" in out and "regen" in out


def test_cli_check_refuses_and_names_the_feature(state, capsys):
    _write(state, [_f("F01", regen_=_regen()), _f("F02", needs=["Orders"])])
    assert _evidence(state, "--check") == 1
    err = capsys.readouterr().err
    assert "error: F02 (acme/api)" in err and "Orders" in err and "F01" in err


def test_cli_check_does_not_refuse_an_approved_plan(state, capsys):
    _write(state, [_f("F02", needs=["Orders"])], state="in_progress")
    assert _evidence(state, "--check") == 0
    assert "note: F02" in capsys.readouterr().out
    assert _evidence(state, "--check", "--strict") == 1


def test_cli_json_carries_the_regen_rows(state, capsys):
    _write(state, GATED)
    assert _evidence(state, "--check", "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert [r["id"] for r in report["regen"]] == ["F01", "F02"]


def test_cli_markdown_prints_the_section_only_when_something_is_regenerated(state, capsys):
    _write(state, GATED)
    assert _evidence(state, "--markdown") == 0
    out = capsys.readouterr().out
    # beside the other sections: after "Environment", before "Close judge"; "Feature size" last
    assert (out.index("## Environment") < out.index("\n## Regeneration\n")
            < out.index("## Close judge") < out.index("## Feature size"))
    _write(state, [_f("F01")])
    assert _evidence(state, "--markdown") == 0
    assert "Regeneration" not in capsys.readouterr().out


# ---- the schema ------------------------------------------------------------


def _errors(fm):
    fm = {**fm, "state": "drafting"}
    return validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "doc")


@pytest.mark.parametrize("value", [
    _regen(),
    _regen(("Orders", "Billing"), generator_version="0.32.1", pr="acme/api#412", owner="pm-agent"),
])
def test_schema_accepts_a_regen_entry_and_its_consumers(value):
    assert _errors(_fm([_f("F01", regen_=value), _f("F02", deps=["F01"], needs=["Orders"])])) == []


@pytest.mark.parametrize("extra", [
    {"regen": "Orders"},
    {"regen": {"groups": ["Orders"], "acceptance": "a"}},
    {"regen": {"groups": [], "specs_ref": SHA, "acceptance": "a"}},
    {"regen": {"groups": ["Orders"], "specs_ref": "main", "acceptance": "a"}},
    {"regen": {"groups": ["Orders"], "specs_ref": SHA}},
    {"regen": {**_regen(), "pr": "412"}},
    {"regen": {**_regen(), "branch": "regen/orders"}},
    {"needs_regen": "Orders"},
    {"needs_regen": [""]},
])
def test_schema_rejects_a_malformed_regen_or_needs_regen(extra):
    assert _errors(_fm([{**_f("F01"), **extra}]))


def test_a_graph_entry_without_either_field_still_validates():
    assert _errors(_fm([_f("F01")])) == []


def _step(blocker):
    return {"summary": "s", "owner": "pm-agent", "updated": "2026-12-26", "blocked_by": [blocker]}


def test_a_blocker_can_name_the_graph_entry_it_is_reported_against():
    blocker = {"ref": "acme/generator#41", "kind": "issue", "until": "closed", "feature": "F01"}
    fm = _fm([_f("F01", regen_=_regen())], next_step=_step(blocker))
    assert validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "x") == []
    fm["next_step"]["blocked_by"][0]["feature"] = "the regen"
    assert validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "x")
    # the event that snapshots next_step accepts it too
    validator = validate_event.load_per_type_validator("feature_state_changed")
    payload = {"from_state": "in_progress", "to_state": "blocked", "trigger": "t",
               "next_step": _step({**blocker, "feature": "F01"})}
    assert list(validator.iter_errors(payload)) == []


# ---- is the regen branch green ---------------------------------------------


def _pr(state="OPEN", checks=(), **over):
    data = {"state": state, "mergedAt": None, "headRefName": "regen/orders",
            "url": "https://github.com/acme/api/pull/412", "statusCheckRollup": list(checks)}
    data.update(over)
    return data


def _run(data):
    calls = []

    def run(args):
        calls.append(args)
        if isinstance(data, Exception):
            raise data
        return json.dumps(data)

    run.calls = calls
    return run


def _check(name, conclusion="SUCCESS", status_="COMPLETED"):
    return {"__typename": "CheckRun", "name": name, "status": status_, "conclusion": conclusion}


def _context(name, state_="SUCCESS"):
    return {"__typename": "StatusContext", "context": name, "state": state_}


def test_an_open_pull_request_with_every_check_passed_is_green():
    run = _run(_pr(checks=[_check("build"), _check("format", "SKIPPED"), _context("generated-suites")]))
    view = regen.pr_status("acme/api#412", run)
    assert view["status"] == regen.GREEN and view["merged"] is False
    assert "3 checks passed" in view["detail"] and "regen/orders" in view["detail"]
    assert run.calls[0][:5] == ["pr", "view", "412", "--repo", "acme/api"]
    assert regen.done(view) is False  # green, and not merged yet


def test_a_failed_check_makes_it_failing_and_is_named():
    run = _run(_pr(checks=[_check("build", "FAILURE"), _check("format"), _context("suites", "ERROR")]))
    view = regen.pr_status("acme/api#412", run)
    assert view["status"] == regen.FAILING
    assert "build" in view["detail"] and "suites" in view["detail"] and "format" not in view["detail"]


def test_a_running_check_makes_it_pending():
    run = _run(_pr(checks=[_check("build"), _check("format", None, "IN_PROGRESS")]))
    view = regen.pr_status("acme/api#412", run)
    assert view["status"] == regen.PENDING and "format" in view["detail"]


def test_a_pull_request_with_no_check_yet_is_pending():
    assert regen.pr_status("acme/api#412", _run(_pr()))["status"] == regen.PENDING


def test_a_merged_green_pull_request_is_done():
    run = _run(_pr("MERGED", [_check("build")], mergedAt="2026-12-26T10:00:00Z"))
    view = regen.pr_status("acme/api#412", run)
    assert view["status"] == regen.GREEN and view["merged"] is True
    assert "merged 2026-12-26T10:00:00Z" in view["detail"]
    assert regen.done(view) is True


def test_a_pull_request_merged_with_a_failed_check_is_not_done():
    run = _run(_pr("MERGED", [_check("build", "FAILURE")], mergedAt="2026-12-26T10:00:00Z"))
    view = regen.pr_status("acme/api#412", run)
    assert view["status"] == regen.FAILING and view["merged"] is True
    assert regen.done(view) is False


def test_a_pull_request_closed_without_merging_is_failing():
    view = regen.pr_status("acme/api#412", _run(_pr("CLOSED", [_check("build")])))
    assert view["status"] == regen.FAILING and "closed without merging" in view["detail"]


def test_a_gh_failure_is_an_error_not_a_guess():
    view = regen.pr_status("acme/api#412", _run(blockers.BlockerError("gh not runnable")))
    assert view["status"] == regen.ERROR and "gh not runnable" in view["detail"]
    assert regen.done(view) is False
    assert regen.pr_status("412", _run(_pr()))["status"] == regen.ERROR


def test_offline_the_entry_is_unchecked():
    entry = _f("F01", regen_=_regen(pr="acme/api#412"))
    view = regen.view(entry)
    assert view["status"] == regen.UNCHECKED and view["merged"] is None and view["detail"] is None
    assert view["groups"] == ["Orders"] and view["pr"] == "acme/api#412"
    assert regen.view(_f("F02")) is None


def test_an_entry_without_a_pull_request_stays_unchecked_with_github():
    view = regen.view(_f("F01", regen_=_regen()), github=True, run=_run(_pr()))
    assert view["status"] == regen.UNCHECKED and "no pull request" in view["detail"]


# ---- pm status -------------------------------------------------------------


BLOCKED_BY = """  blocked_by:
    - ref: acme/generator#41
      kind: issue
      until: closed
      feature: F01
      note: "the generated Orders tests do not compile"
"""


def _view(state, monkeypatch, *, github=False, data=None):
    if data is not None:
        monkeypatch.setattr(blockers, "gh", _run(data))
        monkeypatch.setattr(status, "_github_labels", lambda fm, path: {})
        monkeypatch.setattr(blockers, "evaluate",
                            lambda declared, run=None: [{**blockers.declared(b), "status": "open",
                                                         "detail": "issue open"} for b in declared])
    return status.initiative_view(state / "features" / f"{INIT}.md", state, state.parent, github=github)


def test_status_shows_the_regen_entry_unchecked_offline(state, monkeypatch):
    _write(state, [_f("F01", regen_=_regen(pr="acme/api#412")), _f("F02", deps=["F01"], needs=["Orders"])],
           state="in_progress")
    f01, f02 = _view(state, monkeypatch)["features"]
    assert f01["regen"]["status"] == "unchecked" and f01["regen"]["pr"] == "acme/api#412"
    assert f01["regen"]["blocked_by"] == [] and f01["needs_regen"] == []
    assert f02["regen"] is None and f02["needs_regen"] == ["Orders"]


def test_status_with_github_says_whether_the_regen_branch_is_green(state, monkeypatch):
    _write(state, [_f("F01", regen_=_regen(pr="acme/api#412")), _f("F02", deps=["F01"], needs=["Orders"])],
           state="in_progress")
    view = _view(state, monkeypatch, github=True, data=_pr(checks=[_check("build", "FAILURE")]))
    assert view["features"][0]["regen"]["status"] == "failing"
    assert "build" in view["features"][0]["regen"]["detail"]


def test_a_failure_is_reported_against_the_regen_entry(state, monkeypatch):
    _write(state, [_f("F01", regen_=_regen(pr="acme/api#412")), _f("F02", deps=["F01"], needs=["Orders"])],
           state="in_progress", blocked_by=BLOCKED_BY)
    view = _view(state, monkeypatch)
    assert view["blockers"][0]["feature"] == "F01"
    assert view["features"][0]["regen"]["blocked_by"] == ["acme/generator#41"]
    text = status.render_text({"initiatives": [view], "escalations": [], "resources": []})
    regen_line = next(line for line in text.splitlines() if line.strip().startswith("regen "))
    assert "Orders" in regen_line and "acme/api#412" in regen_line and "unchecked" in regen_line
    assert "blocked by acme/generator#41" in regen_line
    assert "reported against F01" in text


# ---- the poller ------------------------------------------------------------


@pytest.fixture
def pass_(state, monkeypatch):
    """`poller.run_pass` over a registry with GitHub stubbed: returns (run, flips, dispatched)."""
    flips, dispatched = [], []
    monkeypatch.setattr(poller, "reconcile_label_history", lambda init, version, dry_run: 0)
    monkeypatch.setattr(poller, "progress_initiative", lambda init, dry_run, version: None)
    monkeypatch.setattr(poller, "refresh_feature_table", lambda init, dry_run: None)
    monkeypatch.setattr(poller, "watch_blockers", lambda init, dry_run: False)
    monkeypatch.setattr(poller, "emit_event", lambda init, event, dry_run: None)

    def flip(init, feat, new_state, dry_run, version):
        flips.append((feat.fid, new_state))
        feat.state_label = new_state

    monkeypatch.setattr(poller, "flip_state_label", flip)

    class Backend(poller.DispatchBackend):
        def dispatch(self, init, feat, dry_run):
            dispatched.append(feat.fid)

    def run(graph, labels, pr=None):
        path = _write(state, graph, state="in_progress")

        def hydrate(init):
            for fid, label in labels.items():
                init.features[fid].state_label = label
                init.features[fid].issue_number, init.features[fid].issue_repo = 1, "acme/api"

        monkeypatch.setattr(poller, "hydrate_from_github", hydrate)
        monkeypatch.setattr(blockers, "gh", _run(pr if pr is not None else _pr()))
        poller.run_pass(poller.load_initiative(path), Backend(), dry_run=False)

    return run, flips, dispatched


OWN = [_f("F01", regen_=_regen()), _f("F02", deps=["F01"], needs=["Orders"])]
CONSUMED = [_f("F01", regen_=_regen(pr="acme/api#412")), _f("F02", deps=["F01"], needs=["Orders"])]


def test_a_dependent_is_not_made_ready_while_the_regen_entry_is_not_done(pass_):
    run, flips, dispatched = pass_
    run(OWN, {"F01": "state:in-progress", "F02": "state:pending"})
    assert flips == [] and dispatched == []


def test_a_dependent_is_made_ready_once_the_regen_entry_is_done(pass_):
    run, flips, dispatched = pass_
    run(OWN, {"F01": "state:done", "F02": "state:pending"})
    assert flips == [("F02", "state:ready")] and dispatched == ["F02"]


def test_a_green_open_regen_pull_request_does_not_release_the_dependents(pass_):
    run, flips, _ = pass_
    run(CONSUMED, {"F01": "state:in-progress", "F02": "state:pending"}, _pr(checks=[_check("build")]))
    assert flips == []


def test_a_merged_green_regen_pull_request_releases_the_dependents(pass_, capsys):
    run, flips, dispatched = pass_
    run(CONSUMED, {"F01": "state:in-progress", "F02": "state:pending"},
        _pr("MERGED", [_check("build")], mergedAt="2026-12-26T10:00:00Z"))
    assert flips == [("F02", "state:ready")] and dispatched == ["F02"]
    assert "F01" in capsys.readouterr().out


def test_a_failing_regen_is_reported_against_the_regen_entry(pass_, capsys):
    run, flips, _ = pass_
    run(CONSUMED, {"F01": "state:in-progress", "F02": "state:pending"},
        _pr(checks=[_check("build", "FAILURE")]))
    out = capsys.readouterr().out
    assert flips == []
    line = next(ln for ln in out.splitlines() if "failing" in ln)
    assert "F01" in line and "acme/api#412" in line and "build" in line
    assert "report it against F01" in out and "kind: issue" in out and "F02" in out


def test_a_regen_entry_is_not_handed_to_the_component_loop(pass_, capsys):
    run, _, dispatched = pass_
    run(OWN, {"F01": "state:ready", "F02": "state:pending"})
    assert dispatched == []
    assert "generator hand-off" in capsys.readouterr().out


def test_load_initiative_carries_the_regen_field(state):
    init = poller.load_initiative(_write(state, CONSUMED))
    assert init.features["F01"].regen["pr"] == "acme/api#412"
    assert init.features["F02"].regen is None


# ---- the runner ------------------------------------------------------------


class _Line:
    def update(self, *a):
        pass

    def note(self, *a):
        pass


@pytest.fixture
def drive(state, tmp_path, monkeypatch):
    """`runner.drive` with every git / loop step stubbed; returns (run, loop calls)."""
    calls = []
    wt = tmp_path / "wt"

    def adopted(_path, cid, fid):
        fdir = wt / ".specfuse" / "features" / f"{cid}-{fid}-x"
        fdir.mkdir(parents=True, exist_ok=True)
        return fdir

    monkeypatch.setattr(runner, "run_poller", lambda *a, **k: 0)
    monkeypatch.setattr(runner.poller, "loop_command", lambda *a, **k: ["loop"])
    monkeypatch.setattr(runner, "feature_worktree", lambda *a, **k: (wt, "worktree"))
    monkeypatch.setattr(runner, "find_adopted_dir", adopted)
    monkeypatch.setattr(runner, "plan_complete", lambda *a, **k: False)
    monkeypatch.setattr(runner, "record_dispatch", lambda *a, **k: False)

    def fake_loop(path, name, dry_run):
        calls.append(name)
        return 1

    monkeypatch.setattr(runner, "run_loop", fake_loop)

    def not_asked(path):
        raise AssertionError("no regen entry in the graph: GitHub is not asked")

    def run(graph, regens=None):
        registry = _write(state, graph, state="in_progress")
        monkeypatch.setattr(runner, "regen_states",
                            not_asked if regens is None else lambda path: regens)
        args = argparse.Namespace(dry_run=False, approve=False)
        return runner.drive(args, registry, tmp_path, INIT, ["acme/api"], _Line())

    return run, calls


THREE = [_f("F01", regen_=_regen(pr="acme/api#412")), _f("F02", deps=["F01"], needs=["Orders"]),
         _f("F03")]


def test_runner_does_not_start_a_dependent_while_the_regen_is_not_done(drive, capsys):
    run, calls = drive
    rc = run(THREE, {"F01": {"done": False, "status": "failing", "detail": "failed: build"}})
    out = capsys.readouterr().out
    # F02 waits for the regen; F03, which needs nothing regenerated, still ran; F01 is no loop.
    assert calls == [f"{INIT}-F03-x"]
    assert f"[wait] {INIT}/F02" in out and "F01" in out and "failed: build" in out
    assert "waiting_regen" in out
    assert "REGEN F01" in out and "next_step.blocked_by" in out and "not against a work unit of F02" in out
    assert rc == 0  # a wait, not a failed prerequisite


def test_runner_starts_the_dependent_once_the_regen_is_done(drive):
    run, calls = drive
    run(THREE, {"F01": {"done": True, "status": "green", "detail": "merged"}})
    assert calls == [f"{INIT}-F02-x", f"{INIT}-F03-x"]


def test_runner_never_runs_a_loop_for_the_regen_entry(drive, capsys):
    run, calls = drive
    run([_f("F01", regen_=_regen())], {"F01": {"done": False, "status": "unchecked", "detail": None}})
    assert calls == []
    assert "REGEN" in capsys.readouterr().out


def test_runner_reads_no_regen_state_when_the_graph_has_no_regen_entry(drive):
    run, calls = drive
    run([_f("F03")])
    assert calls == [f"{INIT}-F03-x"]


def test_regen_states_reads_the_issue_and_the_pull_request(state, monkeypatch):
    path = _write(state, CONSUMED, state="in_progress")
    monkeypatch.setattr(poller, "hydrate_from_github", lambda init: None)
    monkeypatch.setattr(blockers, "gh", _run(_pr("MERGED", [_check("build")], mergedAt="t")))
    assert runner.regen_states(path)["F01"]["done"] is True
    monkeypatch.setattr(blockers, "gh", _run(_pr(checks=[_check("build", "FAILURE")])))
    states = runner.regen_states(path)
    assert states["F01"]["done"] is False and states["F01"]["status"] == "failing"
    assert set(states) == {"F01"}


def test_regen_states_does_not_guess_when_github_cannot_be_read(state, monkeypatch):
    path = _write(state, OWN, state="in_progress")

    def fail(init):
        raise RuntimeError("gh issue list failed")

    monkeypatch.setattr(poller, "hydrate_from_github", fail)
    states = runner.regen_states(path)
    assert states["F01"]["done"] is False and "gh issue list failed" in states["F01"]["detail"]


def test_waiting_for_a_regen_has_a_label_and_is_not_a_stop():
    assert "waiting_regen" in runner.STATUS_LABELS
    assert "waiting_regen" not in runner.STOPPED_STATUSES


def test_a_regen_entry_has_no_close_unit_to_stamp():
    from specfuse.orchestrator import verification

    fm = _fm([_f("F01", regen_=_regen()), _f("F02", deps=["F01"], needs=["Orders"])],
             verification={"full_suite": "last-close-per-component"})
    plan = verification.compute(fm)
    f01, f02 = plan["features"]
    assert f01["close"] is None and "not a loop feature" in f01["reason"]
    assert f02["close"] == verification.FULL
    assert plan["components"][0]["features"] == ["F02"]


# ---- the skills and the role say it ----------------------------------------


ROOT = Path(__file__).resolve().parents[1]


def test_skills_carry_the_rule():
    skills = ROOT / "agents" / "pm" / "skills"
    decomposition = (skills / "task-decomposition" / "SKILL.md").read_text(encoding="utf-8")
    review = (skills / "plan-review" / "SKILL.md").read_text(encoding="utf-8")
    for phrase in ("`regen`", "`needs_regen`", "#228", "Regeneration"):
        assert phrase in decomposition, phrase
        assert phrase in review, phrase
    assert "## Regeneration" in review
    for phrase in ("response models", "reason codes", "status codes", "kind: issue"):
        assert phrase in decomposition, phrase
    assert "Step 6c" in decomposition and "(v1.9)" in decomposition
    assert "(v1.8)" in review


def test_the_role_records_a_regen_owner_when_a_specs_change_merges_mid_initiative():
    role = (ROOT / "agents" / "pm" / "CLAUDE.md").read_text(encoding="utf-8")
    assert "#228" in role and "regen owner" in role
    for phrase in ("response models", "reason codes", "status codes"):
        assert phrase in role, phrase
    assert "kind: issue" in role and "not against a work unit" in role
    version = (ROOT / "agents" / "pm" / "version.md").read_text(encoding="utf-8")
    assert "Current version: **1.16.0**" in version
    entry = next(line for line in version.splitlines() if line.startswith("- `1.16.0`"))
    assert "#228" in entry and "Architectural justification:" in entry


def test_the_plugin_mirrors_the_rule():
    plugin = ROOT / "plugins" / "specfuse-orchestrator"
    for rel in ("agents/pm.md", "skills/pm/SKILL.md"):
        text = (plugin / rel).read_text(encoding="utf-8")
        assert "regen" in text and "#228" in text, rel


def test_the_docs_describe_it():
    page = (ROOT / "docs" / "regeneration-gate.md").read_text(encoding="utf-8")
    for phrase in ("`regen`", "`needs_regen`", "specfuse pm evidence", "--github", "waiting_regen"):
        assert phrase in page, phrase
    assert "regeneration-gate.md" in (ROOT / "docs" / "operator-pipeline-reference.md").read_text(encoding="utf-8")
