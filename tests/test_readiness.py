"""`specfuse pm readiness`: delivery readiness before an initiative is picked or planned (#213)."""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from specfuse.orchestrator import cli, drift, handoff, readiness

DOC = Path(__file__).resolve().parent.parent / "docs" / "readiness.md"


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def _repo(path, files, origin=None):
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.invalid")
    _git(path, "config", "user.name", "t")
    _git(path, "config", "commit.gpgsign", "false")
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text)
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "init")
    if origin:
        _git(path, "remote", "add", "origin", f"git@github.com:{origin}.git")
    return path


def _stamp(group, version="0.31.0", commit="a" * 40):
    return json.dumps({"generatorVersion": version, "group": group, "specsCommit": commit})


ROADMAP_QUIET = """# Roadmap

| Feature ID | Title | Status | Folder | Detail |
|---|---|---|---|---|
| FEAT-2026-0001 | Old work | done | — | — |
| FEAT-2026-0002 | Next work | planned | — | — |
"""

CHANGELOG_QUIET = """# Changelog

## [Unreleased]

### Added

- A new Flutter widget template.

## [0.31.0] - 2026-12-01

### Known issues

- Flutter golden tests flake on CI.

### Breaking

- Python clients drop 3.9.

## [0.30.0] - 2026-11-01

### Breaking

- MCP everything changed long ago.
"""


class FakeGitHub:
    """Stands in for readiness.GitHub: canned answers, a record of what was asked."""

    def __init__(self, issues=None, prs=None, files=None, release=None, fail=()):
        self._issues = issues or {}   # (slug, label|search) -> [issue]
        self._prs = prs or {}         # slug -> [pr]
        self._files = files or {}     # (slug, path) -> text
        self._release = release       # slug -> {"tag", "url"}
        self.fail = set(fail)         # method names that raise
        self.asked = []

    def _check(self, name):
        self.asked.append(name)
        if name in self.fail:
            raise drift.GhError("HTTP 502")

    def issues(self, slug, *, label=None, search=None):
        self._check("issues")
        return list(self._issues.get((slug, label or search), []))

    def latest_release(self, slug):
        self._check("latest_release")
        return (self._release or {}).get(slug)

    def file(self, slug, path, ref=None):
        self._check("file")
        if (slug, path) not in self._files:
            raise drift.GhError("HTTP 404")
        return self._files[(slug, path)]

    def open_prs(self, slug):
        self._check("open_prs")
        return list(self._prs.get(slug, []))


def _issue(n, title, *labels, slug="acme/generator"):
    return {"number": n, "title": title, "url": f"https://github.com/{slug}/issues/{n}",
            "labels": [{"name": lb} for lb in labels]}


def _config(**over):
    cfg = {
        "generator": {"repo": "acme/generator", "changelog": "CHANGELOG.md", "path": "../generator"},
        "areas": {"mcp": {"labels": ["area:mcp"], "keywords": ["MCP"]},
                  "flutter": {"labels": ["language:flutter"], "keywords": ["Flutter"]}},
        "component_repos": [{"github": "acme/backend", "path": "../backend"}],
        "blocking_label": "blocked",
        "specs": {"path": "../specs"},
    }
    cfg.update(over)
    return cfg


@pytest.fixture
def world(tmp_path, monkeypatch):
    """An orchestration repo with a filled-in readiness.yml and contract, a component repo
    pinned at 0.31.0 with a quiet roadmap, a generator clone whose changelog is quiet for
    `mcp`, and a specs repo."""
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    (root / "features").mkdir(parents=True)
    (root / "project").mkdir()
    (root / "project" / "readiness.yml").write_text(yaml.safe_dump(_config()))
    (root / "project" / "specs-handoff-contract.md").write_text(
        "| Parameter | Value |\n|---|---|\n| Specs repo | `acme/specs` |\n"
        "| Default branch of the specs repo | `main` |\n")
    _repo(tmp_path / "backend", {"Api/gen-src/specfuse-stamp.API.json": _stamp("API"),
                                 ".specfuse/roadmap.md": ROADMAP_QUIET}, origin="acme/backend")
    (tmp_path / "generator").mkdir()
    (tmp_path / "generator" / "CHANGELOG.md").write_text(CHANGELOG_QUIET)
    _repo(tmp_path / "specs", {"api/docs/handoffs/FEAT-2026-0007.md": "# manifest\n"},
          origin="acme/specs")
    return root


def _quiet_gh(**kw):
    kw.setdefault("release", {"acme/generator": {"tag": "v0.31.0", "url": "https://rel/0.31.0"}})
    return FakeGitHub(**kw)


def _registry(root, init, *, state="planning", repos=("acme/backend",), graph=(),
              next_step=None, specs_source=None, body=""):
    fm = {"correlation_id": init, "state": state, "involved_repos": list(repos),
          "autonomy_default": "review", "feature_graph": list(graph)}
    if next_step is not None:
        fm["next_step"] = next_step
    if specs_source:
        fm["specs_source"] = specs_source
        fm["specs_authored_by"] = "FEAT-2026-0007"
    (root / "features" / f"{init}.md").write_text(
        "---\n" + yaml.safe_dump(fm, sort_keys=False) + "---\n# " + init + "\n" + body)


TODAY = dt.date(2026, 12, 20)


def _ctx(root, *, stage="pick", initiative=None, areas=("mcp",), gh=None, **kw):
    kw.setdefault("today", TODAY)
    return readiness.make_context(root, stage=stage, initiative=initiative,
                                  area_names=list(areas), github=gh, **kw)


def _dim(report, key):
    return next(d for d in report["dimensions"] if d["key"] == key)


def _texts(dim):
    return "\n".join(e["text"] for e in dim["evidence"])


# --------------------------------------------------------------------------- #
# the all-clear
# --------------------------------------------------------------------------- #


def test_everything_quiet_is_go(world):
    report = readiness.build(_ctx(world, gh=_quiet_gh()))
    ratings = {d["key"]: d["rating"] for d in report["dimensions"]}
    assert ratings == {"toolchain": "green", "concurrent": "green", "blockers": "green",
                       "resources": "not-assessed", "human_load": "not-assessed",
                       "spec": "green"}
    assert report["recommendation"] == {"decision": "go", "risks": [], "wait_for": []}


