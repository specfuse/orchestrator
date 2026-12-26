# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""`specfuse pm update`: one PM status change, one commit (#210).

The registry's `next_step` is edited as text, so the rest of the frontmatter (comments, key
order, quoting, unknown keys inside `next_step`) and the body stay byte for byte; every check
runs on the new content before anything is written.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

from specfuse.orchestrator import cli, decisions, update

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = json.loads((REPO / "shared" / "schemas" / "examples" / "decision.json").read_text())
INIT = "INIT-2026-0040"
TODAY = "2026-12-27"

# Shaped like a registry a PM keeps by hand: a comment, quoted and unquoted scalars, an
# indentless list and a needs_human entry.
REGISTRY = """---
# Registry for the banking change requests initiative. Kept by the PM.
correlation_id: INIT-2026-0040
state: in_progress
next_step:
  summary: "F01 merged. F02 waits on the release"   # the human releases
  owner: human
  blocking_on: "acme/api release 4.2"
  needs_human:
  - what: "Release acme/api 4.2 to production"
    do: "gh workflow run deploy.yaml --repo acme/api"
    level: stops
    since: "2026-12-19T15:40:00Z"
  updated: "2026-12-19"
involved_repos:
  - acme/api
  - acme/app
autonomy_default: review
feature_graph:
- id: F01
  type: implementation
  depends_on: []
  assigned_repo: acme/api
- id: F02
  type: implementation
  depends_on: [F01]   # waits for the API
  assigned_repo: acme/app
---

# Banking change requests

## Description

A manager requests a change to an employee's banking details; another approves it.

next_step: this line is body text, not frontmatter.
"""

PLAN = """---
initiative: INIT-2026-0040
---

# Plan: banking change requests

## Feature graph

```yaml
feature_graph:
  - id: F01
## Progress inside a fence is not a heading
```

## Feature briefs

### F01

Add the endpoints.

## Progress (2026-12-20)

- F01 drafted.

## Open questions

- None.
"""

_GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), "-c", "commit.gpgsign=false", *args], check=True,
                          capture_output=True, text=True).stdout


@pytest.fixture
def root(tmp_path, monkeypatch):
    for k, v in _GIT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    monkeypatch.setattr(update, "_today", lambda: TODAY)
    root = tmp_path / "orch"
    (root / "project").mkdir(parents=True)
    (root / "features" / f"{INIT}-decisions").mkdir(parents=True)
    (root / "features" / f"{INIT}.md").write_text(REGISTRY)
    (root / "features" / f"{INIT}-plan.md").write_text(PLAN)
    (root / "features" / f"{INIT}-decisions" / ".gitkeep").touch()
    _git(root, "init", "--quiet", "-b", "main")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "start")
    return root


def _decision(did: str = "D-001", **changes) -> dict:
    return {**EXAMPLE, "id": did, **changes}


def _draft(tmp_path: Path, d: dict) -> Path:
    path = tmp_path / "drafts" / f"{d['id']}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(d, indent=2) + "\n")
    return path


def _fm(text: str) -> dict:
    return yaml.safe_load(text.split("---\n", 2)[1])


def _snapshot(root: Path) -> dict:
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file() and ".git" not in p.parts}


def _commits(root: Path) -> list[str]:
    return _git(root, "log", "--format=%s").splitlines()


def _update(root: Path, *args: str) -> int:
    return update.main(["--initiative", INIT, "--state-root", str(root), *args])


# The same with a key inside next_step that this command does not know (another writer's).
UNKNOWN = REGISTRY.replace('  updated: "2026-12-19"', '  blocked_by: [F01]\n  updated: "2026-12-19"')


# --- the next_step edit ---------------------------------------------------------------------

def test_only_next_step_changes():
    values = {"summary": "Arm F02 gate 2", "owner": "pm-agent", "owner_repo": None,
              "blocking_on": None, "updated": TODAY}
    new = update.set_next_step(UNKNOWN, values)
    old_lines, new_lines = UNKNOWN.splitlines(), new.splitlines()
    assert old_lines[4] == "next_step:" and old_lines[15] == "involved_repos:"
    assert new_lines[:4] == old_lines[:4]
    assert new_lines[14:] == old_lines[15:]  # one line shorter: blocking_on is gone
    assert new_lines[4:13] == [
        "next_step:",
        '  summary: "Arm F02 gate 2"',
        "  owner: pm-agent",
        "  needs_human:",
        '  - what: "Release acme/api 4.2 to production"',
        '    do: "gh workflow run deploy.yaml --repo acme/api"',
        "    level: stops",
        '    since: "2026-12-19T15:40:00Z"',
        "  blocked_by: [F01]",
    ]
    assert new_lines[13] == f'  updated: "{TODAY}"'
    before, after = _fm(UNKNOWN), _fm(new)
    assert {k: v for k, v in after.items() if k != "next_step"} == \
           {k: v for k, v in before.items() if k != "next_step"}
    assert after["next_step"]["needs_human"] == before["next_step"]["needs_human"]
    assert after["next_step"]["blocked_by"] == ["F01"]
    assert new.split("\n---\n", 1)[1] == UNKNOWN.split("\n---\n", 1)[1]
    update._verify_edit(UNKNOWN, new, values)


