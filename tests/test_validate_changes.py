"""`validate_changes`: what a pull request adds to an orchestration repo (#191).

Only the event lines a change appends are validated, so an invalid line already in a log
never fails a later PR; only registry files (`features/<ID>.md`) the change touches have
their frontmatter checked, never the `-plan.md` companions.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

from specfuse.orchestrator import cli, decisions, validate_changes

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).parent / "fixtures"

VALID = (FIXTURES / "valid_event.jsonl").read_text(encoding="utf-8").strip()
INVALID = json.dumps({"timestamp": "yesterday", "correlation_id": "INIT-2026-0001",
                      "event_type": "not_a_registered_type", "source": "pm"})
VALID_REGISTRY = (FIXTURES / "valid_frontmatter.md").read_text(encoding="utf-8")
INVALID_REGISTRY = (FIXTURES / "invalid_frontmatter.md").read_text(encoding="utf-8")

_GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
                          check=True, capture_output=True, text=True,
                          env={**os.environ, **_GIT_ENV}).stdout


def _commit(repo: Path, files: dict[str, str], message: str) -> None:
    for rel, content in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(content, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "--quiet", "-m", message)


@pytest.fixture
def repo(tmp_path):
    """An orchestration repo on `main` whose event log already holds an invalid line,
    with a `pr` branch checked out on top of it."""
    _git(tmp_path, "init", "--quiet", "-b", "main")
    (tmp_path / "project").mkdir()
    _commit(tmp_path, {
        "events/INIT-2026-0001.jsonl": f"{VALID}\n{INVALID}\n",
        "features/INIT-2026-0001.md": VALID_REGISTRY,
        "features/INIT-2026-0002.md": INVALID_REGISTRY,  # predates the check
    }, "history")
    _git(tmp_path, "checkout", "--quiet", "-b", "pr")
    return tmp_path


# --- the diff parser -------------------------------------------------------------------


def test_added_lines_numbers_lines_in_the_new_file():
    diff = (
        "diff --git a/events/A.jsonl b/events/A.jsonl\n"
        "index 1..2 100644\n"
        "--- a/events/A.jsonl\n"
        "+++ b/events/A.jsonl\n"
        "@@ -2,0 +3,2 @@\n"
        "+{\"a\": 1}\n"
        "+{\"b\": 2}\n"
        "@@ -9 +11 @@\n"
        "-{\"old\": 1}\n"
        "+{\"new\": 1}\n"
        "diff --git a/events/B.jsonl b/events/B.jsonl\n"
        "deleted file mode 100644\n"
        "--- a/events/B.jsonl\n"
        "+++ /dev/null\n"
        "@@ -1 +0,0 @@\n"
        "-{\"gone\": 1}\n"
    )
    assert validate_changes.added_lines(diff) == {
        "events/A.jsonl": [(3, '{"a": 1}'), (4, '{"b": 2}'), (11, '{"new": 1}')],
    }


def test_added_lines_keeps_a_line_separator_inside_a_json_string():
    diff = ("diff --git a/events/A.jsonl b/events/A.jsonl\n--- a/events/A.jsonl\n"
            "+++ b/events/A.jsonl\n@@ -0,0 +1 @@\n+{\"s\": \"a b\"}\n")
    assert validate_changes.added_lines(diff) == {"events/A.jsonl": [(1, '{"s": "a b"}')]}


def test_registry_pattern_skips_companions():
    match = validate_changes.REGISTRY.fullmatch
    assert match("features/INIT-2026-0001.md") and match("features/FEAT-2026-0004.md")
    assert match("features/FEAT-ACME-2026-0004.md")
    for name in ("INIT-2026-0001-plan.md", "INIT-2026-0001-issues-dryrun.md", "README.md",
                 "INIT-2026-0001-decisions/D-001.json"):
        assert not match(f"features/{name}"), name


# --- event lines ------------------------------------------------------------------------


def test_valid_added_lines_pass(repo):
    log = repo / "events" / "INIT-2026-0001.jsonl"
    _commit(repo, {"events/INIT-2026-0001.jsonl": log.read_text() + f"{VALID}\n{VALID}\n",
                   "events/INIT-2026-0003.jsonl": f"{VALID}\n"}, "append")
    errors, warnings, counts = validate_changes.check(repo, "main")
    assert errors == []
    assert counts == {"event_lines": 3, "event_logs": 2, "registries": 0, "decision_logs": 0}


def test_an_invalid_added_line_fails_at_its_line(repo):
    log = repo / "events" / "INIT-2026-0001.jsonl"
    _commit(repo, {"events/INIT-2026-0001.jsonl": log.read_text() + f"{VALID}\n{INVALID}\n"},
            "append")
    errors, _warnings, counts = validate_changes.check(repo, "main")
    assert errors and {(path, line) for path, line, _ in errors} == {("events/INIT-2026-0001.jsonl", 4)}
    assert any("not_a_registered_type" in msg for _p, _l, msg in errors)
    assert counts["event_lines"] == 2


def test_invalid_lines_already_on_the_base_are_ignored(repo):
    # Line 2 of the log is invalid and predates the change; the change only appends.
    log = repo / "events" / "INIT-2026-0001.jsonl"
    _commit(repo, {"events/INIT-2026-0001.jsonl": log.read_text() + f"{VALID}\n"}, "append")
    assert validate_changes.check(repo, "main")[0] == []


def test_only_changes_since_the_merge_base_count(repo):
    # main moves on with a bad line after the branch point: not this PR's doing.
    _git(repo, "checkout", "--quiet", "main")
    log = repo / "events" / "INIT-2026-0001.jsonl"
    _commit(repo, {"events/INIT-2026-0001.jsonl": log.read_text() + f"{INVALID}\n"}, "main moves")
    _git(repo, "checkout", "--quiet", "pr")
    _commit(repo, {"events/INIT-2026-0001.jsonl": log.read_text() + f"{VALID}\n"}, "append")
    assert validate_changes.check(repo, "main")[0] == []


def test_files_outside_events_logs_are_not_event_checked(repo):
    _commit(repo, {"events/archive/old.jsonl": "not json\n", "events/notes.txt": "not json\n"},
            "other files")
    errors, _w, counts = validate_changes.check(repo, "main")
    assert errors == [] and counts["event_lines"] == 0


# --- registry frontmatter ----------------------------------------------------------------


def test_a_changed_valid_registry_passes(repo):
    _commit(repo, {"features/INIT-2026-0001.md": VALID_REGISTRY + "\nMore prose.\n"}, "edit")
    errors, _w, counts = validate_changes.check(repo, "main")
    assert errors == [] and counts["registries"] == 1


def test_a_changed_invalid_registry_fails(repo):
    _commit(repo, {"features/INIT-2026-0001.md": INVALID_REGISTRY}, "break it")
    errors, _w, _c = validate_changes.check(repo, "main")
    assert errors and {p for p, _l, _m in errors} == {"features/INIT-2026-0001.md"}


def test_an_untouched_invalid_registry_is_not_checked(repo):
    # features/INIT-2026-0002.md is invalid on the base; this change leaves it alone.
    _commit(repo, {"features/INIT-2026-0001.md": VALID_REGISTRY + "\n.\n"}, "edit")
    assert validate_changes.check(repo, "main")[0] == []


def test_companions_without_frontmatter_are_skipped(repo):
    _commit(repo, {"features/INIT-2026-0001-plan.md": "# Plan\n\nNo frontmatter.\n",
                   "features/INIT-2026-0001-issues-dryrun.md": "dry run\n"}, "notes")
    errors, _w, counts = validate_changes.check(repo, "main")
    assert errors == [] and counts["registries"] == 0


def test_a_registry_without_frontmatter_is_an_error(repo, capsys):
    _commit(repo, {"features/INIT-2026-0003.md": "# No frontmatter\n"}, "bad")
    errors, _w, _c = validate_changes.check(repo, "main")
    assert [p for p, _l, _m in errors] == ["features/INIT-2026-0003.md"]


def test_registry_content_is_read_at_head_not_from_the_working_tree(repo):
    _commit(repo, {"features/INIT-2026-0001.md": INVALID_REGISTRY}, "break it")
    (repo / "features" / "INIT-2026-0001.md").write_text(VALID_REGISTRY)  # uncommitted
    assert validate_changes.check(repo, "main")[0]


# --- the command -------------------------------------------------------------------------


def test_main_exit_codes(repo, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert validate_changes.main(["--repo", str(repo), "--base", "main"]) == 0
    assert "ok: 0 added event line(s)" in capsys.readouterr().out
    assert validate_changes.main(["--repo", str(repo), "--base", "no-such-ref"]) == 2

    log = repo / "events" / "INIT-2026-0001.jsonl"
    _commit(repo, {"events/INIT-2026-0001.jsonl": log.read_text() + f"{INVALID}\n"}, "bad")
    capsys.readouterr()
    assert validate_changes.main(["--repo", str(repo), "--base", "main"]) == 1
    captured = capsys.readouterr()
    assert "events/INIT-2026-0001.jsonl:3" in captured.err
    assert "::error" not in captured.out


def test_main_annotates_errors_in_github_actions(repo, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    log = repo / "events" / "INIT-2026-0001.jsonl"
    _commit(repo, {"events/INIT-2026-0001.jsonl": log.read_text() + f"{INVALID}\n"}, "bad")
    assert validate_changes.main(["--repo", str(repo), "--base", "main"]) == 1
    assert "::error file=events/INIT-2026-0001.jsonl,line=3::" in capsys.readouterr().out


def test_pm_validate_changes_dispatches(repo, monkeypatch):
    monkeypatch.chdir(repo)
    assert cli.main(["validate-changes", "--base", "main"]) == 0


# --- the shipped workflow -------------------------------------------------------------


def _workflow() -> dict:
    return yaml.safe_load((REPO_ROOT / "shared" / "ci" / "orchestration" / "specfuse-validate.yml")
                          .read_text(encoding="utf-8"))


def test_workflow_runs_this_module_on_pull_requests():
    wf = _workflow()
    assert "pull_request" in wf[True]  # PyYAML reads the `on:` key as True
    steps = wf["jobs"]["validate"]["steps"]
    run = "\n".join(s.get("run", "") for s in steps)
    assert "shared/.substrate-version" in run
    assert '"specfuse-orchestrator==$version"' in run
    assert "python -m specfuse.orchestrator.validate_changes --base HEAD^1 --head HEAD" in run
    checkout = next(s for s in steps if s.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["fetch-depth"] >= 2


def test_workflow_is_not_installed_into_component_repos():
    manifest = yaml.safe_load((REPO_ROOT / "shared" / "distribution" / "ownership-manifest.yaml")
                              .read_text(encoding="utf-8"))
    for entry in manifest["entries"]:
        source = entry["canonical_source"]["path"]
        if entry.get("install"):
            assert not "shared/ci/orchestration/".startswith(source), entry["id"]
            assert not source.startswith("shared/ci/orchestration"), entry["id"]


def test_state_in_a_subdirectory_of_the_repo(tmp_path):
    _git(tmp_path, "init", "--quiet", "-b", "main")
    _commit(tmp_path, {"orch/events/INIT-2026-0001.jsonl": f"{INVALID}\n",
                       "orch/features/INIT-2026-0001.md": VALID_REGISTRY,
                       "events/INIT-2026-0001.jsonl": "outside the state dir\n"}, "history")
    _git(tmp_path, "checkout", "--quiet", "-b", "pr")
    _commit(tmp_path, {"orch/events/INIT-2026-0001.jsonl": f"{INVALID}\n{VALID}\n",
                       "orch/features/INIT-2026-0001.md": INVALID_REGISTRY,
                       "events/INIT-2026-0001.jsonl": "outside\nstill not json\n"}, "change")
    errors, _w, counts = validate_changes.check(tmp_path / "orch", "main")
    assert counts == {"event_lines": 1, "event_logs": 1, "registries": 1, "decision_logs": 0}
    assert {p for p, _l, _m in errors} == {"features/INIT-2026-0001.md"}


# --- decision logs (#210) ----------------------------------------------------------------

DECISION = json.loads((REPO_ROOT / "shared" / "schemas" / "examples" / "decision.json").read_text())
LOG = "features/INIT-2026-0001-decisions"
PAGE = "features/INIT-2026-0001-decisions.html"


def _decision(did: str = "D-001", **changes) -> str:
    return json.dumps({**DECISION, "id": did, **changes}, indent=2) + "\n"


def _page(repo: Path) -> str:
    """The page a fresh render gives for the log as it is in the working tree."""
    return decisions.render(repo, "INIT-2026-0001")


def test_decision_log_pattern():
    match = validate_changes.DECISION_PATH.fullmatch
    assert match(f"{LOG}/D-001.json").group(1) == "INIT-2026-0001"
    assert match(PAGE) and match(f"{LOG}/.gitkeep")
    for name in ("features/INIT-2026-0001.md", "features/INIT-2026-0001-plan.md",
                 "features/INIT-2026-0001-decisions.json"):
        assert not match(name), name


def test_a_valid_decision_with_its_current_page_passes(repo):
    _commit(repo, {f"{LOG}/D-001.json": _decision()}, "decide")
    _commit(repo, {PAGE: _page(repo)}, "page")
    errors, _w, counts = validate_changes.check(repo, "main")
    assert errors == [] and counts["decision_logs"] == 1


def test_a_bad_decision_file_fails(repo):
    _commit(repo, {f"{LOG}/D-001.json": _decision(decided_by="pm-agent")}, "decide")
    _commit(repo, {PAGE: _page(repo)}, "page")
    errors, _w, _c = validate_changes.check(repo, "main")
    assert [p for p, _l, _m in errors] == [f"{LOG}/D-001.json"]
    assert "decided_by" in errors[0][2]


def test_a_decision_without_its_page_fails(repo):
    _commit(repo, {f"{LOG}/D-001.json": _decision()}, "decide")
    errors, _w, _c = validate_changes.check(repo, "main")
    assert [p for p, _l, _m in errors] == [PAGE] and f"{PAGE} is missing" in errors[0][2]


def test_a_stale_page_fails(repo):
    _commit(repo, {f"{LOG}/D-001.json": _decision()}, "decide")
    _commit(repo, {PAGE: _page(repo)}, "page")
    _commit(repo, {f"{LOG}/D-002.json": _decision("D-002")}, "decide again, forget the page")
    errors, _w, _c = validate_changes.check(repo, "main")
    assert [p for p, _l, _m in errors] == [PAGE]
    assert "stale" in errors[0][2] and "specfuse pm decisions render --initiative INIT-2026-0001" in errors[0][2]


def test_an_edited_page_alone_is_checked(repo):
    _commit(repo, {f"{LOG}/D-001.json": _decision()}, "decide")
    _commit(repo, {PAGE: _page(repo)}, "page")
    _git(repo, "branch", "-f", "main", "HEAD")
    _commit(repo, {PAGE: _page(repo).replace("<title>", "<title>edited ")}, "hand edit")
    errors, _w, counts = validate_changes.check(repo, "main")
    assert counts["decision_logs"] == 1 and [p for p, _l, _m in errors] == [PAGE]


def test_a_page_of_the_older_single_file_log_is_not_checked(repo):
    """A repo still on `features/<INIT>-decisions.json` renders its page with its own tool:
    editing that page must not fail the check."""
    _commit(repo, {"features/INIT-2026-0001-decisions.json": "[]\n",
                   PAGE: "<html>hand-rendered</html>\n"}, "older log and its page")
    errors, _w, _c = validate_changes.check(repo, "main")
    assert errors == []


def test_decision_logs_are_read_at_head(repo):
    _commit(repo, {f"{LOG}/D-001.json": _decision(chosen="nope")}, "bad")
    (repo / LOG / "D-001.json").write_text(_decision())  # fixed, but not committed
    (repo / PAGE).write_text(_page(repo))
    errors, _w, _c = validate_changes.check(repo, "main")
    assert f"{LOG}/D-001.json" in {p for p, _l, _m in errors}


def test_an_untouched_bad_log_is_not_read(repo):
    _commit(repo, {f"{LOG}/D-001.json": _decision(chosen="nope")}, "bad, on main")
    _git(repo, "branch", "-f", "main", "HEAD")
    _commit(repo, {"features/INIT-2026-0001.md": VALID_REGISTRY + "\n.\n"}, "edit the registry")
    errors, _w, counts = validate_changes.check(repo, "main")
    assert errors == [] and counts["decision_logs"] == 0


def test_main_names_the_decision_logs(repo, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    _commit(repo, {f"{LOG}/D-001.json": _decision()}, "decide")
    _commit(repo, {PAGE: _page(repo)}, "page")
    assert validate_changes.main(["--repo", str(repo), "--base", "main"]) == 0
    assert "1 decision log(s)" in capsys.readouterr().out