def test_exit_codes(world, capsys):
    argv = ["readiness", "--stage", "pick", "--state-root", str(world), "--area", "mcp"]
    assert readiness.main(argv[1:] + ["--github"], github=_quiet_gh()) == 0
    assert "recommendation: go" in capsys.readouterr().out
    # offline: the GitHub checks are not assessed, which is a risk to accept, never green
    assert cli.main(argv) == 1
    out = capsys.readouterr().out
    assert "recommendation: go-with-risks" in out and "pass --github" in out
    assert cli.main(["readiness", "--stage", "plan", "--state-root", str(world)]) == 2
    assert "--stage plan needs --initiative" in capsys.readouterr().err
    assert cli.main(["readiness", "--stage", "pick", "--state-root", str(world),
                     "--initiative", "INIT-2026-0099"]) == 2
    with pytest.raises(SystemExit) as exc:  # argparse's own usage error
        cli.main(["readiness", "--stage", "soon", "--state-root", str(world)])
    assert exc.value.code == 2


# --------------------------------------------------------------------------- #
# a. toolchain
# --------------------------------------------------------------------------- #


def test_open_generator_issues_in_the_area_are_amber(world):
    gh = _quiet_gh(issues={
        ("acme/generator", "area:mcp"): [_issue(4025, "operations toolset does not compile",
                                                "area:mcp", "language:csharp")],
        ("acme/generator", "MCP in:title"): [_issue(4025, "operations toolset does not compile"),
                                             _issue(4037, "MCP prompts gap")],
    })
    report = readiness.build(_ctx(world, gh=gh))
    tool = _dim(report, "toolchain")
    assert tool["rating"] == "amber"
    assert "acme/generator#4025" in _texts(tool) and "acme/generator#4037" in _texts(tool)
    assert _texts(tool).count("#4025") == 1  # label and keyword hits are merged
    assert any(e["url"] == "https://github.com/acme/generator/issues/4037" for e in tool["evidence"])
    assert report["recommendation"]["decision"] == "go-with-risks"
    assert "open generator issues in mcp" in report["recommendation"]["risks"]


def test_a_high_severity_bug_in_the_area_is_red(world):
    gh = _quiet_gh(issues={("acme/generator", "area:mcp"): [
        _issue(4038, "tools crash on start", "area:mcp", "severity:high", "bug")]})
    report = readiness.build(_ctx(world, gh=gh))
    assert _dim(report, "toolchain")["rating"] == "red"
    rec = report["recommendation"]
    assert rec["decision"] == "wait"
    assert any("acme/generator#4038" in w for w in rec["wait_for"])


def test_an_unreleased_breaking_change_in_the_area_is_red(world, tmp_path):
    (tmp_path / "generator" / "CHANGELOG.md").write_text(CHANGELOG_QUIET.replace(
        "### Added\n\n- A new Flutter widget template.",
        "### Breaking\n\n- MCP tool trust: every tool now needs an explicit\n  trust level."))
    report = readiness.build(_ctx(world, gh=_quiet_gh()))
    tool = _dim(report, "toolchain")
    assert tool["rating"] == "red"
    assert "unreleased breaking change: MCP tool trust: every tool now needs an explicit trust level." \
        in _texts(tool)
    assert report["recommendation"]["decision"] == "wait"
    # another area is not touched by it
    other = readiness.build(_ctx(world, areas=("flutter",), gh=_quiet_gh()))
    assert _dim(other, "toolchain")["rating"] == "amber"  # flutter's own known issue


def test_a_known_issue_announcing_a_breaking_change_is_red(world, tmp_path):
    (tmp_path / "generator" / "CHANGELOG.md").write_text(CHANGELOG_QUIET.replace(
        "- Flutter golden tests flake on CI.",
        "- Gate 3 of the MCP trust feature, a breaking change, is planned for 0.32.0."))
    tool = _dim(readiness.build(_ctx(world, gh=_quiet_gh())), "toolchain")
    assert tool["rating"] == "red"
    assert "0.31.0 known issue announces a breaking change" in _texts(tool)


def test_a_newest_release_breaking_the_area_is_red_only_when_the_pin_is_behind(world, tmp_path):
    (tmp_path / "generator" / "CHANGELOG.md").write_text(CHANGELOG_QUIET.replace(
        "## [0.31.0]", "## [0.32.0]").replace("- Python clients drop 3.9.",
                                              "- MCP hosts need .NET 9."))
    gh = _quiet_gh(release={"acme/generator": {"tag": "v0.32.0", "url": "https://rel/0.32.0"}})
    tool = _dim(readiness.build(_ctx(world, gh=gh)), "toolchain")
    assert tool["rating"] == "red"
    assert "0.32.0 breaks it and the pin 0.31.0 is behind" in _texts(tool)
    assert "acme/backend: pin 0.31.0 is behind the latest generator release v0.32.0" in _texts(tool)


def test_a_newer_minor_is_amber(world):
    gh = _quiet_gh(release={"acme/generator": {"tag": "v0.32.1", "url": "https://rel/0.32.1"}})
    tool = _dim(readiness.build(_ctx(world, gh=gh)), "toolchain")
    assert tool["rating"] == "amber"
    assert "acme/backend: the generator pin 0.31.0 is behind the latest minor v0.32.1" in tool["risks"]
    # a newer patch is not
    gh = _quiet_gh(release={"acme/generator": {"tag": "v0.31.4", "url": None}})
    assert _dim(readiness.build(_ctx(world, gh=gh)), "toolchain")["rating"] == "green"


def test_toolchain_offline_or_failing_gh_is_never_green(world):
    tool = _dim(readiness.build(_ctx(world)), "toolchain")
    assert tool["rating"] == "not-assessed"
    assert any("open generator issues not checked (pass --github)" in g for g in tool["gaps"])
    tool = _dim(readiness.build(_ctx(world, gh=_quiet_gh(fail={"issues"}))), "toolchain")
    assert tool["rating"] == "not-assessed"
    assert any("HTTP 502" in g for g in tool["gaps"])


def test_toolchain_reads_the_changelog_through_github_without_a_clone(world):
    cfg = _config()
    cfg["generator"]["path"] = ""
    (world / "project" / "readiness.yml").write_text(yaml.safe_dump(cfg))
    gh = _quiet_gh(files={("acme/generator", "CHANGELOG.md"): CHANGELOG_QUIET})
    tool = _dim(readiness.build(_ctx(world, gh=gh)), "toolchain")
    assert tool["rating"] == "green"
    assert "generator CHANGELOG read: newest release 0.31.0" in _texts(tool)
    offline = _dim(readiness.build(_ctx(world)), "toolchain")
    assert any("generator CHANGELOG not read" in g for g in offline["gaps"])


def test_without_an_area_the_toolchain_is_not_green(world):
    tool = _dim(readiness.build(_ctx(world, areas=(), gh=_quiet_gh())), "toolchain")
    assert tool["rating"] == "not-assessed"
    assert any("no area requested" in g for g in tool["gaps"])


