"""Initiative verification cadence (#211): which feature closes run the full suite.

`verification.compute` stamps, per component repo, the last remaining implementation feature
in dependency order with the full suite (every tied one on parallel branches), and every
other close with the gate's tests plus nearby areas. `every-close`, the default, keeps the
behaviour before the field existed.
"""

from __future__ import annotations

import json

import pytest

from specfuse.orchestrator import cli, validate_frontmatter, verification

INIT = "INIT-2026-0050"


def _f(fid, repo="acme/api", deps=(), ftype="implementation"):
    return {"id": fid, "type": ftype, "depends_on": list(deps), "assigned_repo": repo}


def _fm(graph, verification_=None, repos=("acme/api", "acme/web")):
    fm = {"correlation_id": INIT, "state": "drafting", "involved_repos": list(repos),
          "autonomy_default": "review", "feature_graph": graph}
    if verification_ is not None:
        fm["verification"] = verification_
    return fm


LAST = {"full_suite": "last-close-per-component"}


def _closes(plan):
    return {f["id"]: f["close"] for f in plan["features"]}


# ---- the computation -------------------------------------------------------


def test_default_is_every_close():
    plan = verification.compute(_fm([_f("F01"), _f("F02", deps=["F01"])]))
    assert plan["policy"] == {"full_suite": "every-close", "per_component": {}}
    assert _closes(plan) == {"F01": "full", "F02": "full"}


def test_chain_stamps_only_the_last_close():
    plan = verification.compute(_fm([_f("F01"), _f("F02", deps=["F01"]), _f("F03", deps=["F02"])], LAST))
    assert _closes(plan) == {"F01": "area", "F02": "area", "F03": "full"}
    comp = plan["components"][0]
    assert comp["full_suite_at"] == ["F03"] and comp["tie"] is False


def test_diamond_with_one_sink():
    graph = [_f("F01"), _f("F02", deps=["F01"]), _f("F03", deps=["F01"]), _f("F04", deps=["F02", "F03"])]
    assert _closes(verification.compute(_fm(graph, LAST))) == {
        "F01": "area", "F02": "area", "F03": "area", "F04": "full"}


def test_parallel_sinks_tie_and_each_runs_the_full_suite():
    graph = [_f("F01"), _f("F02", deps=["F01"]), _f("F03", deps=["F01"])]
    plan = verification.compute(_fm(graph, LAST))
    assert _closes(plan) == {"F01": "area", "F02": "full", "F03": "full"}
    comp = plan["components"][0]
    assert comp["tie"] is True and comp["full_suite_at"] == ["F02", "F03"]
    stamp = next(f["stamp"] for f in plan["features"] if f["id"] == "F02")
    assert "one of the last closes" in stamp and "F02, F03" in stamp


def test_multiple_repos_are_independent_but_order_is_transitive_across_them():
    # F01 (api) -> F02 (web) -> F03 (api): F03 comes after F01 through the web feature.
    graph = [_f("F01"), _f("F02", "acme/web", ["F01"]), _f("F03", deps=["F02"])]
    plan = verification.compute(_fm(graph, LAST))
    assert _closes(plan) == {"F01": "area", "F02": "full", "F03": "full"}
    assert {c["repo"]: c["full_suite_at"] for c in plan["components"]} == {
        "acme/api": ["F03"], "acme/web": ["F02"]}


def test_per_component_override():
    graph = [_f("F01"), _f("F02", deps=["F01"]), _f("F03", "acme/web"), _f("F04", "acme/web", ["F03"])]
    policy = {"full_suite": "last-close-per-component", "per_component": {"acme/web": "every-close"}}
    assert _closes(verification.compute(_fm(graph, policy))) == {
        "F01": "area", "F02": "full", "F03": "full", "F04": "full"}
    policy = {"per_component": {"acme/api": "last-close-per-component"}}
    assert _closes(verification.compute(_fm(graph, policy))) == {
        "F01": "area", "F02": "full", "F03": "full", "F04": "full"}


def test_done_features_take_no_stamp_and_do_not_count_as_later_closes():
    graph = [_f("F01"), _f("F02", deps=["F01"]), _f("F03", deps=["F01"])]
    plan = verification.compute(_fm(graph, LAST), {"F01": "done", "F03": "done"})
    assert _closes(plan) == {"F01": None, "F02": "full", "F03": None}
    assert next(f for f in plan["features"] if f["id"] == "F03")["reason"] == "already closed (done)"
    # Once the tie partner F03 is done, F02 alone is last.
    assert plan["components"][0]["tie"] is False


def test_the_stamp_moves_when_a_later_feature_of_the_repo_is_added():
    graph = [_f("F01"), _f("F02", deps=["F01"])]
    assert _closes(verification.compute(_fm(graph, LAST)))["F02"] == "full"
    later = graph + [_f("F05", deps=["F02"])]
    assert _closes(verification.compute(_fm(later, LAST))) == {"F01": "area", "F02": "area", "F05": "full"}


