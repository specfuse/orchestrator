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


# --- render (part 2) ------------------------------------------------------------------------

def _page_data(page: str) -> dict:
    blob = re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S).group(1)
    return json.loads(blob.replace("<\\/", "</"))


def test_render_embeds_valid_decisions_and_counts_the_rest(root):
    _write(root, _decision("D-002"))
    _write(root, _decision("D-001", basis="human-answer", decided_by="human"))
    _write(root, _decision("D-003", chosen="maybe"))
    page = decisions.render(root, INIT, "example-org/orchestration")
    data = _page_data(page)
    assert [d["id"] for d in data["decisions"]] == ["D-001", "D-002"]
    assert data["invalid"] == 1
    assert data["review_repo"] == "example-org/orchestration"
    assert data["title"] == "Pilot" and "<title>Decisions · INIT-2026-0040 · Pilot</title>" in page


def test_render_escapes_markup_and_never_substitutes_twice(root):
    (root / "features" / f"{INIT}.md").write_text("---\ncorrelation_id: INIT-2026-0040\n---\n# A <b>__DATA__</b>\n")
    _write(root, _decision(topic="</script><script>alert(1)</script> __TITLE__"))
    page = decisions.render(root, INIT, None)
    assert page.count("</script>") == 2  # the data block and the page script, nothing injected
    assert "A &lt;b&gt;__DATA__&lt;/b&gt;" in page
    assert _page_data(page)["decisions"][0]["topic"].endswith("__TITLE__")


@pytest.mark.parametrize("url, slug", [
    ("https://github.com/example-org/orchestration.git", "example-org/orchestration"),
    ("git@github.com:example-org/orchestration.git", "example-org/orchestration"),
    ("https://github.com/example-org/orch.v2", "example-org/orch.v2"),
    ("https://gitlab.com/example-org/orchestration.git", None),
])
def test_review_repo_comes_from_the_origin_remote(root, url, slug):
    import subprocess

    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "remote", "add", "origin", url], check=True)
    assert decisions.review_repo(root) == slug


def test_review_repo_is_none_without_git(root):
    assert decisions.review_repo(root) is None


def test_cli_render_writes_where_asked_and_nothing_else_in_the_state_repo(root, tmp_path_factory, capsys):
    _write(root, _decision())
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    out = tmp_path_factory.mktemp("out") / "page.html"
    assert cli.main(["decisions", "render", "--initiative", INIT, "--state-root", str(root),
                     "--out", str(out)]) == 0
    assert capsys.readouterr().out.strip() == str(out)
    assert _page_data(out.read_text())["decisions"][0]["id"] == "D-001"
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_cli_render_to_stdout_and_by_default_next_to_the_log(root, capsys):
    _write(root, _decision())
    assert decisions.main(["render", "--initiative", INIT, "--state-root", str(root), "--out", "-"]) == 0
    page = capsys.readouterr().out
    assert page.startswith("<!DOCTYPE html>")
    assert decisions.main(["render", "--initiative", INIT, "--state-root", str(root)]) == 0
    target = root / "features" / f"{INIT}-decisions.html"
    assert capsys.readouterr().out.strip() == str(target)
    assert target.read_text() == page


def test_render_is_deterministic(root, monkeypatch):
    import datetime as dt
    import time

    _write(root, _decision("D-001"))
    _write(root, _decision("D-002", basis="human-answer", decided_by="human"))
    first = decisions.render(root, INIT, "example-org/orchestration")
    monkeypatch.setattr(time, "time", lambda: 0.0)

    class Later(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2031, 1, 1, tzinfo=tz)

    monkeypatch.setattr(dt, "datetime", Later)
    assert decisions.render(root, INIT, "example-org/orchestration") == first
    assert str(root) not in first


def test_render_check_passes_on_a_current_page_and_writes_nothing(root, capsys):
    _write(root, _decision())
    assert decisions.main(["render", "--initiative", INIT, "--state-root", str(root),
                           "--review-repo", "example-org/orchestration"]) == 0
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert decisions.main(["render", "--check", "--initiative", INIT, "--state-root", str(root),
                           "--review-repo", "example-org/orchestration"]) == 0
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_render_check_fails_on_a_stale_page(root, capsys):
    _write(root, _decision())
    assert decisions.main(["render", "--initiative", INIT, "--state-root", str(root)]) == 0
    _write(root, _decision("D-002"))
    capsys.readouterr()
    assert decisions.main(["render", "--check", "--initiative", INIT, "--state-root", str(root)]) == 1
    err = capsys.readouterr().err
    assert f"features/{INIT}-decisions.html is stale" in err
    assert f"specfuse pm decisions render --initiative {INIT}" in err