def test_parse_changelog_reads_only_unreleased_and_the_newest_release():
    log = readiness.parse_changelog(CHANGELOG_QUIET)
    assert log.newest == "0.31.0"
    assert log.unreleased == {"added": ["A new Flutter widget template."]}
    assert log.newest_sections == {"known issues": ["Flutter golden tests flake on CI."],
                                   "breaking": ["Python clients drop 3.9."]}
    assert not any("long ago" in e for v in log.newest_sections.values() for e in v)


# --------------------------------------------------------------------------- #
# b. concurrent work
# --------------------------------------------------------------------------- #


def test_an_active_roadmap_feature_is_amber(world, tmp_path):
    backend = tmp_path / "backend"
    (backend / ".specfuse" / "roadmap.md").write_text(ROADMAP_QUIET + (
        "| FEAT-2026-0182 | Async application services | active | async | — |\n"))
    _git(backend, "commit", "-qam", "start")
    conc = _dim(readiness.build(_ctx(world, gh=_quiet_gh())), "concurrent")
    assert conc["rating"] == "amber"
    assert "acme/backend: FEAT-2026-0182 Async application services is active" in _texts(conc)


def test_the_roadmap_parser_is_tolerant():
    text = """intro

| Status | `ID` | **Title** |
|:--|:--|--|
| **Active** | `FEAT-1` | [Rewrite](#x) |
| planned | FEAT-2 | Later |
| broken row |

| Name | Value |
|---|---|
| a | b |
"""
    rows = readiness.parse_roadmap(text)
    assert rows[0] == {"id": "FEAT-1", "title": "Rewrite", "status": "active"}
    assert [r["status"] for r in rows] == ["active", "planned"]


def test_an_open_regeneration_pr_is_amber_with_its_branch_and_stamp(world):
    pr = {"number": 290, "title": "Regenerate on 0.32.0", "url": "https://github.com/acme/backend/pull/290",
          "headRefName": "regen/0.32.0", "headRefOid": "b" * 40,
          "files": [{"path": "Api/gen-src/specfuse-stamp.API.json"}, {"path": "README.md"}]}
    gh = _quiet_gh(prs={"acme/backend": [pr, {"number": 3, "files": [{"path": "x.md"}]}]},
                   files={("acme/backend", "Api/gen-src/specfuse-stamp.API.json"):
                          _stamp("API", "0.32.0", "c" * 40)})
    conc = _dim(readiness.build(_ctx(world, gh=gh)), "concurrent")
    assert conc["rating"] == "amber"
    text = _texts(conc)
    assert "acme/backend#290 (branch regen/0.32.0) regenerates 1 group(s) at specsCommit cccccccccccc by 0.32.0" in text
    assert "#3" not in text
    assert any(e["url"] == pr["url"] for e in conc["evidence"])


def test_another_initiative_on_the_same_repos_is_amber(world):
    _registry(world, "INIT-2026-0050", state="in_progress", repos=("acme/backend", "acme/app"),
              next_step={"summary": "x", "owner": "pm-agent", "updated": "2026-12-10"})
    _registry(world, "INIT-2026-0030", state="done", repos=("acme/backend",))
    _registry(world, "INIT-2026-0031", state="generating", repos=("acme/web",),
              next_step={"summary": "x", "owner": "pm-agent", "updated": "2026-12-10"})
    conc = _dim(readiness.build(_ctx(world, gh=_quiet_gh())), "concurrent")
    assert conc["rating"] == "amber"
    text = _texts(conc)
    assert "INIT-2026-0050 is in_progress on acme/backend" in text
    assert "INIT-2026-0030" not in text and "INIT-2026-0031" not in text


def test_concurrent_offline_is_not_green(world):
    conc = _dim(readiness.build(_ctx(world)), "concurrent")
    assert conc["rating"] == "not-assessed"
    assert "open regeneration PRs not checked (pass --github)" in conc["gaps"]


# --------------------------------------------------------------------------- #
# c. upstream blockers
# --------------------------------------------------------------------------- #


def test_blocking_issues_in_the_target_repos_are_amber(world):
    gh = _quiet_gh(issues={("acme/backend", "blocked"): [
        _issue(12, "Waiting on the bench", "blocked", slug="acme/backend")]})
    blk = _dim(readiness.build(_ctx(world, gh=gh)), "blockers")
    assert blk["rating"] == "amber"
    assert "acme/backend#12 (blocked): Waiting on the bench" in _texts(blk)


def test_the_blocking_label_is_configurable(world):
    (world / "project" / "readiness.yml").write_text(yaml.safe_dump(_config(blocking_label="on-hold")))
    gh = _quiet_gh(issues={("acme/backend", "on-hold"): [_issue(5, "x", slug="acme/backend")]})
    assert _dim(readiness.build(_ctx(world, gh=gh)), "blockers")["rating"] == "amber"


def test_registry_blocked_by_is_read_defensively(world):
    _registry(world, "INIT-2026-0040", next_step={
        "summary": "wait", "owner": "human", "updated": "2026-12-20",
        "blocked_by": ["acme/generator#4025",
                       {"kind": "release", "summary": "generator 0.32.0"},
                       {"issue": "acme/backend#9", "status": "resolved"},
                       None]})
    report = readiness.build(_ctx(world, initiative="INIT-2026-0040", gh=_quiet_gh()))
    blk = _dim(report, "blockers")
    assert blk["rating"] == "red"
    assert blk["wait_for"] == ["acme/generator#4025", "generator 0.32.0 (release)"]
    assert report["recommendation"]["decision"] == "wait"
    # a blocked_by that is not a list, or absent, does not break the check
    _registry(world, "INIT-2026-0041", next_step={"summary": "x", "owner": "human",
                                                  "updated": "2026-12-20", "blocked_by": "the bench"})
    blk = _dim(readiness.build(_ctx(world, initiative="INIT-2026-0041", gh=_quiet_gh())), "blockers")
    assert blk["wait_for"] == ["the bench"]


def test_blockers_offline_is_not_green(world):
    blk = _dim(readiness.build(_ctx(world)), "blockers")
    assert blk["rating"] == "not-assessed"


# --------------------------------------------------------------------------- #
# d. resources
# --------------------------------------------------------------------------- #


RESOURCES_YML = ("resources:\n  bench:\n    description: The functional-test bench.\n"
                 "    check: touch probed; echo someone\n"
                 "  e2e-users:\n    description: Standing test users.\n")


def _feature(fid, deps=(), resources=None):
    entry = {"id": fid, "type": "implementation", "depends_on": list(deps),
             "assigned_repo": "acme/backend"}
    if resources is not None:
        entry["resources"] = [{"name": n, "mode": m} for n, m in resources]
    return entry


def _resource_world(world, graph, *, resources_yml=RESOURCES_YML):
    if resources_yml is not None:
        (world / "project" / "resources.yml").write_text(resources_yml)
    _registry(world, "INIT-2026-0070", graph=graph)
    return _ctx(world, stage="plan", initiative="INIT-2026-0070", gh=_quiet_gh())


