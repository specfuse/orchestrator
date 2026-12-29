"""project/role-notes.md: the supported place for project facts, not procedures (#276)."""
from __future__ import annotations

from pathlib import Path

import pytest

from specfuse.orchestrator import cli, qa_dispatcher, role_notes

REPO = Path(__file__).resolve().parent.parent
SEED = (REPO / "shared" / "templates" / "role-notes.md").read_text()


def test_the_seed_is_clean_and_has_every_section():
    assert role_notes.check(SEED) == []
    assert set(role_notes.sections(SEED)) == {role_notes.ALL, *role_notes.ROLES}


def test_facts_pass():
    text = SEED.replace("## pm\n", "## pm\n\n- acme/app has no merge watcher: close its PRs by hand.\n")
    assert role_notes.check(text) == []
    assert "acme/app has no merge watcher" in role_notes.for_role(text, "pm")
    assert "acme/app" not in role_notes.for_role(text, "qa")


def test_all_roles_comes_first():
    text = SEED.replace("## All roles\n", "## All roles\n\n- Goals live in docs/goals/.\n").replace(
        "## qa\n", "## qa\n\n- Plans for the app live in app/test-plans/.\n")
    shown = role_notes.for_role(text, "qa")
    assert shown.index("Goals live") < shown.index("Plans for the app")


@pytest.mark.parametrize("bad,why", [
    ("### Step 1 — run the generator\n", "Step"),
    ("".join(f"{i}. do thing {i}\n" for i in range(1, 7)), "numbered list"),
])
def test_procedures_are_refused(bad, why):
    text = SEED.replace("## pm\n", "## pm\n\n" + bad)
    findings = role_notes.check(text)
    assert findings and why in findings[0]


def test_five_numbered_items_are_fine():
    text = SEED.replace("## pm\n", "## pm\n\n" + "".join(f"{i}. repo {i}\n" for i in range(1, 6)))
    assert role_notes.check(text) == []


def test_an_unknown_section_is_refused():
    findings = role_notes.check(SEED + "\n## PM\n\n- typo\n")
    assert any("`## PM` is no role" in f for f in findings)


def test_a_long_file_is_refused():
    findings = role_notes.check(SEED + "\n".join(f"- fact {i}" for i in range(250)))
    assert any("lines" in f for f in findings)


def test_the_seed_comment_mentioning_step_is_not_a_finding():
    assert role_notes.check("<!--\n## Step 1 in a comment\n-->\n## pm\n") == []


def test_cli_check_and_show(tmp_path, capsys):
    assert cli.main(["init", str(tmp_path)]) == 0
    notes = tmp_path / "project" / "role-notes.md"
    assert notes.read_text() == SEED
    assert cli.main(["notes", "check", "--state-root", str(tmp_path)]) == 0
    notes.write_text(SEED.replace("## pm\n", "## pm\n\n## Step 2\n"))
    assert cli.main(["notes", "check", "--state-root", str(tmp_path)]) == 1
    notes.write_text(SEED.replace("## qa\n", "## qa\n\n- Seeded users are in fixtures/users.json.\n"))
    capsys.readouterr()
    assert cli.main(["notes", "show", "--role", "qa", "--state-root", str(tmp_path)]) == 0
    assert "fixtures/users.json" in capsys.readouterr().out


def test_no_notes_file_is_fine(tmp_path, capsys):
    (tmp_path / "project").mkdir()
    (tmp_path / "features").mkdir()
    assert role_notes.main(["check", "--state-root", str(tmp_path)]) == 0
    assert "no project/role-notes.md" in capsys.readouterr().out


@pytest.mark.parametrize("role", role_notes.ROLES)
def test_every_role_file_points_at_the_notes(role):
    assert f"`## {role}` section" in (REPO / "agents" / role / "CLAUDE.md").read_text()
    assert "project/role-notes.md" in (REPO / "plugins/specfuse-orchestrator/agents" / f"{role}.md").read_text()


def test_upgrade_keeps_the_notes(tmp_path):
    assert cli.main(["init", str(tmp_path)]) == 0
    notes = tmp_path / "project" / "role-notes.md"
    notes.write_text("## pm\n\n- mine\n")
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    assert notes.read_text() == "## pm\n\n- mine\n"


def test_qa_sessions_are_told_to_read_their_notes(tmp_path, monkeypatch):
    seen = {}

    def run(cmd, **kw):
        if cmd[0] == "claude":
            seen["prompt"] = cmd[2]

        class P:
            returncode = 0
        return P()
    monkeypatch.setattr(qa_dispatcher.subprocess, "run", run)
    monkeypatch.setattr(qa_dispatcher.paths, "state_root", lambda *a: tmp_path)
    monkeypatch.setattr(qa_dispatcher, "amending_note", lambda *a: "")
    qa_dispatcher._dispatch({"title": "x"}, "acme/api", 7, "INIT-2026-0040/F03")
    assert "project/role-notes.md" in seen["prompt"] and "## qa" in seen["prompt"]