def test_render_check_fails_on_a_missing_page_only_when_there_are_decisions(root, capsys):
    assert decisions.main(["render", "--check", "--initiative", INIT, "--state-root", str(root)]) == 0
    _write(root, _decision())
    assert decisions.main(["render", "--check", "--initiative", INIT, "--state-root", str(root)]) == 1
    assert f"features/{INIT}-decisions.html is missing" in capsys.readouterr().err


def test_render_check_cannot_read_stdout(root):
    _write(root, _decision())
    assert decisions.main(["render", "--check", "--out", "-", "--initiative", INIT,
                           "--state-root", str(root)]) == 2


def test_the_page_is_not_a_log_or_a_registry(root):
    from specfuse.orchestrator import status

    _write(root, _decision())
    decisions.main(["render", "--initiative", INIT, "--state-root", str(root)])
    assert list(decisions.decision_dirs(root)) == [INIT]
    assert [p.name for p in status.registries(root)] == [f"{INIT}.md"]
    assert decisions.check(root) == (1, [])


def test_cli_render_needs_a_log(root):
    assert decisions.main(["render", "--initiative", "INIT-2026-0041", "--state-root", str(root)]) == 2


def test_page_script_parses(root, tmp_path):
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node")
    _write(root, _decision())
    page = decisions.render(root, INIT, "example-org/orchestration")
    script = page.rsplit("<script>", 1)[1].split("</script>", 1)[0]
    js = tmp_path / "page.js"
    js.write_text(script)
    r = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_page_renders_headless(root, tmp_path):
    """Run the page script under node with a minimal DOM stub: bar(), list() and every card()."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node")
    review = {"opened": "2026-12-20", "kind": "change", "channel": "session", "ask": "Why hold it?",
              "answer": "Dropped on request.", "outcome": "changed", "closed": "2026-12-20"}
    _write(root, _decision("D-001", status="superseded", superseded_by="D-002", reviews=[review]))
    _write(root, _decision("D-002", supersedes="D-001", basis="human-answer", decided_by="human",
                           confidence=None, confidence_why=None, chosen="self", phase=None))
    _write(root, _decision("D-003", confidence="low", reversible="one-way", amends=["F01"],
                           refs=["backend#7", "https://example.org/x", "docs/a.md"]))
    _write(root, _decision("D-004", chosen="nope"))
    page = tmp_path / "page.html"
    page.write_text(decisions.render(root, INIT, "example-org/orchestration"))
    r = subprocess.run([node, str(REPO / "tests" / "js" / "decisions_page_smoke.js"), str(page)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["cards"] == 2  # superseded D-001 hidden by default, D-004 invalid
    assert out["sum"].startswith("3 decisions (2 current) · 1 taken by agents: 1 low, 0 medium, 0 high")
    assert "1 you decided" in out["sum"]
    assert out["warn"].startswith("1 decision file(s) failed the check")


# --- init and the initiative close (part 3) -------------------------------------------------

class _Run:
    def __init__(self, returncode=0, stderr=""):
        self.calls: list[list[str]] = []
        self.returncode, self.stderr = returncode, stderr

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        return type("R", (), {"returncode": self.returncode, "stdout": "", "stderr": self.stderr})()


def test_init_creates_the_folder_and_ensures_the_label(root, monkeypatch, capsys):
    import shutil

    shutil.rmtree(root / "features" / f"{INIT}-decisions")
    run = _Run()
    monkeypatch.setattr(decisions.subprocess, "run", run)
    assert decisions.main(["init", "--initiative", INIT, "--state-root", str(root),
                           "--review-repo", "example-org/orchestration"]) == 0
    assert (root / "features" / f"{INIT}-decisions" / ".gitkeep").is_file()
    assert run.calls == [["gh", "label", "create", "decision-review", "--repo", "example-org/orchestration",
                          "--color", "C5DEF5", "--description", decisions.REVIEW_LABEL["description"], "--force"]]
    assert "label decision-review ensured on example-org/orchestration" in capsys.readouterr().out
    assert decisions.check(root) == (0, [])  # .gitkeep is not a decision file


def test_init_is_idempotent_and_keeps_no_gitkeep_once_decisions_exist(root, monkeypatch):
    _write(root, _decision())
    monkeypatch.setattr(decisions.subprocess, "run", _Run())
    assert decisions.init_log(root, INIT, review="example-org/orchestration") == 0
    assert decisions.init_log(root, INIT, review="example-org/orchestration") == 0
    assert not (root / "features" / f"{INIT}-decisions" / ".gitkeep").exists()


def test_init_without_label_makes_no_call(root, monkeypatch):
    run = _Run()
    monkeypatch.setattr(decisions.subprocess, "run", run)
    assert decisions.main(["init", "--initiative", INIT, "--state-root", str(root), "--no-label"]) == 0
    assert run.calls == []


def test_init_without_a_github_origin_skips_the_label(root, capsys):
    assert decisions.init_log(root, INIT) == 0
    assert "label decision-review skipped" in capsys.readouterr().out


def test_init_reports_a_failed_label(root, monkeypatch, capsys):
    monkeypatch.setattr(decisions.subprocess, "run", _Run(returncode=1, stderr="HTTP 403"))
    assert decisions.init_log(root, INIT, review="example-org/orchestration") == 1
    assert "HTTP 403" in capsys.readouterr().err


def test_init_needs_a_registry(root):
    assert decisions.main(["init", "--initiative", "INIT-2026-0041", "--state-root", str(root),
                           "--no-label"]) == 2


CLOSE_REGISTRY = """---
correlation_id: INIT-2026-0040
state: in_progress
involved_repos: [acme/api]
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
next_step:
  summary: "Merge"
  owner: runner
  updated: "2026-12-20"