def _claim(world, feature, held):
    import os
    import socket

    folder = world / ".specfuse-run" / "claims"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (feature.replace("/", "-") + ".json")).write_text(json.dumps({
        "feature": feature, "resources": [{"name": n, "mode": m} for n, m in held],
        "pid": os.getppid(), "host": socket.gethostname(), "started": "2026-12-20T10:00:00Z"}))


def test_resources_stay_not_assessed_at_pick_stage(world):
    dim = readiness.assess_resources(_ctx(world, gh=_quiet_gh()))
    assert dim.key == "resources" and dim.rating == "not-assessed"
    assert dim.in_recommendation is False
    assert readiness.assess_resources in readiness.DIMENSIONS


def test_resources_not_assessed_when_nothing_is_declared(world):
    dim = readiness.assess_resources(_resource_world(world, [_feature("F01")]))
    assert dim.rating == "not-assessed" and dim.in_recommendation is False
    assert "no feature declares a resource" in dim.summary


def test_resources_not_assessed_without_a_resources_file(world):
    ctx = _resource_world(world, [_feature("F01", resources=[("bench", "exclusive")])],
                          resources_yml=None)
    dim = readiness.assess_resources(ctx)
    assert dim.rating == "not-assessed" and dim.in_recommendation is False
    assert "project/resources.yml" in dim.summary


def test_resources_free_are_green_and_check_commands_are_not_run(world):
    graph = [_feature("F01", resources=[("bench", "exclusive")]),
             _feature("F02", ["F01"], resources=[("bench", "exclusive"), ("e2e-users", "shared")])]
    dim = readiness.assess_resources(_resource_world(world, graph))
    assert dim.rating == "green" and dim.in_recommendation is True
    assert "F02: bench (exclusive), e2e-users (shared) free now" in "\n".join(e.text for e in dim.evidence)
    assert not (world / "probed").exists()


def test_resources_contending_features_are_amber(world):
    graph = [_feature("F01", resources=[("bench", "exclusive")]),
             _feature("F02", resources=[("bench", "shared")]),
             _feature("F03", resources=[("e2e-users", "shared")]),
             _feature("F04", resources=[("e2e-users", "shared")])]
    dim = readiness.assess_resources(_resource_world(world, graph))
    assert dim.rating == "amber" and dim.in_recommendation is True
    assert dim.risks == ["F01 and F02 contend for bench: the runner runs them one after the other "
                         "(add a depends_on edge to make the order explicit)"]


def test_resources_held_by_another_running_feature_are_amber(world):
    _claim(world, "INIT-2026-0071/F09", [("bench", "exclusive")])
    dim = readiness.assess_resources(
        _resource_world(world, [_feature("F01", resources=[("bench", "shared")])]))
    assert dim.rating == "amber"
    assert dim.risks == ["bench is held by INIT-2026-0071/F09: F01 will wait for it"]


def test_resources_count_in_the_recommendation_once_assessed(world):
    graph = [_feature("F01", resources=[("bench", "exclusive")]),
             _feature("F02", resources=[("bench", "exclusive")])]
    report = readiness.build(_resource_world(world, graph))
    assert _dim(report, "resources")["rating"] == "amber"
    assert any("contend for bench" in r for r in report["recommendation"]["risks"])


# --------------------------------------------------------------------------- #
# e. human load
# --------------------------------------------------------------------------- #


def _graph(n):
    return [{"id": f"F{i:02d}", "type": "implementation", "assigned_repo": "acme/backend",
             "depends_on": [f"F{i - 1:02d}"] if i > 1 else []} for i in range(1, n + 1)]


def _plan(root, init, sections):
    (root / "features" / f"{init}-plan.md").write_text("# Plan\n\n" + "\n".join(
        f"## Feature {fid} — something\n\n{text}\n" for fid, text in sections.items()))


def test_human_steps_clustered_at_the_end_are_amber(world):
    _registry(world, "INIT-2026-0040", graph=_graph(6), specs_source="api/docs/handoffs/FEAT-2026-0007.md")
    _plan(world, "INIT-2026-0040", {"F01": "Build the API.", "F05": "Merge the IaC change.",
                                    "F06": "Live proof in production; rotate the secret."})
    hl = _dim(readiness.build(_ctx(world, stage="plan", initiative="INIT-2026-0040",
                                   gh=_quiet_gh())), "human_load")
    assert hl["rating"] == "amber"
    assert "F06 (position 6 of 6): secret, live proof" in _texts(hl)
    assert "2 of 2 feature(s) with human-only steps are in the last third" in _texts(hl)


def test_human_steps_spread_out_are_green(world):
    _registry(world, "INIT-2026-0040", graph=_graph(6))
    _plan(world, "INIT-2026-0040", {"F01": "Set up the console account.", "F06": "Manual check."})
    hl = _dim(readiness.build(_ctx(world, stage="plan", initiative="INIT-2026-0040",
                                   gh=_quiet_gh())), "human_load")
    assert hl["rating"] == "green"


def test_a_type_human_unit_counts(world):
    graph = _graph(3)
    graph[2]["type"] = "human"  # read defensively: another type set may add it
    _registry(world, "INIT-2026-0040", graph=graph)
    hl = _dim(readiness.build(_ctx(world, stage="plan", initiative="INIT-2026-0040",
                                   gh=_quiet_gh())), "human_load")
    assert hl["rating"] == "amber" and "F03 (position 3 of 3): type: human" in _texts(hl)


def test_human_load_without_a_graph_or_at_pick_stage(world):
    _registry(world, "INIT-2026-0040")
    hl = _dim(readiness.build(_ctx(world, stage="plan", initiative="INIT-2026-0040",
                                   gh=_quiet_gh())), "human_load")
    assert hl["rating"] == "not-assessed" and hl["in_recommendation"] is True
    pick = _dim(readiness.build(_ctx(world, gh=_quiet_gh())), "human_load")
    assert pick["in_recommendation"] is False and pick["summary"] == "assessed at plan stage"


# --------------------------------------------------------------------------- #
# f. spec readiness
# --------------------------------------------------------------------------- #


def test_open_spec_issues_for_the_initiative_are_amber(world):
    _registry(world, "INIT-2026-0040", specs_source="api/docs/handoffs/FEAT-2026-0007.md")
    gh = _quiet_gh(issues={("acme/specs", "specfuse:spec-issue"): [
        _issue(3, "Which status code?", "specfuse:spec-issue", "initiative:INIT-2026-0040",
               slug="acme/specs"),
        _issue(4, "Unrelated", "specfuse:spec-issue", slug="acme/specs")]})
    spec = _dim(readiness.build(_ctx(world, stage="plan", initiative="INIT-2026-0040", gh=gh)), "spec")
    assert spec["rating"] == "amber"
    assert "acme/specs#3: Which status code?" in _texts(spec)
    assert "acme/specs#4" not in _texts(spec)
    assert "the handoff manifest api/docs/handoffs/FEAT-2026-0007.md exists" in _texts(spec)


