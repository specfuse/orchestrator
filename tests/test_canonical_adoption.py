"""What a project needs from the canonical files to stop running its own copies (#278, #280, #283, #285).

- #283: upgrade installs every role file as `shared/agents/<role>/CLAUDE.md`, with its skill
  links pointing at `shared/skills/<role>/`, and the QA dispatcher reads that copy.
- #285: an initiative registry is a file named exactly `INIT-YYYY-NNNN.md`; a sidecar beside it
  is not one, for `pm limits` or any other reader.
- #278: the skills and role files name `specfuse pm qa plan check`, the form every install has.
- #280: the QA branch patterns accept an initiative feature's ID.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from specfuse.orchestrator import cli, ids, limits, paths, qa_dispatcher, status

REPO_ROOT = Path(__file__).resolve().parent.parent
ROLES = sorted(p.parent.name for p in (REPO_ROOT / "agents").glob("*/CLAUDE.md"))
LINK_RE = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")


# --------------------------------------------------------------------------- #
# #283: the role files are installed
# --------------------------------------------------------------------------- #


def test_every_role_has_a_role_file():
    assert {"pm", "qa", "component", "onboarding"} <= set(ROLES)


@pytest.mark.parametrize("role", ROLES)
def test_upgrade_installs_the_role_file(tmp_path, role):
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    installed = tmp_path / "shared" / "agents" / role / "CLAUDE.md"
    text = installed.read_text(encoding="utf-8")
    assert text.startswith("<!-- Installed by `specfuse pm upgrade`")
    source = (REPO_ROOT / "agents" / role / "CLAUDE.md").read_text(encoding="utf-8")
    assert source.splitlines()[0] in text, "the installed copy carries the source's content"
    assert "](skills/" not in text, "a skill link still points beside the role file"


@pytest.mark.parametrize("role", ROLES)
def test_installed_skill_links_resolve(tmp_path, role):
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    installed = tmp_path / "shared" / "agents" / role / "CLAUDE.md"
    targets = [t for t in LINK_RE.findall(installed.read_text(encoding="utf-8"))
               if "/skills/" in t and not t.startswith(("http", "/"))]
    assert targets, f"the {role} role file links no skill"
    for target in targets:
        assert (installed.parent / target).resolve().exists(), target


def test_the_source_role_file_is_unchanged_in_the_repo():
    """The rewrite happens in the mirror only: in this repo the links still sit beside the file."""
    assert "](skills/qa-authoring/SKILL.md)" in (REPO_ROOT / "agents/qa/CLAUDE.md").read_text()


def test_dispatcher_reads_the_installed_role_file(tmp_path):
    role = tmp_path / qa_dispatcher.QA_CLAUDE
    role.parent.mkdir(parents=True)
    role.write_text("role\n")
    assert qa_dispatcher.role_paths(tmp_path) == ("shared/agents/qa/CLAUDE.md", "shared/skills/qa")


def test_dispatcher_falls_back_to_the_packaged_role_file(tmp_path):
    role_file, skills = qa_dispatcher.role_paths(tmp_path)
    assert Path(role_file).is_file()
    assert Path(role_file) == paths.substrate("agents", "qa", "CLAUDE.md")
    assert (Path(skills) / "qa-authoring" / "SKILL.md").is_file()


def test_dispatch_prompt_names_no_path_only_this_repo_has(tmp_path, monkeypatch):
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
    prompt = seen["prompt"]
    assert "agents/qa/skills" not in prompt
    assert "specs-sample" not in prompt
    assert "/CLAUDE.md" in prompt and "qa-authoring" in prompt


# --------------------------------------------------------------------------- #
# #285: sidecars are not registries
# --------------------------------------------------------------------------- #

SIDECARS = ("plan", "readiness", "curation", "issues-dryrun")


def _features(tmp_path: Path) -> Path:
    features = tmp_path / "features"
    features.mkdir()
    (tmp_path / "project").mkdir()
    for init in ("INIT-2026-0040", "INIT-2026-0041"):
        (features / f"{init}.md").write_text(f"---\ncorrelation_id: {init}\nstate: planning\n---\n")
        for suffix in SIDECARS:
            (features / f"{init}-{suffix}.md").write_text("# sidecar\n")
    return features


def test_registry_paths_skip_sidecars(tmp_path):
    found = ids.registry_paths(_features(tmp_path))
    assert [p.name for p in found] == ["INIT-2026-0040.md", "INIT-2026-0041.md"]


def test_registry_paths_of_a_missing_folder(tmp_path):
    assert ids.registry_paths(tmp_path / "features") == []


def test_status_lists_the_same_registries(tmp_path):
    _features(tmp_path)
    assert status.registries(tmp_path) == ids.registry_paths(tmp_path / "features")


def test_pm_limits_lists_only_initiatives(tmp_path, capsys):
    _features(tmp_path)
    assert limits.main(["limits", "--json", "--state-root", str(tmp_path)]) == 0
    shown = json.loads(capsys.readouterr().out)
    rows = shown if isinstance(shown, list) else shown.get("initiatives", shown)
    names = sorted(r["initiative"] for r in rows) if isinstance(rows, list) else sorted(rows)
    assert names == ["INIT-2026-0040", "INIT-2026-0041"]


# --------------------------------------------------------------------------- #
# #278, #280: the QA wording
# --------------------------------------------------------------------------- #

QA_SURFACES = [
    REPO_ROOT / "agents/qa/CLAUDE.md",
    REPO_ROOT / "agents/qa/skills/qa-authoring/SKILL.md",
    REPO_ROOT / "plugins/specfuse-orchestrator/agents/qa.md",
    REPO_ROOT / "docs/operator-pipeline-reference.md",
]


@pytest.mark.parametrize("path", QA_SURFACES, ids=lambda p: p.name)
def test_plan_check_is_named_in_the_form_every_install_has(path):
    text = path.read_text(encoding="utf-8")
    assert "specfuse pm qa plan check" in text
    bare = [line for line in text.splitlines()
            if re.search(r"`specfuse qa plan check(?! \.\.\.` is the same command)", line)]
    assert not bare, bare


@pytest.mark.parametrize("skill,cid", [("qa-authoring", "INIT-2026-0040-F03"),
                                       ("qa-curation", "INIT-2026-0040-F05"),
                                       ("qa-authoring", "FEAT-2026-0006-T02")])
def test_branch_pattern_accepts_initiative_features(skill, cid):
    text = (REPO_ROOT / f"agents/qa/skills/{skill}/SKILL.md").read_text(encoding="utf-8")
    pattern = re.search(rf"`(\^{skill}/[^`]+\$)`", text).group(1)
    assert re.fullmatch(pattern, f"{skill}/{cid}")