---

# Pilot
"""


@pytest.fixture
def finished(root, monkeypatch):
    from specfuse.orchestrator import paths, poller

    (root / "events").mkdir()
    (root / "features" / f"{INIT}.md").write_text(CLOSE_REGISTRY)
    monkeypatch.setattr(paths, "state_root", lambda explicit=None: root)
    init = poller.load_initiative(root / "features" / f"{INIT}.md")
    init.features["F01"].state_label = "state:done"
    return init


def test_close_waits_for_open_reviews(root, finished, capsys):
    from specfuse.orchestrator import poller

    review = {"opened": "2026-12-20", "kind": "clarify", "channel": "session", "ask": "Why?", "outcome": "open"}
    _write(root, _decision(status="under-review", reviews=[review]))
    poller.progress_initiative(finished, dry_run=True, version="1.0.0")
    out = capsys.readouterr().out
    assert "1 decision(s) are under review" in out
    assert "in_progress -> done" not in out and "all_features_done" not in out


@pytest.mark.parametrize("with_log", [True, False])
def test_close_proceeds_without_open_reviews(root, finished, capsys, with_log):
    import shutil

    from specfuse.orchestrator import poller

    if with_log:
        _write(root, _decision())
    else:
        shutil.rmtree(root / "features" / f"{INIT}-decisions")
    poller.progress_initiative(finished, dry_run=False, version="1.0.0")
    assert "under review" not in capsys.readouterr().out
    log = (root / "events" / f"{INIT}.jsonl").read_text()
    assert '"to_state": "done"' in log and '"all_features_done"' in log


# --- amends (#208) --------------------------------------------------------------------------

GRAPH_REGISTRY = """---
correlation_id: INIT-2026-0040
state: in_progress
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
  - id: F03
    type: implementation
    depends_on: [F01]
    assigned_repo: acme/api
