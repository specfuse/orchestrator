"""`specfuse qa plan check`: every plan step against the operation's response schema (#227)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import jsonschema
import pytest
import yaml

from specfuse.orchestrator import cli, plan_check, qa

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "qa_plan_check"
SPEC = FIXTURES / "openapi.yaml"
EXAMPLE_SPEC = REPO_ROOT / "tests" / "fixtures" / "qa_plan_check_example" / "openapi.yaml"
PLAN_SCHEMA = REPO_ROOT / "shared" / "schemas" / "test-plan.schema.json"
EXAMPLE_PLAN = REPO_ROOT / "shared" / "schemas" / "examples" / "test-plan.json"
DOC = REPO_ROOT / "docs" / "qa-plan-check.md"


def _test(test_id="widgets-list", steps=None, **extra):
    entry = {"test_id": test_id, "covers": "AC-1: something.", "commands": ["curl x"],
             "expected": "prose", **extra}
    if steps is not None:
        entry["steps"] = steps
    return entry


def _step(method="GET", path="/widgets", status=200, body=None, **extra):
    expect = {"status": status}
    if body is not None:
        expect["body"] = body
    return {"request": {"method": method, "path": path}, "expect": expect, **extra}


def _plan(*tests, **extra):
    return {"schema_version": 1, "feature_correlation_id": "FEAT-2026-0060",
            "tests": list(tests), **extra}


def _run(plan, spec=SPEC):
    return plan_check.check_plan(plan, plan_check.load_specs([spec]))


def _write(tmp_path, plan, name="FEAT-2026-0060.md"):
    path = tmp_path / name
    if name.endswith(".md"):
        path.write_text("---\n" + yaml.safe_dump(plan, sort_keys=False) + "---\n\n## Coverage notes\n",
                        encoding="utf-8")
    else:
        path.write_text(json.dumps(plan), encoding="utf-8")
    return path


def _reasons(items):
    return [f"{i.test_id}|{i.step}|{i.check}|{i.reason}" for i in items]


# --- a clean plan ---------------------------------------------------------------


def test_clean_plan_has_no_findings_and_no_warnings():
    report = _run(_plan(_test(steps=[
        _step(body=["$.data[0].id", ".meta.total", "#/data/0/status"]),
        _step(path="/widgets/42", body=["$.owner.name", "$.created_at"]),
    ])))
    assert _reasons(report.findings) == []
    assert _reasons(report.warnings) == []
    assert report.steps_checked == 2


def test_plan_schema_accepts_the_structured_fields():
    plan = _plan(
        _test(steps=[_step(id="list", body=["$.data"], preconditions=["seeded-widgets"]),
                     {"description": "restart the worker"}],
              preconditions=["seeded-widgets"]),
        fixtures=[{"id": "seeded-widgets", "description": "60 widgets", "commands": ["make seed"]}],
    )
    schema = json.loads(PLAN_SCHEMA.read_text(encoding="utf-8"))
    assert list(jsonschema.Draft202012Validator(schema).iter_errors(plan)) == []


def test_shipped_example_plan_checks_clean():
    plan = json.loads(EXAMPLE_PLAN.read_text(encoding="utf-8"))
    assert any("steps" in t for t in plan["tests"]), "the example shows the structured steps"
    report = _run(plan, spec=EXAMPLE_SPEC)
    assert _reasons(report.findings) == []
    assert _reasons(report.warnings) == []
    assert report.steps_checked == 2


# --- (a) route and method ---------------------------------------------------------


def test_route_that_does_not_exist_is_a_finding():
    report = _run(_plan(_test(steps=[_step(path="/widgetz", id="list")])))
    (f,) = report.findings
    assert (f.test_id, f.step, f.check) == ("widgets-list", "list", "route")
    assert "/widgetz" in f.reason and "/widgets" in f.reason


def test_method_the_route_does_not_declare_is_a_finding():
    report = _run(_plan(_test(steps=[_step(method="PATCH", path="/widgets/42")])))
    (f,) = report.findings
    assert (f.step, f.check) == ("steps[0]", "route")
    assert "PATCH" in f.reason and "DELETE, GET" in f.reason


@pytest.mark.parametrize("path", [
    "/widgets/42", "/widgets/{id}", "/widgets/{widgetId}", "/widgets/42/", "/widgets/42?expand=owner",
    "http://localhost:8080/widgets/42", "/api/v1/widgets/42", "http://localhost:8080/api/v1/widgets/42",
])
def test_concrete_urls_match_the_templated_route(path):
    report = _run(_plan(_test(steps=[_step(path=path, body=["$.id"])])))
    assert _reasons(report.findings) == []
    assert report.steps_checked == 1


def test_literal_route_wins_over_a_templated_one():
    # /widgets/export is its own operation (text/csv), not GET /widgets/{id}.
    report = _run(_plan(_test(steps=[_step(path="/widgets/export", body=["$.id"])])))
    assert report.findings == []
    assert "text/csv" in report.warnings[0].reason


def test_method_is_case_insensitive():
    assert _run(_plan(_test(steps=[_step(method="get")]))).findings == []


# --- (b) status codes --------------------------------------------------------------


def test_status_the_operation_never_returns_is_a_finding():
    report = _run(_plan(_test(steps=[_step(status=201)])))
    (f,) = report.findings
    assert f.check == "status"
    assert "201" in f.reason and "200, 400" in f.reason


def test_every_asserted_status_is_checked():
    report = _run(_plan(_test(steps=[_step(status=[200, "400", 500])])))
    assert [f.check for f in report.findings] == ["status"]
    assert "500" in report.findings[0].reason


def test_status_range_declares_its_codes():
    report = _run(_plan(_test(steps=[_step(path="/widgets/export", status=422, body=["$.error.code"])])))
    assert report.findings == [] and report.warnings == []


def test_status_covered_only_by_default_is_a_warning_not_a_pass():
    report = _run(_plan(_test(steps=[_step(method="POST", status=409, body=["$.error.code"])])))
    assert report.findings == []
    (w,) = report.warnings
    assert "default" in w.reason and "409" in w.reason


def test_integer_response_keys_in_the_spec_are_read():
    assert _run(_plan(_test(steps=[_step(method="POST", status=201, body=["$.id"])]))).findings == []


# --- (c) response paths --------------------------------------------------------------


def test_wrong_envelope_is_a_finding_naming_test_step_and_reason():
    report = _run(_plan(_test(test_id="widgets-page", steps=[_step(id="list", body=["#/items"])])))
    (f,) = report.findings
    assert (f.test_id, f.step, f.check) == ("widgets-page", "list", "path")
    assert "#/items" in f.reason and "items" in f.reason
    assert "data" in f.reason and "meta" in f.reason  # what the schema does declare


@pytest.mark.parametrize("path, expr", [
    ("/widgets", "$.data[0].id"),                 # $ref, array items, allOf
    ("/widgets", "$.data[*].tags[0]"),
    ("/widgets", "$['data'][0][\"status\"]"),
    ("/widgets", "$.data[-1].owner.name"),        # type: [object, "null"]
    ("/widgets", "$.data[0:2].id"),
    ("/widgets", ".data[].tags[]"),               # jq
    ("/widgets", ".data[0].owner?.name"),
    ("/widgets", '.["data"] | .[0] | .id'),
    ("/widgets", ".data | length"),
    ("/widgets", ".data | length == 50"),
    ("/widgets", "$.meta.total == 60"),
    ("/widgets", ".data[0].status != \"archived\""),
    ("/widgets", "#/data/0/tags/1"),              # JSON Pointer
    ("/widgets", "/meta/total"),
    ("/widgets", "$"),
    ("/widgets", "."),
    ("/pets", "$[0].lives"),                      # oneOf, $ref into another file
    ("/pets", ".[].tricks[0]"),
    ("/settings", "$.flags.beta"),                # additionalProperties schema
    ("/settings", "$.tree.children[0].children[1].name"),  # recursive schema
])
def test_paths_that_resolve(path, expr):
    report = _run(_plan(_test(steps=[_step(path=path, body=[expr])])))
    assert _reasons(report.findings) == []
    assert _reasons(report.warnings) == []


@pytest.mark.parametrize("path, expr, needle", [
    ("/widgets", "$.items[0].id", "items"),
    ("/widgets", "$.data.id", "array"),            # jq/JSONPath shape: data is an array
    ("/widgets", ".data[0].name", "name"),
    ("/widgets", "$.meta[0]", "object"),
    ("/widgets", "$.meta.total.value", "integer"),
    ("/widgets", "#/data/0/owner/email", "email"),
    ("/pets", "$[0].wings", "wings"),
    ("/pets", "$.name", "array"),
    ("/settings", "$.flags.beta.on", "boolean"),
])
def test_paths_that_do_not_resolve(path, expr, needle):
    report = _run(_plan(_test(steps=[_step(path=path, body=[expr])])))
    (f,) = report.findings
    assert f.check == "path"
    assert expr in f.reason and needle in f.reason


def test_failure_names_where_the_path_stops_and_what_is_declared():
    report = _run(_plan(_test(steps=[_step(body=["$.data[0].name"])])))
    reason = report.findings[0].reason
    assert "$.data[0]" in reason
    for declared in ("id", "created_at", "status", "tags", "owner"):  # both allOf branches
        assert declared in reason


def test_path_is_checked_against_the_schema_of_the_asserted_status():
    ok = _run(_plan(_test(steps=[_step(status=400, body=["$.error.code"])])))
    bad = _run(_plan(_test(steps=[_step(status=400, body=["$.data"])])))
    assert ok.findings == []
    assert "400" in bad.findings[0].reason


def test_body_path_on_a_response_without_a_body_is_a_finding():
    report = _run(_plan(_test(steps=[_step(method="DELETE", path="/widgets/1", status=204, body=["$.id"])])))
    (f,) = report.findings
    assert f.check == "path" and "no body" in f.reason


@pytest.mark.parametrize("expr, needle", [
    ("$..id", "recursive"),
    ("$.data[?(@.status=='open')].id", "filter"),
    ("the body has fifty widgets", "JSONPath"),
    (".data | map(.id)", "map(.id)"),
    (".data[0].id == .data[1].id", ".data[1].id"),
    ("$.extra.anything", "additionalProperties"),
    ("$.blob.x", "does not constrain"),
])
def test_what_the_checker_cannot_interpret_is_a_warning_never_a_pass_or_a_failure(expr, needle):
    report = _run(_plan(_test(steps=[_step(path="/settings" if "extra" in expr or "blob" in expr
                                           else "/widgets", body=[expr])])))
    assert report.findings == []
    (w,) = report.warnings
    assert w.check == "not-checked"
    assert needle in w.reason


def test_partly_interpreted_path_still_fails_on_the_part_that_is_wrong():
    report = _run(_plan(_test(steps=[_step(body=[".items | map(.id)"])])))
    assert [f.check for f in report.findings] == ["path"]


def test_non_json_response_body_is_not_checked():
    report = _run(_plan(_test(steps=[_step(path="/widgets/export", body=["$.rows"])])))
    assert report.findings == []
    assert "text/csv" in report.warnings[0].reason


def test_self_referencing_schema_does_not_hang(tmp_path):
    spec = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    spec["paths"]["/loop"] = {"get": {"responses": {"200": {"description": "x", "content": {
        "application/json": {"schema": {"$ref": "#/components/schemas/Loop"}}}}}}}
    path = tmp_path / "openapi.yaml"
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    report = _run(_plan(_test(steps=[_step(path="/loop", body=["$.x"])])), spec=path)
    assert report.findings == []
    assert len(report.warnings) == 1


def test_unresolvable_ref_is_a_warning(tmp_path):
    spec = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    spec["components"]["schemas"]["WidgetPage"]["properties"]["data"] = {"$ref": "#/components/schemas/Gone"}
    path = tmp_path / "openapi.yaml"
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    report = _run(_plan(_test(steps=[_step(body=["$.data[0].id"])])), spec=path)
    assert report.findings == []
    assert "Gone" in report.warnings[0].reason


def test_swagger_2_response_schema_and_base_path(tmp_path):
    path = tmp_path / "swagger.json"
    path.write_text(json.dumps({
        "swagger": "2.0", "basePath": "/v2",
        "paths": {"/things": {"get": {"responses": {"200": {
            "description": "ok", "schema": {"$ref": "#/definitions/Things"}}}}}},
        "definitions": {"Things": {"type": "object", "properties": {
            "data": {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "string"}}}}}}},
    }), encoding="utf-8")
    ok = _run(_plan(_test(steps=[_step(path="/v2/things", body=["$.data[0].id"])])), spec=path)
    bad = _run(_plan(_test(steps=[_step(path="/things", body=["$.items"])])), spec=path)
    assert ok.findings == [] and ok.warnings == []
    assert [f.check for f in bad.findings] == ["path"]


# --- steps the checker cannot read ------------------------------------------------------


def test_prose_only_test_is_reported_not_checked():
    report = _run(_plan(_test(test_id="legacy")))
    assert report.findings == []
    (w,) = report.warnings
    assert (w.test_id, w.step, w.check) == ("legacy", None, "not-checked")
    assert "steps" in w.reason
    assert report.steps_checked == 0


@pytest.mark.parametrize("step, needle", [
    ({"description": "restart the worker"}, "request"),
    ({"request": {"method": "GET"}, "expect": {"status": 200}}, "request"),
    ({"request": "GET /widgets", "expect": {"status": 200}}, "request"),
    ({"request": {"method": "GET", "path": "/widgets"}}, "expect"),
    ({"request": {"method": "GET", "path": "/widgets"}, "expect": {"status": True}}, "status"),
    ({"request": {"method": "GET", "path": "/widgets"}, "expect": {"body": ["$.data"]}}, "status"),
    ({"request": {"method": "GET", "path": "/widgets"}, "expect": {"status": 200, "body": [{"x": 1}]}},
     "body"),
    ("just prose", "mapping"),
])
def test_step_shapes_the_checker_cannot_read_are_warnings(step, needle):
    report = _run(_plan(_test(steps=[step])))
    assert report.findings == []
    assert len(report.warnings) == 1
    assert report.warnings[0].check == "not-checked"
    assert needle in report.warnings[0].reason


def test_route_is_still_checked_when_expect_is_missing():
    report = _run(_plan(_test(steps=[{"request": {"method": "GET", "path": "/nope"}}])))
    assert [f.check for f in report.findings] == ["route"]


# --- (d) preconditions -----------------------------------------------------------------


def test_preconditions_resolve_to_fixtures_and_earlier_steps():
    report = _run(_plan(
        _test(test_id="create", steps=[_step(method="POST", status=201, id="create-widget")]),
        _test(test_id="read", preconditions=["seeded-widgets", "create-widget"], steps=[
            _step(id="first"),
            _step(path="/widgets/1", preconditions=["first", "create-widget", "seeded-widgets"]),
        ]),
        fixtures=[{"id": "seeded-widgets", "description": "60 widgets"}],
    ))
    assert _reasons(report.findings) == []
    assert _reasons(report.warnings) == []


def test_precondition_naming_nothing_in_the_plan_is_a_finding():
    report = _run(_plan(_test(preconditions=["admin-token"], steps=[_step(preconditions=["seeded"])]),
                        fixtures=[{"id": "seeded-widgets"}]))
    assert [(f.step, f.check) for f in report.findings] == [(None, "precondition"),
                                                           ("steps[0]", "precondition")]
    assert "admin-token" in report.findings[0].reason
    assert "seeded-widgets" in report.findings[1].reason  # what exists


def test_precondition_on_a_prose_only_test_is_still_checked():
    report = _run(_plan(_test(preconditions=["nope"])))
    assert [f.check for f in report.findings] == ["precondition"]


def test_precondition_naming_a_step_that_runs_later_is_a_finding():
    report = _run(_plan(
        _test(test_id="read", preconditions=["create-widget"], steps=[
            _step(preconditions=["second"]), _step(id="second")]),
        _test(test_id="create", steps=[_step(method="POST", status=201, id="create-widget")]),
    ))
    assert [f.check for f in report.findings] == ["precondition", "precondition"]
    assert all("later" in f.reason or "after" in f.reason for f in report.findings)


def test_duplicate_fixture_or_step_id_is_a_finding():
    report = _run(_plan(
        _test(test_id="a", steps=[_step(id="x"), _step(id="x")]),
        _test(test_id="b", steps=[_step(id="seeded")]),
        fixtures=[{"id": "seeded"}, {"id": "seeded"}],
    ))
    assert sorted(f.check for f in report.findings) == ["plan", "plan", "plan"]


def test_precondition_of_the_wrong_type_is_a_warning():
    report = _run(_plan(_test(preconditions="seeded", steps=[_step()])))
    assert report.findings == []
    assert "preconditions" in report.warnings[0].reason


# --- the command -------------------------------------------------------------------------


def test_cli_exit_0_on_a_clean_plan(tmp_path, capsys):
    plan = _write(tmp_path, _plan(_test(steps=[_step(body=["$.data[0].id"])])))
    assert qa.main(["plan", "check", str(plan), "--spec", str(SPEC)]) == 0
    out = capsys.readouterr().out
    assert "ok" in out and "1 step" in out


def test_cli_exit_1_names_test_step_and_reason(tmp_path, capsys):
    plan = _write(tmp_path, _plan(_test(test_id="widgets-page", steps=[_step(id="list", body=["#/items"])])))
    assert qa.main(["plan", "check", str(plan), "--spec", str(SPEC)]) == 1
    out = capsys.readouterr().out
    assert re.search(r"finding: widgets-page / list: .*#/items", out)
    assert "test_plan_authored" in out


def test_cli_warnings_do_not_fail(tmp_path, capsys):
    plan = _write(tmp_path, _plan(_test(test_id="legacy")))
    assert qa.main(["plan", "check", str(plan), "--spec", str(SPEC)]) == 0
    out = capsys.readouterr().out
    assert re.search(r"warning: legacy: not checked", out)
    assert "1 not checked" in out


def test_cli_json(tmp_path, capsys):
    plan = _write(tmp_path, _plan(
        _test(test_id="widgets-page", steps=[_step(id="list", body=["#/items", "$..id"])]),
        _test(test_id="legacy")))
    assert qa.main(["plan", "check", str(plan), "--spec", str(SPEC), "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False
    assert data["plan"] == str(plan)
    assert data["specs"] == [str(SPEC)]
    assert data["tests"] == 2 and data["steps"] == 1 and data["steps_checked"] == 1
    (finding,) = data["findings"]
    assert finding["test_id"] == "widgets-page" and finding["step"] == "list"
    assert finding["check"] == "path" and "#/items" in finding["reason"]
    assert {w["test_id"] for w in data["warnings"]} == {"widgets-page", "legacy"}
    assert set(data["warnings"][0]) == {"test_id", "step", "check", "reason"}


def test_cli_reads_a_json_plan_and_a_specs_root(tmp_path, capsys):
    plan = _write(tmp_path, _plan(_test(steps=[_step(path="/pets", body=["$[0].lives"])])), name="plan.json")
    assert qa.main(["plan", "check", str(plan), "--spec", str(FIXTURES)]) == 0
    assert "openapi.yaml" in capsys.readouterr().out


def test_cli_several_specs(tmp_path):
    other = tmp_path / "other.yaml"
    other.write_text(yaml.safe_dump({"openapi": "3.1.0", "paths": {"/orders": {"get": {"responses": {
        "200": {"description": "x", "content": {"application/json": {"schema": {
            "type": "object", "properties": {"data": {"type": "array"}}}}}}}}}}}), encoding="utf-8")
    plan = _write(tmp_path, _plan(_test(steps=[_step(path="/orders", body=["$.data"]), _step()])))
    assert qa.main(["plan", "check", str(plan), "--spec", str(SPEC), "--spec", str(other)]) == 0


@pytest.mark.parametrize("make", ["no-plan", "no-spec", "no-frontmatter", "bad-yaml", "no-tests",
                                   "empty-root", "spec-not-openapi", "spec-bad-yaml"])
def test_cli_exit_2_on_unreadable_input(tmp_path, capsys, make):
    plan = _write(tmp_path, _plan(_test(steps=[_step()])))
    spec = SPEC
    if make == "no-plan":
        plan = tmp_path / "missing.md"
    elif make == "no-spec":
        spec = tmp_path / "missing.yaml"
    elif make == "no-frontmatter":
        plan.write_text("# A plan\n\nNo frontmatter.\n", encoding="utf-8")
    elif make == "bad-yaml":
        plan.write_text("---\ntests: [\n---\n", encoding="utf-8")
    elif make == "no-tests":
        plan.write_text("---\nschema_version: 1\n---\n", encoding="utf-8")
    elif make == "empty-root":
        spec = tmp_path / "specs"
        spec.mkdir()
        (spec / "notes.yaml").write_text("a: 1\n", encoding="utf-8")
    elif make == "spec-not-openapi":
        spec = tmp_path / "notes.yaml"
        spec.write_text("a: 1\n", encoding="utf-8")
    elif make == "spec-bad-yaml":
        spec = tmp_path / "openapi.yaml"
        spec.write_text("openapi: 3.0.3\npaths: [\n", encoding="utf-8")
    assert qa.main(["plan", "check", str(plan), "--spec", str(spec)]) == 2
    captured = capsys.readouterr()
    assert captured.err.startswith("error: ")
    assert captured.out == ""


def test_cli_requires_a_spec(tmp_path):
    plan = _write(tmp_path, _plan(_test(steps=[_step()])))
    with pytest.raises(SystemExit) as exc:
        qa.main(["plan", "check", str(plan)])
    assert exc.value.code == 2


def test_pm_cli_forwards_qa(tmp_path, capsys):
    plan = _write(tmp_path, _plan(_test(steps=[_step(status=201)])))
    assert cli.main(["qa", "plan", "check", str(plan), "--spec", str(SPEC)]) == 1
    assert "finding: widgets-list / steps[0]" in capsys.readouterr().out


def test_qa_main_reads_sys_argv(tmp_path, monkeypatch):
    """The umbrella `specfuse` command calls the target with no arguments."""
    plan = _write(tmp_path, _plan(_test(steps=[_step()])))
    monkeypatch.setattr("sys.argv", ["specfuse qa", "plan", "check", str(plan), "--spec", str(SPEC)])
    assert qa.main() == 0


# --- the surfaces that tell the QA agent to run it ---------------------------------------------


def test_doc_lists_every_json_field(tmp_path, capsys):
    plan = _write(tmp_path, _plan(_test(steps=[_step(body=["#/items"])]), _test(test_id="legacy")))
    qa.main(["plan", "check", str(plan), "--spec", str(SPEC), "--json"])
    data = json.loads(capsys.readouterr().out)
    doc = DOC.read_text(encoding="utf-8")
    fields = set(data) | set(data["findings"][0])
    missing = {f for f in fields if f"`{f}`" not in doc}
    assert missing == set(), "output fields missing from docs/qa-plan-check.md"


@pytest.mark.parametrize("rel", [
    "agents/qa/skills/qa-authoring/SKILL.md",
    "agents/qa/CLAUDE.md",
    "plugins/specfuse-orchestrator/agents/qa.md",
])
def test_qa_surfaces_run_the_check_before_the_event(rel):
    text = (REPO_ROOT / rel).read_text(encoding="utf-8")
    assert "specfuse pm qa plan check" in text  # the form every install has (#278)
    assert "test_plan_authored" in text


def test_authoring_skill_does_not_emit_on_findings():
    text = (REPO_ROOT / "agents/qa/skills/qa-authoring/SKILL.md").read_text(encoding="utf-8")
    assert "### Step 8 — Run the plan check" in text
    assert re.search(r"exit(s)? `1`.*\n?.*(not|never) emit", text, re.IGNORECASE)


# --- #243: an unbundled multi-file spec checks the same as its bundle ---------------------


def _multi_file_spec(tmp_path):
    """openapi.yaml whose operations and path items are `$ref`s into other folders."""
    files = {
        "openapi.yaml": {
            "openapi": "3.0.3", "info": {"title": "t", "version": "1"},
            "paths": {
                "/widgets": {"get": {"$ref": "./domains/widgets/operations/list-widgets.yaml#/get"}},
                "/things": {"$ref": "./domains/things/paths/things.yaml"},
            },
        },
        "domains/widgets/operations/list-widgets.yaml": {"get": {"responses": {
            "200": {"description": "ok", "content": {"application/json": {
                "schema": {"$ref": "../schemas/widget-page.yaml"}}}},
            "404": {"description": "none"}}}},
        "domains/widgets/schemas/widget-page.yaml": {"type": "object", "properties": {
            "data": {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "string"}}}}}},
        "domains/things/paths/things.yaml": {"get": {"responses": {
            "200": {"description": "ok", "content": {"application/json": {
                "schema": {"$ref": "../schemas/thing.yaml"}}}}}}},
        "domains/things/schemas/thing.yaml": {"type": "object", "properties": {"name": {"type": "string"}}},
    }
    for rel, doc in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return tmp_path


def test_operation_ref_is_followed(tmp_path):
    root = _multi_file_spec(tmp_path)
    ok = _run(_plan(_test(steps=[_step(status=200, body=["$.data[0].id"]),
                                 _step(status=404)])), spec=root)
    assert ok.findings == [] and ok.warnings == []
    bad = _run(_plan(_test(steps=[_step(status=500)])), spec=root)
    assert _reasons(bad.findings) == [
        "widgets-list|steps[0]|status|GET /widgets does not declare status 500 (declares 200, 404)"]


def test_path_item_ref_resolves_nested_refs_from_its_own_file(tmp_path):
    root = _multi_file_spec(tmp_path)
    ok = _run(_plan(_test(steps=[_step(path="/things", body=["$.name"])])), spec=root)
    assert ok.findings == [] and ok.warnings == []
    bad = _run(_plan(_test(steps=[_step(path="/things", body=["$.missing"])])), spec=root)
    assert [f.check for f in bad.findings] == ["path"]


def test_operation_ref_that_does_not_resolve_is_a_warning(tmp_path):
    root = _multi_file_spec(tmp_path)
    (root / "domains/widgets/operations/list-widgets.yaml").unlink()
    report = _run(_plan(_test(steps=[_step(status=200)])), spec=root)
    assert report.findings == []
    assert "list-widgets.yaml" in report.warnings[0].reason
