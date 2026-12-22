"""Structure gate for `plugins/specfuse-orchestrator/`.

No `plugin-lint` tool exists for Claude Code plugins, so this file is the local
oracle for the plugin's manifest and layout.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_ROOT = REPO_ROOT / "plugins" / "specfuse-orchestrator"
MANIFEST_PATH = PLUGIN_ROOT / ".claude-plugin" / "plugin.json"
AGENTS_DIR = PLUGIN_ROOT / "agents"
ROLES_DIR = REPO_ROOT / "agents"

REQUIRED_KEYS = {"name", "version", "description", "author", "license"}
# specs is authoring-plane — it ships in the specfuse-authoring plugin, not here.
EXPECTED_AGENT_NAMES = {"pm", "component", "qa", "onboarding"}
REQUIRED_AGENT_FRONTMATTER_KEYS = {"name", "description"}
REQUIRED_SKILL_FRONTMATTER_KEYS = {"name", "description"}


def _load_manifest():
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _load_agent_frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path} has no frontmatter block"
    _, frontmatter_raw, _ = text.split("---\n", 2)
    return yaml.safe_load(frontmatter_raw)


def test_plugin_manifest_valid():
    manifest = _load_manifest()
    missing = REQUIRED_KEYS - manifest.keys()
    assert not missing, f"plugin.json missing required keys: {missing}"
    assert manifest["name"] == "specfuse-orchestrator"


def test_agents_present():
    assert AGENTS_DIR.is_dir()
    agent_files = sorted(AGENTS_DIR.glob("*.md"))
    assert len(agent_files) == len(EXPECTED_AGENT_NAMES), f"expected {len(EXPECTED_AGENT_NAMES)} agent files, found {len(agent_files)}"
    assert {f.stem for f in agent_files} == EXPECTED_AGENT_NAMES

    for path in agent_files:
        assert path.stat().st_size > 0, f"{path} is empty"
        frontmatter = _load_agent_frontmatter(path)
        missing = REQUIRED_AGENT_FRONTMATTER_KEYS - frontmatter.keys()
        assert not missing, f"{path} frontmatter missing required keys: {missing}"
        assert frontmatter["name"] == path.stem


def test_onboard_skill_present():
    skill_dir = PLUGIN_ROOT / "skills" / "onboard"
    assert skill_dir.is_dir()
    skill_path = skill_dir / "SKILL.md"
    assert skill_path.is_file()
    assert skill_path.stat().st_size > 0, f"{skill_path} is empty"

    frontmatter = _load_agent_frontmatter(skill_path)
    missing = REQUIRED_SKILL_FRONTMATTER_KEYS - frontmatter.keys()
    assert not missing, f"{skill_path} frontmatter missing required keys: {missing}"
    assert frontmatter["name"] == "onboard"


# "Flattened from `agents/pm/CLAUDE.md` (role config v1.7.2, ...)"; a plugin skill
# converted from a role carries the same pair, possibly wrapped across lines.
_FLATTENED_FROM = re.compile(
    r"`agents/(?P<role>[a-z-]+)/CLAUDE\.md`[^)]*?role\s+config\s+v(?P<version>\d+\.\d+\.\d+)"
)
_CURRENT_VERSION = re.compile(r"^Current version: \*\*(\d+\.\d+\.\d+)\*\*", re.MULTILINE)


def _role_version(role: str) -> str:
    version_md = ROLES_DIR / role / "version.md"
    match = _CURRENT_VERSION.search(version_md.read_text(encoding="utf-8"))
    assert match, f"{version_md} has no 'Current version: **X.Y.Z**' line"
    return match.group(1)


def test_flattened_role_versions_match_roles():
    """Every plugin file flattened from a role names that role's current version.

    A role bump that changes behaviour must reach the plugin, which ships the
    role to Claude Code users; without this gate the plugin silently lags.
    """
    agent_files = {path.stem for path in AGENTS_DIR.glob("*.md")}
    headed = set()
    for path in sorted(PLUGIN_ROOT.rglob("*.md")):
        for match in _FLATTENED_FROM.finditer(path.read_text(encoding="utf-8")):
            role, flattened = match.group("role"), match.group("version")
            if path.parent == AGENTS_DIR:
                assert role == path.stem, f"{path} is flattened from agents/{role}/, not agents/{path.stem}/"
                headed.add(role)
            current = _role_version(role)
            assert flattened == current, (
                f"{path.relative_to(REPO_ROOT)} is flattened from role config v{flattened}, but "
                f"agents/{role}/version.md is at v{current}. Re-flatten the role's changes since "
                f"v{flattened} (see its changelog) into the plugin agent file, then bump its header "
                f"to v{current}."
            )
    assert headed == agent_files, f"plugin agents without a 'role config vX.Y.Z' header: {sorted(agent_files - headed)}"