def test_missing_keys_are_inserted_in_order_and_owner_repo_kept_plain():
    text = REGISTRY.replace('  blocking_on: "acme/api release 4.2"\n', "")
    values = {"summary": "Loop grinds F02", "owner": "component-loop", "owner_repo": "acme/app",
              "blocking_on": "acme/api#12 merge", "updated": TODAY}
    new = update.set_next_step(text, values)
    lines = new.splitlines()
    i = lines.index("next_step:")
    assert lines[i + 1:i + 5] == ['  summary: "Loop grinds F02"', "  owner: component-loop",
                                  "  owner_repo: acme/app", '  blocking_on: "acme/api#12 merge"']
    update._verify_edit(text, new, values)


def test_a_registry_without_next_step_gets_one_after_state():
    text = REGISTRY.replace(REGISTRY[REGISTRY.index("next_step:"):REGISTRY.index("involved_repos:")], "")
    values = {"summary": "Decompose", "owner": "pm-agent", "owner_repo": None, "blocking_on": None,
              "updated": TODAY}
    new = update.set_next_step(text, values)
    assert "state: in_progress\nnext_step:\n  summary: \"Decompose\"\n  owner: pm-agent\n" \
           f'  updated: "{TODAY}"\ninvolved_repos:' in new
    update._verify_edit(text, new, values)


def test_prose_is_quoted_so_yaml_reads_it_back():
    tricky = 'Merge "F02": then #3, key: value; 100% \\ done'
    new = update.set_next_step(REGISTRY, {"summary": tricky, "updated": TODAY})
    assert _fm(new)["next_step"]["summary"] == tricky
    assert _fm(new)["next_step"]["updated"] == TODAY  # a string, not a date


def test_a_block_scalar_value_is_replaced_whole():
    text = REGISTRY.replace('  summary: "F01 merged. F02 waits on the release"   # the human releases\n',
                            "  summary: >\n    F01 merged.\n    F02 waits.\n  # owner next\n")
    values = {"summary": "One line", "updated": TODAY}
    new = update.set_next_step(text, values)
    assert '  summary: "One line"\n  # owner next\n  owner: human\n' in new
    update._verify_edit(text, new, values)


def test_flow_style_next_step_is_refused():
    text = REGISTRY.replace(REGISTRY[REGISTRY.index("next_step:"):REGISTRY.index("involved_repos:")],
                            'next_step: {summary: "x", owner: human, updated: "2026-12-01"}\n')
    with pytest.raises(update.UpdateError, match="flow style"):
        update.set_next_step(text, {"summary": "y"})


# --- the progress log -----------------------------------------------------------------------

def test_progress_goes_at_the_end_of_the_progress_section():
    new = update.append_progress(PLAN, "F01 merged (acme/api#12).", TODAY)
    assert f"## Progress (2026-12-20)\n\n- F01 drafted.\n- {TODAY}: F01 merged (acme/api#12).\n\n## Open questions" in new
    assert new.replace(f"- {TODAY}: F01 merged (acme/api#12).\n", "") == PLAN


def test_without_a_progress_section_one_is_added_at_the_end():
    plan = PLAN.replace("## Progress (2026-12-20)\n\n- F01 drafted.\n\n", "")
    new = update.append_progress(plan, "Started.", TODAY)
    assert new == plan + f"\n## Progress log\n\n- {TODAY}: Started.\n"


def test_an_empty_progress_section_gets_a_blank_line_first():
    new = update.append_progress("# Plan\n\n## Progress log\n", "First.", TODAY)
    assert new == f"# Plan\n\n## Progress log\n\n- {TODAY}: First.\n"


def test_the_last_progress_section_is_used():
    plan = PLAN.replace("## Open questions", "## Progress (2026-12-24)\n\n- F02 drafted.\n\n## Open questions")
    new = update.append_progress(plan, "F02 merged.", TODAY)
    assert f"- F02 drafted.\n- {TODAY}: F02 merged.\n" in new and f"- F01 drafted.\n- {TODAY}" not in new


# --- the command ----------------------------------------------------------------------------