def test_a_missing_manifest_is_red(world):
    _registry(world, "INIT-2026-0040", specs_source="api/docs/handoffs/FEAT-2026-0099.md")
    report = readiness.build(_ctx(world, stage="plan", initiative="INIT-2026-0040", gh=_quiet_gh()))
    spec = _dim(report, "spec")
    assert spec["rating"] == "red"
    assert report["recommendation"]["wait_for"] == [
        "the handoff manifest api/docs/handoffs/FEAT-2026-0099.md to be published"]


def test_no_manifest_recorded_is_amber(world):
    _registry(world, "INIT-2026-0040")
    spec = _dim(readiness.build(_ctx(world, stage="plan", initiative="INIT-2026-0040",
                                     gh=_quiet_gh())), "spec")
    assert spec["rating"] == "amber"


def test_spec_without_a_specs_repo_row_is_not_assessed(world):
    (world / "project" / "specs-handoff-contract.md").write_text(
        "| Specs repo | TODO(project): `<org>/<specs-repo>` |\n")
    spec = _dim(readiness.build(_ctx(world, gh=_quiet_gh())), "spec")
    assert spec["rating"] == "not-assessed"
    assert "names no Specs repo" in spec["gaps"][0]


def test_the_contract_names_the_specs_repo(world):
    assert handoff.load_contract(world).specs_repo == "acme/specs"
    assert handoff.load_contract(None).specs_repo is None  # the template is TODO(project)


# --------------------------------------------------------------------------- #
# config: seeding and partly filled files
# --------------------------------------------------------------------------- #


def test_init_and_upgrade_seed_readiness_yml_only_when_missing(tmp_path):
    assert cli.main(["init", str(tmp_path / "a")]) == 0
    seeded = (tmp_path / "a" / "project" / "readiness.yml").read_text()
    assert "TODO(project)" in seeded
    data = yaml.safe_load(seeded)
    assert {"generator", "areas", "component_repos", "blocking_label"} <= set(data)
    mine = tmp_path / "b" / "project" / "readiness.yml"
    mine.parent.mkdir(parents=True)
    mine.write_text("blocking_label: mine\n")
    assert cli.main(["upgrade", str(tmp_path / "b")]) == 0
    assert mine.read_text() == "blocking_label: mine\n"
    (mine).unlink()
    assert cli.main(["upgrade", str(tmp_path / "b")]) == 0
    assert mine.read_text() == seeded


def test_the_seeded_template_is_all_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    assert cli.main(["init", str(tmp_path)]) == 0
    cfg = readiness.load_config(tmp_path)
    assert cfg.source is not None
    assert cfg.generator_repo is None and cfg.areas == {} and cfg.component_repos == []
    assert cfg.blocking_label == "blocked" and cfg.changelog == "CHANGELOG.md"
    report = readiness.build(_ctx(tmp_path, areas=()))
    assert {d["rating"] for d in report["dimensions"]} == {"not-assessed"}
    assert report["recommendation"]["decision"] == "go-with-risks"


def test_a_partly_filled_config_marks_what_it_cannot_assess(world, tmp_path):
    (world / "project" / "readiness.yml").write_text(
        "generator:\n  repo: \"TODO(project): <owner>/<generator-repo>\"\n"
        "areas:\n  mcp:\n    labels: [area:mcp]\n"
        "component_repos:\n  - github: acme/backend\n    path: \"TODO(project): ../x\"\n")
    ctx = _ctx(world, gh=_quiet_gh())
    assert ctx.repos[0].github == "acme/backend" and ctx.repos[0].path is None
    report = readiness.build(ctx)
    tool, conc = _dim(report, "toolchain"), _dim(report, "concurrent")
    assert tool["rating"] == "not-assessed"
    assert any("names no generator repo" in g for g in tool["gaps"])
    assert conc["rating"] == "not-assessed"
    assert "acme/backend: no local clone, its loop roadmap was not read" in conc["gaps"]
    # the GitHub checks it can run still run
    assert _dim(report, "blockers")["rating"] == "green"


def test_a_missing_or_broken_config_is_a_note(world):
    (world / "project" / "readiness.yml").unlink()
    report = readiness.build(_ctx(world, gh=_quiet_gh()))
    assert any("readiness.yml is missing" in n for n in report["notes"])
    (world / "project" / "readiness.yml").write_text("areas: [unclosed\n")
    report = readiness.build(_ctx(world, gh=_quiet_gh()))
    assert any("not valid YAML" in n for n in report["notes"])


def test_repos_narrow_to_the_initiative_and_repo_flags_win(world, tmp_path):
    cfg = _config(component_repos=[{"github": "acme/backend", "path": "../backend"},
                                   {"github": "acme/app", "path": "../app"}])
    (world / "project" / "readiness.yml").write_text(yaml.safe_dump(cfg))
    _registry(world, "INIT-2026-0040", repos=("acme/backend", "acme/web"))
    ctx = _ctx(world, initiative="INIT-2026-0040")
    assert [(r.github, r.path is not None) for r in ctx.repos] == [("acme/backend", True),
                                                                   ("acme/web", False)]
    ctx = _ctx(world, repo_paths=[tmp_path / "backend"])
    assert [r.github for r in ctx.repos] == ["acme/backend"]
    with pytest.raises(readiness.UsageError):
        _ctx(world, repo_paths=[tmp_path / "nope"])


# --------------------------------------------------------------------------- #
# #231: feedback from the first real use
# --------------------------------------------------------------------------- #


def _write_config(world, cfg):
    (world / "project" / "readiness.yml").write_text(yaml.safe_dump(cfg))


def _generator_clone(tmp_path, *changelogs, park=None):
    """A clone at `tmp_path/generator` of an upstream with one commit per changelog. With
    `park`, the clone's checkout is detached on that commit (0 = the first) while its
    `origin/main` stays at the last one."""
    upstream = tmp_path / "generator-upstream"
    _repo(upstream, {"CHANGELOG.md": changelogs[0]})
    for text in changelogs[1:]:
        (upstream / "CHANGELOG.md").write_text(text)
        _git(upstream, "commit", "-qam", "release")
    clone = tmp_path / "generator"
    if clone.exists():
        for child in clone.iterdir():
            child.unlink()
        clone.rmdir()
    subprocess.run(["git", "clone", "-q", str(upstream), str(clone)], check=True,
                   capture_output=True)
    if park is not None:
        first = _git(clone, "rev-list", "--max-parents=0", "HEAD")
        assert park == 0
        _git(clone, "checkout", "-q", first)
    return clone


