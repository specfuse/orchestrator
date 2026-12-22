"""The role skills ship with the wheel and reach the orchestration repo (#171, #174).

`agents/<role>/skills/` is the source; the build mirrors it into the substrate as
`skills/<role>/`, and `pm upgrade` (like `pm init`) provisions the substrate into
`shared/`. The plugin carries `receive-handoff` as an invocable skill.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from specfuse.orchestrator import cli, paths

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_SKILLS = sorted(
    p.relative_to(REPO_ROOT / "agents")
    for p in (REPO_ROOT / "agents").glob("*/skills/*/SKILL.md")
)


def _substrate_rel(source_rel: Path) -> tuple[str, ...]:
    role, _skills, skill, name = source_rel.parts
    return ("skills", role, skill, name)


def test_there_are_role_skills_to_ship():
    roles = {p.parts[0] for p in SOURCE_SKILLS}
    assert {"pm", "component", "qa", "onboarding"} <= roles
    assert Path("pm/skills/receive-handoff/SKILL.md") in SOURCE_SKILLS


@pytest.mark.parametrize("source_rel", SOURCE_SKILLS, ids=str)
def test_every_role_skill_is_in_the_substrate(source_rel):
    shipped = paths.substrate(*_substrate_rel(source_rel))
    assert shipped.read_bytes() == (REPO_ROOT / "agents" / source_rel).read_bytes()


def test_upgrade_provisions_receive_handoff(tmp_path):
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    skill = tmp_path / "shared" / "skills" / "pm" / "receive-handoff" / "SKILL.md"
    assert "receive-handoff" in skill.read_text()
    assert (tmp_path / "shared" / "skills" / "README.md").is_file()


def test_skills_mount_is_not_left_empty(tmp_path):
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    entries = {p.name for p in (tmp_path / "shared" / "skills").iterdir()}
    assert entries - {".gitkeep", "README.md"}, "shared/skills/ provisioned with nothing in it"


def test_relative_links_to_shared_resolve_from_the_mount(tmp_path):
    """agents/<role>/skills/<x>/ and shared/skills/<role>/<x>/ sit at the same depth,
    so a skill's `../../../../shared/...` links resolve in the orchestration repo too."""
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    skill = tmp_path / "shared" / "skills" / "pm" / "receive-handoff" / "SKILL.md"
    for target in ("../../../../shared/rules/verify-before-report.md",
                   "../../../../shared/schemas/events/initiative_created.schema.json"):
        assert target in skill.read_text()
        assert (skill.parent / target).resolve().is_file(), target


def test_plugin_ships_receive_handoff_skill():
    path = REPO_ROOT / "plugins" / "specfuse-orchestrator" / "skills" / "receive-handoff" / "SKILL.md"
    text = path.read_text(encoding="utf-8")
    _, frontmatter, body = text.split("---\n", 2)
    meta = yaml.safe_load(frontmatter)
    assert meta["name"] == "receive-handoff"
    assert meta["description"]
    assert "shared/skills/pm/receive-handoff/SKILL.md" in body
    assert "specfuse pm upgrade" in body


def test_plugin_pm_agent_points_at_the_procedures():
    text = (REPO_ROOT / "plugins" / "specfuse-orchestrator" / "agents" / "pm.md").read_text()
    for skill in sorted({p.parts[2] for p in SOURCE_SKILLS if p.parts[0] == "pm"}):
        assert f"`{skill}`" in text, f"agents/pm.md does not name the {skill} procedure"
    assert "shared/skills/pm/" in text


def test_wheel_ships_the_role_skills(installed_wheel):
    result = subprocess.run(
        [str(installed_wheel / "bin" / "python"), "-c",
         "import sys; from specfuse.orchestrator.paths import substrate; "
         "sys.exit(0 if substrate('skills', 'pm', 'receive-handoff', 'SKILL.md').is_file() else 1)"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