def test_one_commit_for_the_whole_change(root, tmp_path, capsys):
    draft = _draft(tmp_path, _decision("D-001", amends=["F02"]))
    assert _update(root, "--summary", "Arm F02 gate 2", "--owner", "pm-agent",
                   "--progress", "Release 4.2 shipped; F02 unblocked.", "--decision", str(draft)) == 0
    assert _commits(root) == [f"chore({INIT}): Arm F02 gate 2", "start"]
    changed = set(_git(root, "show", "--name-only", "--format=", "HEAD").split())
    assert changed == {f"features/{INIT}.md", f"features/{INIT}-plan.md",
                       f"features/{INIT}-decisions/D-001.json", f"features/{INIT}-decisions.html"}
    assert _git(root, "status", "--porcelain") == ""
    step = _fm((root / "features" / f"{INIT}.md").read_text())["next_step"]
    assert step["summary"] == "Arm F02 gate 2" and step["owner"] == "pm-agent"
    assert step["updated"] == TODAY and "blocking_on" not in step and step["needs_human"]
    assert f"- {TODAY}: Release 4.2 shipped; F02 unblocked.\n" in (root / "features" / f"{INIT}-plan.md").read_text()
    assert decisions.check_page(root, INIT) is None
    body = _git(root, "log", "-1", "--format=%b")
    assert "Progress: Release 4.2 shipped; F02 unblocked." in body and "Decisions: D-001" in body


def test_a_bad_decision_stops_everything(root, tmp_path, capsys):
    draft = _draft(tmp_path, _decision("D-001", decided_by="pm-agent"))
    before = _snapshot(root)
    assert _update(root, "--summary", "x", "--owner", "pm-agent", "--progress", "p",
                   "--decision", str(draft)) == 1
    err = capsys.readouterr().err
    assert "decided_by" in err and "nothing written" in err
    assert _snapshot(root) == before and _commits(root) == ["start"]


def test_an_amends_outside_the_feature_graph_stops_everything(root, tmp_path, capsys):
    draft = _draft(tmp_path, _decision("D-001", amends=["F07"]))
    before = _snapshot(root)
    assert _update(root, "--summary", "x", "--owner", "pm-agent", "--decision", str(draft)) == 1
    assert "amends F07" in capsys.readouterr().err
    assert _snapshot(root) == before


def test_an_invalid_registry_stops_everything(root, capsys):
    before = _snapshot(root)
    assert _update(root, "--summary", "x" * 501, "--owner", "pm-agent") == 1
    assert "summary" in capsys.readouterr().err
    assert _snapshot(root) == before


def test_owner_must_be_in_the_schema_enum(root, capsys):
    with pytest.raises(SystemExit) as exc:
        _update(root, "--summary", "x", "--owner", "pm")
    assert exc.value.code == 2
    assert "pm-agent" in capsys.readouterr().err


def test_a_repo_scoped_owner_needs_a_repo(root, capsys):
    assert _update(root, "--summary", "x", "--owner", "component-loop") == 2
    assert "--owner-repo" in capsys.readouterr().err
    assert _update(root, "--summary", "x", "--owner", "human", "--owner-repo", "acme/api") == 2
    assert _update(root, "--summary", "Loop grinds F02", "--owner", "component-loop",
                   "--owner-repo", "acme/app", "--blocking-on", "acme/api#12") == 0
    step = _fm((root / "features" / f"{INIT}.md").read_text())["next_step"]
    assert step["owner_repo"] == "acme/app" and step["blocking_on"] == "acme/api#12"
    assert _update(root, "--summary", "Still grinding", "--owner", "component-loop") == 0  # kept
    assert _fm((root / "features" / f"{INIT}.md").read_text())["next_step"]["owner_repo"] == "acme/app"


def test_dry_run_writes_nothing(root, tmp_path, capsys):
    draft = _draft(tmp_path, _decision("D-001"))
    before = _snapshot(root)
    assert _update(root, "--summary", "Arm F02", "--owner", "pm-agent", "--progress", "p",
                   "--decision", str(draft), "--dry-run") == 0
    out = capsys.readouterr().out
    assert f"+++ b/features/{INIT}.md" in out and f"+++ b/features/{INIT}-plan.md" in out
    assert f"would add features/{INIT}-decisions/D-001.json" in out
    assert f"would render features/{INIT}-decisions.html" in out
    assert f"would commit: chore({INIT}): Arm F02" in out
    assert _snapshot(root) == before and _commits(root) == ["start"]


def test_no_commit_writes_the_files(root):
    assert _update(root, "--summary", "Arm F02", "--owner", "pm-agent", "--no-commit") == 0
    assert _commits(root) == ["start"]
    assert _git(root, "status", "--porcelain").split() == ["M", f"features/{INIT}.md"]


