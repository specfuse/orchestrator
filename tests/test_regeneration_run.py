"""The PM runs a regeneration from the project's own command (#271)."""
from __future__ import annotations

from pathlib import Path

import yaml

from specfuse.orchestrator import cli, paths

REPO = Path(__file__).resolve().parent.parent
SKILL = REPO / "agents" / "pm" / "skills" / "regeneration-run" / "SKILL.md"
KEYS = {"version", "run_from", "commands", "all_target", "writes_into", "spec_error_patterns"}


def test_the_seed_parses_and_sets_nothing():
    data = yaml.safe_load(paths.substrate("templates", "generation.yml").read_text())
    assert set(data) == KEYS
    assert data["version"] == 1
    assert set(data["commands"]) == {"list", "preview", "run"}
    assert not any(data["commands"].values()), "seeded empty: the skill asks instead of guessing"
    assert data["writes_into"] == [] and data["spec_error_patterns"] == []


def test_init_seeds_it_and_upgrade_keeps_an_edited_one(tmp_path):
    assert cli.main(["init", str(tmp_path)]) == 0
    seeded = tmp_path / "project" / "generation.yml"
    assert seeded.is_file()
    seeded.write_text("version: 1\nrun_from: ../specs\n")
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    assert seeded.read_text() == "version: 1\nrun_from: ../specs\n"


def test_the_skill_reads_every_setting_and_names_the_steps():
    text = SKILL.read_text()
    for key in ("run_from", "commands.list", "commands.preview", "commands.run", "all_target",
                "writes_into", "spec_error_patterns", "generator.repo"):
        assert key in text, key
    for must in ("Always run `commands.preview`", "Ask the human before the real run",
                 "raise_spec_issue", "Symptoms only", "reconcile_overrides", "blocked_by",
                 "regen.pr", "only the groups the waiting\nfeatures name in `needs_regen`"):
        assert must in text, must


def test_the_skill_is_shipped_and_linked(tmp_path):
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    assert (tmp_path / "shared" / "skills" / "pm" / "regeneration-run" / "SKILL.md").is_file()
    role = (tmp_path / "shared" / "agents" / "pm" / "CLAUDE.md").read_text()
    assert "../../skills/pm/regeneration-run/SKILL.md" in role
    assert "regeneration-run" in (REPO / "docs" / "regeneration-gate.md").read_text()
