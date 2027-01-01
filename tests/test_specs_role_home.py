"""The specs role ships in the specfuse-authoring plugin, not from this package (#318).

The orchestrator removed its copy in #62/#64 (docs/decision-authoring-execution-boundary.md).
What was left behind:

- the packaged ownership fragment still listed `specs-agent-config`, so installing into a specs
  repo looked for `agents/specs/` and logged a missing source;
- `specfuse pm upgrade` said nothing about a local `agents/<role>/` copy, so a project that
  forked the roles before the canonical files existed kept running its own copy.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from specfuse.orchestrator import cli, init, ownership_fragment


def _entries() -> list[dict]:
    return yaml.safe_load(Path(ownership_fragment()).read_text(encoding="utf-8"))["entries"]


def test_fragment_no_longer_ships_the_specs_role():
    paths = [e["canonical_source"].get("path", "") for e in _entries()]
    assert not [p for p in paths if p.startswith("agents/specs")]
    installs = [i["path"] for e in _entries() for i in e.get("install") or []]
    assert ".specfuse/agents/specs/" not in installs


def test_every_installed_entry_has_a_source():
    for entry in _entries():
        if entry.get("install") and entry["upgrader"] != "manual":
            assert init._resolve_source(entry["canonical_source"]).exists(), entry["id"]


def _seed(tmp_path: Path, role: str) -> Path:
    role_dir = tmp_path / "agents" / role
    role_dir.mkdir(parents=True)
    (role_dir / "CLAUDE.md").write_text("# local copy\n", encoding="utf-8")
    return role_dir


def test_upgrade_points_a_local_specs_copy_at_the_authoring_plugin(tmp_path, capsys):
    role_dir = _seed(tmp_path, "specs")
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    err = capsys.readouterr().err
    assert "agents/specs/" in err
    assert "specfuse-authoring" in err
    assert (role_dir / "CLAUDE.md").read_text(encoding="utf-8") == "# local copy\n", "never deleted"
    assert not (tmp_path / "shared" / "agents" / "specs").exists()


def test_upgrade_points_a_local_pm_copy_at_the_installed_one(tmp_path, capsys):
    _seed(tmp_path, "pm")
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    err = capsys.readouterr().err
    assert "agents/pm/" in err
    assert "shared/agents/pm/" in err
    assert "project/role-notes.md" in err


def test_dry_run_gives_the_same_notice(tmp_path, capsys):
    _seed(tmp_path, "specs")
    assert cli.main(["upgrade", "--dry-run", str(tmp_path)]) == 0
    assert "specfuse-authoring" in capsys.readouterr().err


def test_no_local_copy_no_notice(tmp_path, capsys):
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    err = capsys.readouterr().err
    assert "agents/" not in err.replace("shared/agents/", "")