CHANGELOG_NEXT = CHANGELOG_QUIET.replace(
    "## [0.31.0] - 2026-12-01",
    "## [0.32.0] - 2026-12-15\n\n### Breaking\n\n- MCP hosts need .NET 9.\n\n"
    "## [0.31.0] - 2026-12-01")


# 1. a separate releases repo

def test_releases_are_read_from_the_releases_repo(world):
    cfg = _config()
    cfg["generator"]["releases_repo"] = "acme/generator-dist"
    _write_config(world, cfg)
    asked = []

    class Gh(FakeGitHub):
        def latest_release(self, slug):
            asked.append(slug)
            return super().latest_release(slug)

    gh = Gh(release={"acme/generator-dist": {"tag": "v0.32.1", "url": "https://dist/0.32.1"}},
            issues={("acme/generator", "area:mcp"): [_issue(7, "MCP bug", "area:mcp")]})
    report = readiness.build(_ctx(world, gh=gh))
    assert asked == ["acme/generator-dist"]
    tool = _dim(report, "toolchain")
    assert "the latest generator release is v0.32.1 (acme/generator-dist)" in _texts(tool)
    assert "acme/generator#7" in _texts(tool)  # issues stay on generator.repo
    assert report["generator"]["repo"] == "acme/generator"
    assert report["generator"]["releases_repo"] == "acme/generator-dist"


def test_releases_repo_falls_back_to_the_generator_repo(world):
    cfg = readiness.load_config(world)
    assert cfg.generator_releases_repo is None and cfg.releases_repo == "acme/generator"
    report = readiness.build(_ctx(world, gh=_quiet_gh()))
    assert report["generator"]["releases_repo"] == "acme/generator"


# 2. the generator clone is read at its origin default branch

def test_a_parked_generator_clone_is_read_at_origin_default(world, tmp_path):
    _generator_clone(tmp_path, CHANGELOG_QUIET, CHANGELOG_NEXT, park=0)
    assert "0.32.0" not in (tmp_path / "generator" / "CHANGELOG.md").read_text()
    report = readiness.build(_ctx(world))
    tool = _dim(report, "toolchain")
    assert "generator CHANGELOG read at origin/main: newest release 0.32.0" in _texts(tool)
    assert report["generator"]["changelog_source"] == "origin/main"
    assert "0.32.0 breaks it and the pin 0.31.0 is behind" in _texts(tool)


def test_a_generator_clone_with_only_origin_master_is_read_there(world, tmp_path):
    clone = _generator_clone(tmp_path, CHANGELOG_QUIET)
    _git(clone, "update-ref", "refs/remotes/origin/master", "HEAD")
    _git(clone, "symbolic-ref", "-d", "refs/remotes/origin/HEAD")
    _git(clone, "update-ref", "-d", "refs/remotes/origin/main")
    report = readiness.build(_ctx(world))
    assert report["generator"]["changelog_source"] == "origin/master"


def test_without_an_origin_ref_the_working_tree_is_read_with_a_warning(world):
    report = readiness.build(_ctx(world, gh=_quiet_gh()))
    tool = _dim(report, "toolchain")
    assert tool["rating"] == "green"  # a warning, not a finding
    assert report["generator"]["changelog_source"] == "working-tree"
    assert "generator CHANGELOG read from the working tree" in _texts(tool)
    assert any("no origin default branch" in n and "working tree" in n for n in report["notes"])


def test_a_stale_clone_is_told_from_the_latest_release(world, tmp_path):
    _generator_clone(tmp_path, CHANGELOG_QUIET)
    fresh = _dim(readiness.build(_ctx(world, gh=_quiet_gh())), "toolchain")
    assert fresh["rating"] == "green" and not fresh["gaps"]
    gh = _quiet_gh(release={"acme/generator": {"tag": "v0.31.2", "url": None}})
    stale = _dim(readiness.build(_ctx(world, gh=gh)), "toolchain")
    assert stale["rating"] == "not-assessed"
    assert any("origin/main is behind its remote" in g and "stops at 0.31.0" in g
               and "v0.31.2 is released" in g for g in stale["gaps"])


def test_a_stale_clone_is_told_offline_from_a_newer_pin(world, tmp_path):
    _generator_clone(tmp_path, CHANGELOG_QUIET)
    backend = tmp_path / "backend"
    (backend / "Api/gen-src/specfuse-stamp.API.json").write_text(_stamp("API", "0.32.0"))
    _git(backend, "commit", "-qam", "regen")
    tool = _dim(readiness.build(_ctx(world)), "toolchain")
    assert any("is behind its remote" in g and "acme/backend pins 0.32.0" in g
               for g in tool["gaps"])
    # a snapshot build ahead of the newest release says nothing about the clone
    (backend / "Api/gen-src/specfuse-stamp.API.json").write_text(_stamp("API", "0.31.1-SNAPSHOT"))
    _git(backend, "commit", "-qam", "snapshot")
    tool = _dim(readiness.build(_ctx(world)), "toolchain")
    assert not any("behind its remote" in g for g in tool["gaps"])


def test_the_git_helper_is_shared_with_learnings():
    from specfuse.orchestrator import learnings
    assert readiness.learnings.default_ref is learnings.default_ref


# 3. only bugs are blockers

def test_only_bugs_block_and_other_high_severity_issues_are_context(world):
    gh = _quiet_gh(issues={("acme/generator", "area:mcp"): [
        _issue(1007, "[RFE] retention for MCP sessions", "area:mcp", "severity:high"),
        _issue(2174, "[FEATURE] MCP response caching", "area:mcp", "severity:critical"),
        _issue(4037, "[BUG] MCP tools crash on start", "area:mcp", "severity:high"),
        _issue(4040, "tool schema is wrong", "area:mcp", "severity:high", "bug"),
    ]})
    report = readiness.build(_ctx(world, gh=gh))
    tool = _dim(report, "toolchain")
    assert tool["rating"] == "red"
    waits = report["recommendation"]["wait_for"]
    assert len(waits) == 2 and all("#4037" in w or "#4040" in w for w in waits)
    context = "\n".join(c["text"] for c in tool["context"])
    assert "#1007" in context and "#2174" in context and "not a bug" in context
    assert "#1007" not in _texts(tool) and "#2174" not in _texts(tool)
    assert any(c["url"] == "https://github.com/acme/generator/issues/1007" for c in tool["context"])


