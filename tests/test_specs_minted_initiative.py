"""An initiative minted on the specs side: supported, and who writes the registry before planning (#277)."""
from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SKILL = (REPO / "agents/pm/skills/receive-handoff/SKILL.md").read_text()
ROLE = (REPO / "agents/pm/CLAUDE.md").read_text()


def test_the_skill_names_both_paths_and_the_owner_before_planning():
    assert "## Two ways an initiative is minted" in SKILL
    section = SKILL.split("## Two ways an initiative is minted", 1)[1].split("\n## ", 1)[0]
    for must in ("Minted on the specs side", "`drafting → validating → planning`", "specs agent",
                 "The PM does not write a registry it did not mint", "From `planning` on the PM owns it",
                 "never a reason to mint again", "specfuse pm transition"):
        assert must in section, must


def test_the_role_file_says_it_is_supported():
    assert "an initiative minted on the specs side (#277)" in ROLE
    assert "the PM writes nothing to it before `planning`" in ROLE
