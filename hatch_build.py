"""Hatch build hook: mirror shared/**, the role skills and the agent version markers into the package.

`shared/` is the single source of truth for rules, schemas, and templates; this
hook mirrors it into `specfuse/orchestrator/_substrate/` so the wheel ships a
self-contained substrate without a committed duplicate. It also bakes the agent
version markers (agents/<role>/version.md) into `_substrate/agent-versions.json`
so drivers resolve `source_version` from the installed package — not from a
vendored `agents/` copy in the consumer's state repo (adoption §5).

Each role's skills (`agents/<role>/skills/<skill>/`) are mirrored into
`_substrate/skills/<role>/<skill>/`, so `pm init` / `pm upgrade` provision them
into the orchestration repo's `shared/skills/`, pinned to the wheel (#171, #174).
`agents/` stays the single source; the mirror is never committed.

Each role file (`agents/<role>/CLAUDE.md`) is mirrored into
`_substrate/agents/<role>/CLAUDE.md`, so upgrade installs it as
`shared/agents/<role>/CLAUDE.md`: the file the QA dispatcher and every other
session started from the orchestration repo reads (#283). Its links to the
role's skills are rewritten to where those are installed (`shared/skills/<role>/`).
"""

import json
import re
import shutil
from pathlib import Path

try:
    from hatchling.builders.hooks.plugin.interface import BuildHookInterface
except ImportError:  # imported for its mirror functions by tests/conftest.py, without hatchling
    BuildHookInterface = object

_VERSION_LINE_RE = re.compile(r"^Current version: \*\*([^*]+)\*\*$", re.MULTILINE)


def mirror_role_skills(root: Path, dest: Path) -> list[str]:
    """Copy every agents/<role>/skills/ into dest/skills/<role>/; the roles copied."""
    roles = []
    for skills in sorted((root / "agents").glob("*/skills")):
        if not skills.is_dir():
            continue
        shutil.copytree(skills, dest / "skills" / skills.parent.name, dirs_exist_ok=True)
        roles.append(skills.parent.name)
    return roles


INSTALLED_NOTE = (
    "<!-- Installed by `specfuse pm upgrade` from specfuse-orchestrator; upgrade overwrites it. "
    "Source: agents/{role}/CLAUDE.md in the orchestrator repo. This role's skills are under "
    "shared/skills/{role}/. Project-specific notes go in project/, never here. -->\n\n"
)


def installed_role_file(text: str, role: str) -> str:
    """The role file as installed under shared/agents/<role>/: skill links point at shared/skills/<role>/."""
    text = text.replace("](skills/", f"](../../skills/{role}/")
    text = text.replace(f"/agents/{role}/skills/", f"/shared/skills/{role}/")
    return INSTALLED_NOTE.format(role=role) + text


def mirror_role_files(root: Path, dest: Path) -> list[str]:
    """Copy every agents/<role>/CLAUDE.md into dest/agents/<role>/CLAUDE.md; the roles copied."""
    roles = []
    for role_file in sorted((root / "agents").glob("*/CLAUDE.md")):
        role = role_file.parent.name
        out = dest / "agents" / role / "CLAUDE.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(installed_role_file(role_file.read_text(encoding="utf-8"), role), encoding="utf-8")
        roles.append(role)
    return roles


def _agent_versions(root: Path) -> dict[str, str]:
    """{role: version} parsed from every agents/<role>/version.md."""
    out: dict[str, str] = {}
    agents_dir = root / "agents"
    for vf in sorted(agents_dir.glob("*/version.md")):
        m = _VERSION_LINE_RE.search(vf.read_text(encoding="utf-8"))
        if m:
            out[vf.parent.name] = m.group(1)
    return out


class SubstrateBuildHook(BuildHookInterface):
    def initialize(self, version, build_data):
        root = Path(self.root)
        src = root / "shared"
        dest = root / "specfuse" / "orchestrator" / "_substrate"

        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest)
        if not mirror_role_skills(root, dest):
            raise RuntimeError(
                "role-skills mirror found no agents/<role>/skills/ — building from a "
                "tree without agents/ would ship an orchestrator with no PM procedures."
            )
        if not mirror_role_files(root, dest):
            raise RuntimeError(
                "role-file mirror found no agents/<role>/CLAUDE.md — the QA dispatcher "
                "would start sessions with no role file."
            )

        # Bake the agent version markers into the packaged substrate.
        versions = _agent_versions(root)
        if not versions:
            raise RuntimeError(
                "agent-versions bake found no agents/<role>/version.md markers — "
                "building from a tree without agents/ (sdist missing it?) would "
                "ship an empty map and break source_version resolution."
            )
        (dest / "agent-versions.json").write_text(
            json.dumps(versions, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        # `_substrate/` is gitignored (build artifact), so hatchling's default
        # VCS-aware file selection would otherwise drop it from the wheel.
        build_data.setdefault("artifacts", []).append(
            "specfuse/orchestrator/_substrate/**/*"
        )