def test_high_severity_issues_that_are_not_bugs_do_not_change_the_rating(world):
    gh = _quiet_gh(issues={("acme/generator", "area:mcp"): [
        _issue(1007, "[RFE] retention for MCP sessions", "area:mcp", "severity:high"),
        _issue(1008, "[GAP] MCP prompts", "area:mcp", "severity:high")]})
    report = readiness.build(_ctx(world, gh=gh))
    tool = _dim(report, "toolchain")
    assert tool["rating"] == "green" and len(tool["context"]) == 2
    assert report["recommendation"]["decision"] == "go"
    text = readiness.render_text(report)
    assert "  context: [mcp] acme/generator#1007 (severity:high, not a bug)" in text


def test_the_bug_labels_are_configurable(world):
    cfg = _config()
    cfg["generator"]["bug_labels"] = ["type:defect"]
    _write_config(world, cfg)
    assert readiness.load_config(world).bug_labels == ["type:defect"]
    gh = _quiet_gh(issues={("acme/generator", "area:mcp"): [
        _issue(1, "crash", "area:mcp", "severity:high", "type:defect"),
        _issue(2, "labelled bug elsewhere", "area:mcp", "severity:high", "bug"),
        _issue(3, "[bug] lower-case prefix", "area:mcp", "severity:high")]})
    report = readiness.build(_ctx(world, gh=gh))
    waits = " ".join(report["recommendation"]["wait_for"])
    assert "#1," in waits and "#3," in waits and "#2" not in waits
    assert readiness.Config().bug_labels == ["bug"]


def test_bugs_are_ordered_by_required_templates_then_recency(world):
    def bug(n, title, updated):
        return {**_issue(n, title, "area:mcp", "severity:high", "bug"), "updatedAt": updated}

    gh = _quiet_gh(issues={("acme/generator", "area:mcp"): [
        bug(10, "old crash", "2026-01-05T00:00:00Z"),
        bug(11, "recent crash", "2026-12-10T00:00:00Z"),
        bug(12, "mcp-tool-host template drops auth", "2026-03-01T00:00:00Z"),
        bug(13, "middling crash", "2026-06-01T00:00:00Z")]})
    _registry(world, "INIT-2026-0040", graph=[
        {"id": "F01", "type": "implementation", "assigned_repo": "acme/backend",
         "depends_on": [], "required_templates": ["mcp-tool-host"]}])
    report = readiness.build(_ctx(world, initiative="INIT-2026-0040", gh=gh))
    tool = _dim(report, "toolchain")
    order = [int(m.group(1)) for e in tool["evidence"]
             for m in [re.search(r"acme/generator#(\d+) \(severity", e["text"])] if m]
    assert order == [12, 11, 13, 10]
    assert "matches required template mcp-tool-host" in _texts(tool)
    assert "#12" in report["recommendation"]["wait_for"][0]


# 4. the pin is rated per repo

def _two_repo_world(world, tmp_path):
    _repo(tmp_path / "e2e", {"gen/specfuse-stamp.API.json": _stamp("API", "0.30.2")},
          origin="acme/e2e")
    _write_config(world, _config(component_repos=[
        {"github": "acme/backend", "path": "../backend"},
        {"github": "acme/e2e", "path": "../e2e"}]))
    backend = tmp_path / "backend"
    (backend / "Api/gen-src/specfuse-stamp.API.json").write_text(_stamp("API", "0.32.0"))
    _git(backend, "commit", "-qam", "regen")
    return _quiet_gh(release={"acme/generator": {"tag": "v0.32.0", "url": "https://rel/0.32.0"}})


def test_a_repo_no_feature_targets_is_reported_but_not_rated(world, tmp_path):
    gh = _two_repo_world(world, tmp_path)
    (tmp_path / "generator" / "CHANGELOG.md").write_text(CHANGELOG_NEXT.replace("MCP hosts", "Go"))
    _registry(world, "INIT-2026-0040", repos=("acme/backend", "acme/e2e"), graph=[
        {"id": "F01", "type": "implementation", "assigned_repo": "acme/backend", "depends_on": []},
        {"id": "F02", "type": "implementation", "assigned_repo": "acme/backend",
         "depends_on": ["F01"]}])
    report = readiness.build(_ctx(world, initiative="INIT-2026-0040", gh=gh))
    tool = _dim(report, "toolchain")
    assert tool["rating"] == "green"
    assert "acme/backend: generator pin 0.32.0 (targeted by F01, F02)" in _texts(tool)
    context = "\n".join(c["text"] for c in tool["context"])
    assert "acme/e2e: generator pin 0.30.2 (no feature targets it" in context
    assert "acme/e2e: pin 0.30.2 is behind the latest generator release v0.32.0" in context
    repos = {r["name"]: r for r in report["repos"]}
    assert repos["acme/backend"]["generator_versions"] == ["0.32.0"]
    assert repos["acme/backend"]["targeted"] is True
    assert repos["acme/backend"]["targeted_by"] == ["F01", "F02"]
    assert repos["acme/e2e"]["targeted"] is False and repos["acme/e2e"]["targeted_by"] == []


def test_each_targeted_repo_is_rated_on_its_own_pin(world, tmp_path):
    gh = _two_repo_world(world, tmp_path)
    (tmp_path / "generator" / "CHANGELOG.md").write_text(CHANGELOG_NEXT.replace("MCP hosts", "Go"))
    _registry(world, "INIT-2026-0040", repos=("acme/backend", "acme/e2e"), graph=[
        {"id": "F01", "type": "implementation", "assigned_repo": "acme/backend", "depends_on": []},
        {"id": "F02", "type": "qa_execution", "assigned_repo": "acme/e2e", "depends_on": ["F01"]}])
    tool = _dim(readiness.build(_ctx(world, initiative="INIT-2026-0040", gh=gh)), "toolchain")
    assert tool["rating"] == "amber"
    assert tool["risks"] == ["acme/e2e: the generator pin 0.30.2 is behind the latest minor v0.32.0"]
    assert "acme/backend: pin 0.32.0 is current with the latest generator release v0.32.0" \
        in _texts(tool)


def test_without_a_feature_graph_every_repo_counts(world, tmp_path):
    gh = _two_repo_world(world, tmp_path)
    (tmp_path / "generator" / "CHANGELOG.md").write_text(CHANGELOG_NEXT.replace("MCP hosts", "Go"))
    report = readiness.build(_ctx(world, gh=gh))
    tool = _dim(report, "toolchain")
    assert tool["rating"] == "amber" and tool["context"] == []
    assert all(r["targeted"] is None for r in report["repos"])


# 5. dormant initiatives

def _step(updated, owner="pm-agent", needs=None):
    step = {"summary": "x", "owner": owner, "updated": updated}
    if needs is not None:
        step["needs_human"] = [{"what": f"decide {i}", "level": lv,
                                "since": "2026-12-01T00:00:00Z"} for i, lv in enumerate(needs)]
    return step