def test_a_decision_already_in_the_log_is_checked_not_copied(root, capsys):
    path = root / "features" / f"{INIT}-decisions" / "D-001.json"
    path.write_text(json.dumps(_decision("D-001")))
    assert _update(root, "--summary", "x", "--owner", "pm-agent", "--decision", str(path)) == 0
    changed = set(_git(root, "show", "--name-only", "--format=", "HEAD").split())
    # the PM wrote D-001 into the log itself; the commit carries it with the page
    assert changed == {f"features/{INIT}.md", f"features/{INIT}-decisions/D-001.json",
                       f"features/{INIT}-decisions.html"}


def test_an_id_collision_stops_everything(root, tmp_path, capsys):
    (root / "features" / f"{INIT}-decisions" / "D-001.json").write_text(json.dumps(_decision("D-001")))
    draft = _draft(tmp_path, _decision("D-001", topic="Something else"))
    assert _update(root, "--summary", "x", "--owner", "pm-agent", "--decision", str(draft)) == 1
    assert "next-id" in capsys.readouterr().err


def test_the_page_is_rendered_even_without_new_decisions(root):
    (root / "features" / f"{INIT}-decisions" / "D-001.json").write_text(json.dumps(_decision("D-001")))
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "decision, page forgotten")
    assert _update(root, "--summary", "x", "--owner", "pm-agent") == 0
    assert decisions.check_page(root, INIT) is None


def test_no_page_without_decisions(root):
    assert _update(root, "--summary", "x", "--owner", "pm-agent") == 0
    assert not decisions.page_path(root, INIT).exists()


def test_usage_errors(root, tmp_path, capsys):
    assert update.main(["--initiative", "INIT-2026-0041", "--state-root", str(root),
                        "--summary", "x", "--owner", "pm-agent"]) == 2
    assert update.main(["--initiative", "nope", "--state-root", str(root),
                        "--summary", "x", "--owner", "pm-agent"]) == 2
    (root / "features" / f"{INIT}-plan.md").unlink()
    assert _update(root, "--summary", "x", "--owner", "pm-agent", "--progress", "p") == 2
    assert _update(root, "--summary", "x", "--owner", "pm-agent", "--progress", "two\nlines") == 2
    assert _update(root, "--summary", "x", "--owner", "pm-agent", "--decision",
                   str(tmp_path / "missing.json")) == 2


def test_outside_git_it_needs_no_commit(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(update, "_today", lambda: TODAY)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    root = tmp_path / "orch"
    (root / "project").mkdir(parents=True)
    (root / "features").mkdir()
    (root / "features" / f"{INIT}.md").write_text(REGISTRY)
    assert _update(root, "--summary", "x", "--owner", "pm-agent") == 2
    assert "--no-commit" in capsys.readouterr().err
    assert (root / "features" / f"{INIT}.md").read_text() == REGISTRY
    assert _update(root, "--summary", "x", "--owner", "pm-agent", "--no-commit") == 0


def test_long_summaries_make_a_short_subject():
    subject, body = update.commit_message(INIT, "word " * 60, None, [])
    assert subject.startswith(f"chore({INIT}): word word") and subject.endswith("...")
    assert len(subject) <= 100 and body == ("word " * 60).strip()


def test_pm_update_dispatches(root, monkeypatch):
    monkeypatch.chdir(root)
    assert cli.main(["update", "--initiative", INIT, "--summary", "Arm F02", "--owner", "pm-agent"]) == 0
    assert _commits(root)[0] == f"chore({INIT}): Arm F02"


def test_typed_blockers_and_answered_history_survive_an_update(root):
    """`pm update` rewrites summary, owner and blocking_on only: the typed blockers the poller
    watches (#206) and the human's recorded answers (#212) stay, and the result validates."""
    reg = root / "features" / f"{INIT}.md"
    reg.write_text(REGISTRY.replace('  updated: "2026-12-19"', (
        "  blocked_by:\n"
        "  - ref: acme/api#41\n"
        "    kind: pr\n"
        "    until: merged\n"
        "  needs_human_answered:\n"
        "  - id: nh-1\n"
        "    what: \"Pick the rollout window\"\n"
        "    level: call\n"
        "    since: \"2026-12-18T10:00:00Z\"\n"
        "    answer:\n"
        "      text: \"Tuesday morning, before the lunch rush.\"\n"
        "      at: \"2026-12-18T11:00:00Z\"\n"
        "      via: chat\n"
        "  updated: \"2026-12-19\"")))
    _git(root, "commit", "--quiet", "-am", "blockers and answers")
    assert _update(root, "--summary", "F02 waits on acme/api#41", "--owner", "human") == 0
    step = _fm(reg.read_text())["next_step"]
    assert step["summary"] == "F02 waits on acme/api#41"
    assert step["blocked_by"] == [{"ref": "acme/api#41", "kind": "pr", "until": "merged"}]
    assert step["needs_human_answered"][0]["answer"]["text"] == "Tuesday morning, before the lunch rush."
    assert step["needs_human"][0]["what"].startswith("Release acme/api 4.2")