---
# Pilot
"""


@pytest.fixture
def graph(root):
    (root / "features" / f"{INIT}.md").write_text(GRAPH_REGISTRY)
    return root


def test_amends_is_optional_and_checked_against_the_feature_graph(graph):
    _write(graph, _decision("D-001", amends=["F03"]))
    _write(graph, _decision("D-002", amends=["F01", "F09"]))
    msgs = _messages(graph)
    assert msgs == [f"features/{INIT}-decisions/D-002.json: amends F09, which is not in the registry's feature_graph"]


@pytest.mark.parametrize("amends", [["F3"], ["feature:F03#brief"], [], ["F03", "F03"], "F03"])
def test_amends_shape(graph, amends):
    _write(graph, _decision(amends=amends))
    assert any("amends" in m for m in _messages(graph))


def test_amends_is_not_checked_when_the_registry_has_no_feature_graph(root):
    _write(root, _decision(amends=["F07"]))
    assert _messages(root) == []


def test_amending_lists_current_decisions_oldest_first(graph):
    _write(graph, _decision("D-012", date="2026-12-26", amends=["F03"], status="superseded",
                            superseded_by="D-013"))
    _write(graph, _decision("D-013", date="2026-12-26", amends=["F03"], supersedes="D-012",
                            topic="No regen in F03"))
    _write(graph, _decision("D-011", date="2026-12-25", amends=["F01", "F03"]))
    _write(graph, _decision("D-014", date="2026-12-27", amends=["F01"]))
    _write(graph, _decision("D-015", amends=["F03"], chosen="nope"))  # fails the check
    assert [d["id"] for d in decisions.amending(graph, INIT, "F03")] == ["D-011", "D-013"]
    assert decisions.amendments(graph, INIT) == {"F01": ["D-011", "D-014"], "F03": ["D-011", "D-013"]}


def test_cli_amending_text_and_json(graph, capsys):
    _write(graph, _decision("D-001", amends=["F03"], status="superseded", superseded_by="D-002"))
    _write(graph, _decision("D-002", amends=["F03"], supersedes="D-001", chosen="self",
                            basis="human-answer", decided_by="human"))
    assert cli.main(["decisions", "amending", "--initiative", INIT, "--feature", "F03",
                     "--state-root", str(graph)]) == 0
    out = capsys.readouterr().out
    chosen = next(o["summary"] for o in EXAMPLE["options"] if o["key"] == "self")
    assert out.startswith(f"Decisions that amend F03's brief ({INIT})")
    assert f"D-002 ({EXAMPLE['date']}): {EXAMPLE['topic']}" in out
    assert f"  Question: {EXAMPLE['question']}" in out
    assert f"  Chosen: {chosen} (self)" in out
    assert f"  Rationale: {EXAMPLE['rationale']}" in out and "  Replaces: D-001" in out
    assert "D-001 (" not in out
    assert decisions.main(["amending", "--initiative", INIT, "--feature", "F03", "--json",
                           "--state-root", str(graph)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [d["id"] for d in data["decisions"]] == ["D-002"]
    assert data["decisions"][0]["chosen_summary"] == chosen
    assert data["decisions"][0]["file"] == f"features/{INIT}-decisions/D-002.json"


def test_cli_amending_with_nothing_to_say(graph, capsys):
    assert decisions.main(["amending", "--initiative", INIT, "--feature", "F01",
                           "--state-root", str(graph)]) == 0
    assert capsys.readouterr().out == f"No current decision amends F01's brief ({INIT}).\n"
    import shutil

    shutil.rmtree(graph / "features" / f"{INIT}-decisions")
    assert decisions.main(["amending", "--initiative", INIT, "--feature", "F01",
                           "--state-root", str(graph)]) == 0


@pytest.mark.parametrize("feature, initiative", [("F09", INIT), ("3", INIT), ("F01", "INIT-2026-0041")])
def test_cli_amending_usage_errors(graph, feature, initiative):
    assert decisions.main(["amending", "--initiative", initiative, "--feature", feature,
                           "--state-root", str(graph)]) == 2


def test_the_page_shows_amends(graph):
    _write(graph, _decision("D-001", amends=["F03"]))
    page = decisions.render(graph, INIT, None)
    assert _page_data(page)["decisions"][0]["amends"] == ["F03"]
    assert "<div>Amends</div>" in page


def test_the_qa_dispatch_prompt_carries_the_amending_decisions(graph):
    from specfuse.orchestrator import qa_dispatcher

    _write(graph, _decision("D-001", amends=["F03"]))
    note = qa_dispatcher.amending_note(graph, f"{INIT}/F03")
    assert note.startswith("\n\nDecisions that amend F03's brief") and "D-001" in note
    assert qa_dispatcher.amending_note(graph, f"{INIT}/F01") == ""
    assert qa_dispatcher.amending_note(graph, "FEAT-2026-0001/T01") == ""