def test_dormant_initiatives_are_listed_and_add_no_amber(world):
    _registry(world, "INIT-2026-0050", state="in_progress", next_step=_step("2026-11-20"))
    _registry(world, "INIT-2026-0051", state="in_progress",
              next_step=_step("2026-12-19", owner="human", needs=["call", "call"]))
    report = readiness.build(_ctx(world, gh=_quiet_gh()))
    conc = _dim(report, "concurrent")
    assert conc["rating"] == "green" and conc["risks"] == []
    context = "\n".join(c["text"] for c in conc["context"])
    assert "INIT-2026-0050 is in_progress on acme/backend, dormant: next_step not updated " \
           "since 2026-11-20 (30 days" in context
    assert "INIT-2026-0051 is in_progress on acme/backend, dormant: waits on the human" in context
    assert "2 dormant" in _texts(conc)


def test_an_initiative_that_is_not_dormant_still_counts(world):
    _registry(world, "INIT-2026-0050", state="in_progress", next_step=_step("2026-12-06"))
    _registry(world, "INIT-2026-0051", state="in_progress",
              next_step=_step("2026-12-19", owner="human", needs=["call", "stops"]))
    _registry(world, "INIT-2026-0052", state="generating",
              next_step=_step("2026-12-19", owner="pm-agent", needs=["call"]))
    _registry(world, "INIT-2026-0053", state="in_progress")  # no next_step: cannot tell
    conc = _dim(readiness.build(_ctx(world, gh=_quiet_gh())), "concurrent")
    assert conc["rating"] == "amber" and conc["context"] == []
    assert len(conc["risks"]) == 4


def test_the_dormancy_threshold_is_configurable(world):
    _write_config(world, _config(concurrent={"dormant_after_days": 60}))
    assert readiness.load_config(world).dormant_after_days == 60
    _registry(world, "INIT-2026-0050", state="in_progress", next_step=_step("2026-11-20"))
    conc = _dim(readiness.build(_ctx(world, gh=_quiet_gh())), "concurrent")
    assert conc["rating"] == "amber"
    assert readiness.Config().dormant_after_days == 14
    _write_config(world, _config(concurrent={"dormant_after_days": "soon"}))
    cfg = readiness.load_config(world)
    assert cfg.dormant_after_days == 14 and any("dormant_after_days" in n for n in cfg.notes)


def test_an_unquoted_updated_date_is_read(world):
    (world / "features" / "INIT-2026-0050.md").write_text(
        "---\ncorrelation_id: INIT-2026-0050\nstate: in_progress\n"
        "involved_repos: [acme/backend]\nnext_step:\n  summary: x\n  owner: pm-agent\n"
        "  updated: 2026-11-20\n---\n# x\n")
    conc = _dim(readiness.build(_ctx(world, gh=_quiet_gh())), "concurrent")
    assert conc["rating"] == "green" and len(conc["context"]) == 1


def test_the_seed_names_the_new_keys(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    assert cli.main(["init", str(tmp_path)]) == 0
    seeded = (tmp_path / "project" / "readiness.yml").read_text()
    for key in ("releases_repo", "bug_labels", "dormant_after_days"):
        assert key in seeded
    cfg = readiness.load_config(tmp_path)
    assert cfg.generator_releases_repo is None and cfg.bug_labels == ["bug"]
    assert cfg.dormant_after_days == 14 and cfg.notes == []
    doc = DOC.read_text()
    for key in ("generator.releases_repo", "generator.bug_labels", "concurrent.dormant_after_days"):
        assert key in doc


# --------------------------------------------------------------------------- #
# the JSON contract
# --------------------------------------------------------------------------- #


def _paths(value, prefix=""):
    out = set()
    if isinstance(value, dict):
        for k, v in value.items():
            p = f"{prefix}.{k}" if prefix else k
            out.add(p)
            out |= _paths(v, p)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, (dict, list)):
                out |= _paths(item, f"{prefix}[]")
    return out


def test_doc_and_output_name_the_same_fields(world, capsys):
    _registry(world, "INIT-2026-0040", graph=_graph(3), specs_source="api/docs/handoffs/FEAT-2026-0007.md")
    gh = _quiet_gh(issues={("acme/generator", "area:mcp"): [
        _issue(1, "MCP bug", "area:mcp"),
        _issue(2, "[RFE] MCP caching", "area:mcp", "severity:high")]})
    assert readiness.main(["--stage", "plan", "--initiative", "INIT-2026-0040", "--state-root",
                           str(world), "--area", "mcp", "--github", "--json"], github=gh) == 1
    out = json.loads(capsys.readouterr().out)
    produced = _paths(out)
    fields = DOC.read_text().split("\n## Fields\n", 1)[1]
    documented = set(re.findall(r"^\| `([a-z_\[\].]+)` \|", fields, re.MULTILINE))
    assert produced - documented == set(), "output fields missing from docs/readiness.md"
    assert documented - produced == set(), "documented fields the output lacks"
    assert out["schema_version"] == 1 and out["stage"] == "plan" and out["github"] is True
    assert [d["key"] for d in out["dimensions"]] == ["toolchain", "concurrent", "blockers",
                                                     "resources", "human_load", "spec"]
    assert out["recommendation"]["decision"] == "go-with-risks"


# --------------------------------------------------------------------------- #
# the gh plumbing
# --------------------------------------------------------------------------- #


def test_github_calls_gh_read_only(monkeypatch):
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        if argv[1] == "api" and argv[2].endswith("/releases/latest"):
            if "missing" in argv[2]:
                return subprocess.CompletedProcess(argv, 1, "", "gh: Not Found (HTTP 404)")
            return subprocess.CompletedProcess(argv, 0, json.dumps(
                {"tag_name": "v0.32.0", "html_url": "https://rel"}), "")
        if argv[1] == "issue":
            return subprocess.CompletedProcess(argv, 0, json.dumps([_issue(1, "x")]), "")
        return subprocess.CompletedProcess(argv, 1, "", "HTTP 502")

    monkeypatch.setattr(readiness.subprocess, "run", fake_run)
    gh = readiness.GitHub()
    assert gh.latest_release("acme/generator") == {"tag": "v0.32.0", "url": "https://rel"}
    assert gh.latest_release("acme/missing") is None
    assert gh.issues("acme/generator", label="area:mcp")[0]["number"] == 1
    issue_argv = calls[-1]
    assert issue_argv[:4] == ["gh", "issue", "list", "-R"] and "--label" in issue_argv
    assert "--state" in issue_argv and issue_argv[issue_argv.index("--state") + 1] == "open"
    gh.issues("acme/generator", search="MCP in:title")
    assert calls[-1][calls[-1].index("--search") + 1] == "MCP in:title"
    monkeypatch.setattr(readiness.subprocess, "run",
                        lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "HTTP 502"))
    with pytest.raises(drift.GhError):
        gh.issues("acme/generator")
