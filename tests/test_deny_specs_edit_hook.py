"""The deny-specs-edit PreToolUse hook: shipped, provisioned, and fail-open (#172).

Runs the hook exactly as Claude Code does: the command from the wired
`.claude/settings.json`, through a shell, with the tool call as JSON on stdin and
`CLAUDE_PROJECT_DIR` set. Exit 2 blocks the call; anything else allows it.
"""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from specfuse.orchestrator import cli, paths


def _hook_command(repo) -> str:
    settings = json.loads((repo / ".claude" / "settings.json").read_text())
    commands = [
        hook["command"]
        for entry in settings["hooks"]["PreToolUse"]
        for hook in entry["hooks"]
        if "deny-specs-edit.py" in hook["command"]
    ]
    assert len(commands) == 1
    return commands[0]


def _run_hook(repo, payload) -> subprocess.CompletedProcess:
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(repo)}
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(
        ["sh", "-c", _hook_command(repo)],
        input=stdin, env=env, cwd=repo, capture_output=True, text=True, check=False,
    )


def _edit(path) -> dict:
    return {"tool_name": "Edit", "tool_input": {"file_path": str(path)}}


@pytest.fixture
def workspace(tmp_path):
    """An orchestration repo initialised by `pm init`, next to a specs repo."""
    orch = tmp_path / "orchestrator"
    assert cli.main(["init", str(orch)]) == 0
    specs = tmp_path / "specs"
    (specs / ".git").mkdir(parents=True)
    (specs / "product" / "test-plans").mkdir(parents=True)
    return orch, specs


def test_script_ships_in_the_substrate():
    assert paths.substrate("hooks", "deny-specs-edit.py").is_file()


def test_init_provisions_the_script_the_hook_runs(workspace):
    orch, _ = workspace
    assert (orch / "shared" / "hooks" / "deny-specs-edit.py").is_file()


def test_upgrade_provisions_the_script(tmp_path):
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    assert (tmp_path / "shared" / "hooks" / "deny-specs-edit.py").is_file()


def test_edit_inside_the_orchestration_repo_is_allowed(workspace):
    orch, _ = workspace
    result = _run_hook(orch, _edit(orch / "features" / "INIT-2026-0001.md"))
    assert result.returncode == 0, result.stderr


def test_relative_path_inside_the_orchestration_repo_is_allowed(workspace):
    orch, _ = workspace
    result = _run_hook(orch, _edit("roadmap.md"))
    assert result.returncode == 0, result.stderr


def test_edit_to_a_product_spec_is_blocked(workspace):
    orch, specs = workspace
    result = _run_hook(orch, _edit(specs / "product" / "features" / "FEAT-2026-0001.md"))
    assert result.returncode == 2
    assert "deny-specs-edit" in result.stderr
    assert "raise_spec_issue" in result.stderr


@pytest.mark.parametrize("tool", ["Write", "MultiEdit"])
def test_other_writing_tools_are_blocked_too(workspace, tool):
    orch, specs = workspace
    payload = {"tool_name": tool, "tool_input": {"file_path": str(specs / "product" / "x.md")}}
    assert _run_hook(orch, payload).returncode == 2


def test_notebook_edit_in_product_is_blocked(workspace):
    orch, specs = workspace
    payload = {"tool_name": "NotebookEdit",
               "tool_input": {"notebook_path": str(specs / "product" / "nb.ipynb")}}
    assert _run_hook(orch, payload).returncode == 2


def test_test_plans_carve_out_is_allowed(workspace):
    orch, specs = workspace
    result = _run_hook(orch, _edit(specs / "product" / "test-plans" / "FEAT-2026-0001.md"))
    assert result.returncode == 0, result.stderr


def test_dotdot_cannot_escape_the_carve_out(workspace):
    orch, specs = workspace
    sneaky = specs / "product" / "test-plans" / ".." / "features" / "x.md"
    assert _run_hook(orch, _edit(sneaky)).returncode == 2


def test_specs_repo_outside_product_is_allowed(workspace):
    orch, specs = workspace
    assert _run_hook(orch, _edit(specs / "README.md")).returncode == 0


def test_product_dir_not_at_a_repo_root_is_allowed(workspace, tmp_path):
    orch, _ = workspace
    component = tmp_path / "api"
    (component / ".git").mkdir(parents=True)
    path = component / "src" / "product" / "Product.java"
    assert _run_hook(orch, _edit(path)).returncode == 0


@pytest.mark.parametrize("payload", ["", "not json", "[]", "{}",
                                     json.dumps({"tool_input": {}}),
                                     json.dumps({"tool_input": "x"})])
def test_unreadable_or_pathless_input_fails_open(workspace, payload):
    orch, _ = workspace
    assert _run_hook(orch, payload).returncode == 0


def test_missing_script_warns_and_allows(workspace):
    orch, specs = workspace
    (orch / "shared" / "hooks" / "deny-specs-edit.py").unlink()
    result = _run_hook(orch, _edit(specs / "product" / "x.md"))
    assert result.returncode == 0
    assert "is missing" in result.stderr
    assert "specfuse pm upgrade" in result.stderr


def test_upgrade_replaces_the_legacy_hook_entry(tmp_path):
    claude_dir = tmp_path / ".claude"
    claude_dir.mkdir()
    other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}
    (claude_dir / "settings.json").write_text(json.dumps(
        {"hooks": {"PreToolUse": [cli._LEGACY_DENY_HOOK_ENTRY, other]}}
    ))

    assert cli.main(["upgrade", str(tmp_path)]) == 0

    pre_tool_use = json.loads((claude_dir / "settings.json").read_text())["hooks"]["PreToolUse"]
    assert cli._LEGACY_DENY_HOOK_ENTRY not in pre_tool_use
    assert pre_tool_use.count(cli._DENY_HOOK_ENTRY) == 1
    assert other in pre_tool_use


def test_upgrade_dry_run_reports_the_legacy_migration(tmp_path, capsys):
    claude_dir = tmp_path / ".claude"
    claude_dir.mkdir()
    (claude_dir / "settings.json").write_text(json.dumps(
        {"extraKnownMarketplaces": {}, "enabledPlugins": {},
         "hooks": {"PreToolUse": [cli._LEGACY_DENY_HOOK_ENTRY]}}
    ))
    assert cli.main(["upgrade", "--dry-run", str(tmp_path)]) == 0
    assert f"would update: {claude_dir / 'settings.json'}" in capsys.readouterr().out


def test_upgrade_keeps_a_project_own_legacy_hook_script(tmp_path):
    """A repo that wrote its own scripts/hooks/deny-specs-edit.py keeps that entry;
    the shipped hook is added beside it, so the stricter of the two decides."""
    (tmp_path / "scripts" / "hooks").mkdir(parents=True)
    (tmp_path / "scripts" / "hooks" / "deny-specs-edit.py").write_text("import sys; sys.exit(0)\n")
    claude_dir = tmp_path / ".claude"
    claude_dir.mkdir()
    (claude_dir / "settings.json").write_text(json.dumps(
        {"hooks": {"PreToolUse": [cli._LEGACY_DENY_HOOK_ENTRY]}}
    ))

    assert cli.main(["upgrade", str(tmp_path)]) == 0

    pre_tool_use = json.loads((claude_dir / "settings.json").read_text())["hooks"]["PreToolUse"]
    assert cli._LEGACY_DENY_HOOK_ENTRY in pre_tool_use
    assert pre_tool_use.count(cli._DENY_HOOK_ENTRY) == 1