def test_abandoned_last_feature_leaves_the_repo_uncovered():
    graph = [_f("F01"), _f("F02", deps=["F01"])]
    plan = verification.compute(_fm(graph, LAST), {"F01": "done", "F02": "abandoned"})
    assert plan["components"][0]["uncovered"] is True
    plan = verification.compute(_fm(graph, LAST), {"F01": "done", "F02": "done"})
    assert plan["components"][0]["uncovered"] is False


def test_qa_features_have_no_close_unit_but_carry_order():
    # api F01 -> qa F02 (api) -> api F03: the QA feature still orders F01 before F03.
    graph = [_f("F01"), _f("F02", deps=["F01"], ftype="qa_execution"), _f("F03", deps=["F02"])]
    plan = verification.compute(_fm(graph, LAST))
    assert _closes(plan) == {"F01": "area", "F02": None, "F03": "full"}


def test_stamps_name_the_full_suite_close_and_the_evidence_reuse():
    plan = verification.compute(_fm([_f("F01"), _f("F02", deps=["F01"])], LAST))
    stamps = {f["id"]: f["stamp"] for f in plan["features"]}
    assert stamps["F02"].startswith("Close verification: run the full suite.")
    assert "specfuse/loop#3840" in stamps["F02"]
    assert stamps["F01"].startswith("Close verification: run the gate's tests plus the nearby functional areas")
    assert "F02" in stamps["F01"] and "nightly on main" in stamps["F01"]
    assert "specfuse/loop#3840" in plan["reclose"]


def test_per_component_outside_involved_repos_warns():
    plan = verification.compute(_fm([_f("F01")], {"per_component": {"acme/other": "every-close"}}))
    assert plan["warnings"] == ["verification.per_component names acme/other, which is not in involved_repos"]


def test_cycles_do_not_hang():
    graph = [_f("F01", deps=["F02"]), _f("F02", deps=["F01"])]
    assert set(_closes(verification.compute(_fm(graph, LAST))).values()) <= {"full", "area"}


# ---- the command -----------------------------------------------------------

REGISTRY = """---
correlation_id: INIT-2026-0050
state: in_progress
involved_repos: [acme/api]
autonomy_default: review
verification:
  full_suite: last-close-per-component
feature_graph:
  - {id: F01, type: implementation, depends_on: [], assigned_repo: acme/api}
  - {id: F02, type: implementation, depends_on: [F01], assigned_repo: acme/api}
  - {id: F03, type: implementation, depends_on: [F01], assigned_repo: acme/api}
---

# Example
"""


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / f"{INIT}.md").write_text(REGISTRY)
    ev = {"timestamp": "2026-12-20T10:00:00Z", "correlation_id": f"{INIT}/F03",
          "event_type": "task_completed", "source": "merge-watcher", "source_version": "1", "payload": {}}
    (root / "events" / f"{INIT}.jsonl").write_text(json.dumps(ev) + "\n")
    return root


def test_cli_json_reads_done_features_from_the_event_log(state, capsys):
    assert cli.main(["verification", "--initiative", INIT, "--state-root", str(state), "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert _closes(plan) == {"F01": "area", "F02": "full", "F03": None}


def test_cli_text(state, capsys):
    assert cli.main(["verification", "--initiative", INIT, "--state-root", str(state)]) == 0
    out = capsys.readouterr().out
    assert "acme/api [last-close-per-component] full suite at: F02" in out
    assert "specfuse/loop#3840" in out


def test_cli_unknown_initiative_exits_2(state, capsys):
    assert cli.main(["verification", "--initiative", "INIT-2026-0999", "--state-root", str(state)]) == 2


# ---- the schema ------------------------------------------------------------


def _errors(fm):
    return validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "doc")


@pytest.mark.parametrize("policy", [
    {},
    {"full_suite": "every-close"},
    {"full_suite": "last-close-per-component"},
    {"per_component": {"acme/api": "last-close-per-component"}},
    {"full_suite": "every-close", "per_component": {"acme/api": "every-close", "acme/web": "last-close-per-component"}},
])
def test_schema_accepts_the_policy(policy):
    assert _errors(_fm([_f("F01")], policy)) == []


@pytest.mark.parametrize("policy", [
    {"full_suite": "sometimes"},
    {"per_component": {"acme/api": "nightly"}},
    {"per_component": {"not-a-repo": "every-close"}},
    {"cadence": "every-close"},
    "every-close",
])
def test_schema_rejects_a_bad_policy(policy):
    assert _errors(_fm([_f("F01")], policy))


def test_a_registry_without_the_field_still_validates():
    assert _errors(_fm([_f("F01")])) == []
