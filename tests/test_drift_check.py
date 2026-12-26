"""`specfuse pm drift check`: generated groups behind the specs."""

from __future__ import annotations

import json
import subprocess

import pytest

from specfuse.orchestrator import cli, drift


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def _init(path):
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.invalid")
    _git(path, "config", "user.name", "t")
    _git(path, "config", "commit.gpgsign", "false")
    return path


def _commit(repo, files, msg="change"):
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", msg)
    return _git(repo, "rev-parse", "HEAD")


def _stamp(group, commit, version="0.31.0"):
    return json.dumps({"generatorVersion": version, "group": group, "specsCommit": commit})


@pytest.fixture
def specs(tmp_path):
    """A specs repo with two commits: the base the stamps record, and nothing after yet."""
    repo = _init(tmp_path / "specs")
    base = _commit(repo, {"api/specs/v3/a.yaml": "a: 1\n", "project.json": "{}\n",
                          "docs/readme.md": "hi\n"}, "base")
    return repo, base


@pytest.fixture
def component(tmp_path, specs):
    """A component repo with two stamps committed at the specs base, origin on GitHub."""
    _, base = specs
    repo = _init(tmp_path / "backend")
    _commit(repo, {"Domain/gen-src/specfuse-stamp.Domain.json": _stamp("Domain", base),
                   "Api/gen-src/specfuse-stamp.API.json": _stamp("API", base),
                   "src/main.cs": "class A {}\n"}, "generated")
    _git(repo, "remote", "add", "origin", "git@github.com:acme/backend.git")
    return repo


def _statuses(repos):
    return {g.group: g.status for r in repos for g in r.groups}


def _run(specs_repo, component, **kw):
    kw.setdefault("specs_ref", "HEAD")
    repos, warnings = drift.check(specs_repo, [component], **kw)
    return repos, warnings


def test_a_clean_repo_is_current(specs, component):
    repo, _ = specs
    repos, warnings = _run(repo, component)
    assert _statuses(repos) == {"API": "current", "Domain": "current"}
    assert warnings == []
    assert repos[0].ref == "HEAD"  # no origin/main fetched
    assert repos[0].github == "acme/backend"


def test_a_change_under_an_input_puts_every_group_behind(specs, component):
    repo, _ = specs
    _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n", "api/specs/v3/b.yaml": "b: 1\n"})
    repos, _ = _run(repo, component, inputs=["api/specs/v3", "project.json"])
    assert _statuses(repos) == {"API": "behind", "Domain": "behind"}
    g = repos[0].groups[0]
    assert g.changed_inputs == 2
    assert g.changed_sample == ["api/specs/v3/a.yaml", "api/specs/v3/b.yaml"]


def test_an_unrelated_change_is_ignored_when_inputs_are_given(specs, component):
    repo, _ = specs
    _commit(repo, {"docs/readme.md": "changed\n"})
    repos, _ = _run(repo, component, inputs=["api/specs/v3", "project.json"])
    assert _statuses(repos) == {"API": "current", "Domain": "current"}
    # without --input the whole specs repo is the input
    repos, _ = _run(repo, component)
    assert _statuses(repos) == {"API": "behind", "Domain": "behind"}


def test_the_sample_is_capped(specs, component):
    repo, _ = specs
    _commit(repo, {f"api/specs/v3/f{i}.yaml": "x\n" for i in range(8)})
    repos, _ = _run(repo, component, inputs=["api/specs/v3"])
    g = repos[0].groups[0]
    assert g.changed_inputs == 8
    assert len(g.changed_sample) == drift.SAMPLE
    assert "and 3 more" in g.reasons[0]


def test_a_generator_version_mismatch_is_behind(specs, tmp_path):
    repo, base = specs
    comp = _init(tmp_path / "app")
    # a Flutter package keeps its stamps at each layer's root, not under gen-src/
    _commit(comp, {"lib/data/specfuse-stamp.App.json": _stamp("App", base, "0.30.0"),
                   "test/specfuse-stamp.Models.json": _stamp("Models", base, "0.31.0")})
    repos, _ = _run(repo, comp, generator_version="0.31.0")
    assert _statuses(repos) == {"App": "behind", "Models": "current"}
    assert "pinned 0.31.0" in repos[0].groups[0].reasons[0]
    repos, _ = _run(repo, comp)  # no pin: the version is not compared
    assert _statuses(repos) == {"App": "current", "Models": "current"}


def test_a_specs_commit_missing_from_the_clone_is_unknown(specs, tmp_path):
    repo, _ = specs
    comp = _init(tmp_path / "app")
    _commit(comp, {"gen-src/specfuse-stamp.App.json": _stamp("App", "f" * 40),
                   "x/gen-src/specfuse-stamp.Bad.json": "not json"})
    repos, _ = _run(repo, comp)
    assert _statuses(repos) == {"App": "unknown", "Bad": "unknown"}
    assert "not in the specs clone" in repos[0].groups[0].reasons[0]


def test_stamps_come_from_origin_main_not_the_working_tree(specs, component):
    repo, base = specs
    _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})
    head = _git(repo, "rev-parse", "HEAD")
    # origin/main records the old stamp; HEAD and the working tree are regenerated
    _git(component, "update-ref", "refs/remotes/origin/main", "HEAD")
    _commit(component, {"Domain/gen-src/specfuse-stamp.Domain.json": _stamp("Domain", head),
                        "Api/gen-src/specfuse-stamp.API.json": _stamp("API", head)})
    repos, _ = _run(repo, component)
    assert repos[0].ref == "origin/main"
    assert _statuses(repos) == {"API": "behind", "Domain": "behind"}
    # without origin/main, HEAD is read; an uncommitted edit does not count
    _git(component, "update-ref", "-d", "refs/remotes/origin/main")
    (component / "Api" / "gen-src" / "specfuse-stamp.API.json").write_text(_stamp("API", base))
    repos, _ = _run(repo, component)
    assert _statuses(repos) == {"API": "current", "Domain": "current"}


def test_an_open_pr_changing_a_stamp_covers_the_behind_groups(specs, component):
    repo, _ = specs
    _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})
    asked = []

    def prs(slug):
        asked.append(slug)
        return [{"number": 7, "title": "docs", "files": [{"path": "README.md"}]},
                {"number": 9, "title": "Regenerate", "files": [
                    {"path": "Api/gen-src/specfuse-stamp.API.json"}]}]

    repos, warnings = _run(repo, component, covered_by_open_prs=True, list_open_prs=prs)
    assert asked == ["acme/backend"]
    assert _statuses(repos) == {"API": "covered", "Domain": "covered"}
    assert {g.covered_by for g in repos[0].groups} == {9}
    assert warnings == []


def test_no_regeneration_pr_leaves_the_groups_behind(specs, component):
    repo, _ = specs
    _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})
    repos, _ = _run(repo, component, covered_by_open_prs=True,
                    list_open_prs=lambda slug: [{"number": 7, "files": [{"path": "x.md"}]}])
    assert _statuses(repos) == {"API": "behind", "Domain": "behind"}


def test_a_gh_failure_warns_and_is_not_covered(specs, component):
    repo, _ = specs
    _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})

    def broken(slug):
        raise drift.GhError("HTTP 502")

    repos, warnings = _run(repo, component, covered_by_open_prs=True, list_open_prs=broken)
    assert _statuses(repos) == {"API": "behind", "Domain": "behind"}
    assert len(warnings) == 1 and "HTTP 502" in warnings[0]


def test_gh_is_not_asked_when_nothing_is_behind(specs, component):
    repo, _ = specs

    def fail(slug):
        raise AssertionError("gh asked")

    repos, _ = _run(repo, component, covered_by_open_prs=True, list_open_prs=fail)
    assert _statuses(repos) == {"API": "current", "Domain": "current"}


# --------------------------------------------------------------------------- #
# the covering PR (#207)
# --------------------------------------------------------------------------- #

_REGEN_PR = {"number": 9, "title": "Regenerate", "url": "https://github.com/acme/backend/pull/9",
             "headRefName": "regen/0.32.0", "headRefOid": "c0ffee" * 6 + "abcd",
             "files": [{"path": "Api/gen-src/specfuse-stamp.API.json"}]}


def test_a_covered_group_names_the_pr_and_its_stamp(specs, component):
    repo, _ = specs
    head = _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})
    reads = []

    def read(slug, path, ref):
        reads.append((slug, path, ref))
        return _stamp("API", head, "0.32.0")

    repos, warnings = _run(repo, component, covered_by_open_prs=True,
                           list_open_prs=lambda slug: [_REGEN_PR], read_file=read,
                           generator_version="0.32.0")
    assert warnings == []
    # read once, at the PR head commit, for the one stamp the PR changes
    assert reads == [("acme/backend", "Api/gen-src/specfuse-stamp.API.json", _REGEN_PR["headRefOid"])]
    groups = {g.group: g for g in repos[0].groups}
    api = groups["API"].covering_pr
    assert api == {"number": 9, "url": _REGEN_PR["url"], "head_ref": "regen/0.32.0",
                   "head_sha": _REGEN_PR["headRefOid"], "stamp_changed": True,
                   "specs_commit": head, "generator_version": "0.32.0",
                   "at_or_after_specs_ref": True, "inputs_current": True,
                   "generator_version_matches": True}
    assert "branch regen/0.32.0" in groups["API"].reasons[-1]
    # Domain's stamp is not in the PR: it reports the base stamp, which is behind
    dom = groups["Domain"].covering_pr
    assert dom["stamp_changed"] is False and dom["generator_version"] == "0.31.0"
    assert dom["at_or_after_specs_ref"] is False and dom["inputs_current"] is False
    assert dom["generator_version_matches"] is False


def test_a_pr_stamp_older_than_the_specs_ref_is_not_at_or_after(specs, component):
    repo, base = specs
    mid = _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})
    _commit(repo, {"api/specs/v3/a.yaml": "a: 3\n"})
    repos, _ = _run(repo, component, covered_by_open_prs=True, inputs=["api/specs/v3"],
                    list_open_prs=lambda slug: [_REGEN_PR],
                    read_file=lambda slug, path, ref: _stamp("API", mid, "0.32.0"))
    api = next(g for g in repos[0].groups if g.group == "API").covering_pr
    assert api["specs_commit"] == mid
    assert api["at_or_after_specs_ref"] is False and api["inputs_current"] is False
    assert api["generator_version_matches"] is None  # no --generator-version given


def test_an_unreadable_pr_stamp_warns_and_leaves_the_fields_empty(specs, component):
    repo, _ = specs
    _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})

    def broken(slug, path, ref):
        raise drift.GhError("HTTP 404")

    repos, warnings = _run(repo, component, covered_by_open_prs=True,
                           list_open_prs=lambda slug: [_REGEN_PR], read_file=broken)
    api = next(g for g in repos[0].groups if g.group == "API")
    assert api.status == "covered"
    assert api.covering_pr["specs_commit"] is None
    assert api.covering_pr["at_or_after_specs_ref"] is None
    assert "its stamp could not be read" in api.reasons[-1]
    assert len(warnings) == 1 and "HTTP 404" in warnings[0]


def test_the_covering_pr_is_in_the_text_and_json_output(specs, component, capsys):
    repo, _ = specs
    head = _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})
    argv = ["check", "--specs-repo", str(repo), "--specs-ref", "HEAD", "--repo", str(component),
            "--covered-by-open-prs"]
    kw = {"list_open_prs": lambda slug: [_REGEN_PR],
          "read_file": lambda slug, path, ref: _stamp("API", head, "0.32.0")}
    assert drift.main(argv, **kw) == 0
    out = capsys.readouterr().out
    assert "#9" in out and "branch regen/0.32.0" in out and _REGEN_PR["url"] in out
    assert f"its stamp: {head[:12]} by 0.32.0" in out
    assert drift.main([*argv, "--json"], **kw) == 0
    data = json.loads(capsys.readouterr().out)
    api = next(g for g in data["repos"][0]["groups"] if g["group"] == "API")
    assert api["covered_by"] == 9
    assert api["covering_pr"]["head_ref"] == "regen/0.32.0"
    assert api["covering_pr"]["specs_commit"] == head


def test_gh_read_file_asks_for_the_raw_file_at_the_ref(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")

    monkeypatch.setattr(drift.subprocess, "run", fake_run)
    assert drift.gh_read_file("acme/backend", "Api/gen-src/specfuse-stamp.API.json", "abc") == "{}"
    assert seen["argv"][:4] == ["gh", "api", "-H", "Accept: application/vnd.github.raw"]
    assert seen["argv"][4] == "repos/acme/backend/contents/Api/gen-src/specfuse-stamp.API.json?ref=abc"
    drift.gh_read_file("acme/generator", "CHANGELOG.md")
    assert seen["argv"][4] == "repos/acme/generator/contents/CHANGELOG.md"  # default branch


def test_gh_list_open_prs_asks_for_the_head(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, stdout="[]", stderr="")

    monkeypatch.setattr(drift.subprocess, "run", fake_run)
    assert drift.gh_list_open_prs("acme/backend") == []
    fields = seen["argv"][seen["argv"].index("--json") + 1].split(",")
    assert {"number", "url", "headRefName", "headRefOid", "files"} <= set(fields)


@pytest.mark.parametrize("url,slug", [
    ("git@github.com:acme/backend.git", "acme/backend"),
    ("https://github.com/acme/backend.git", "acme/backend"),
    ("https://github.com/acme/backend", "acme/backend"),
    ("ssh://git@github.com/acme/backend.git", "acme/backend"),
    ("https://gitlab.com/acme/backend.git", None),
])
def test_github_slug(component, url, slug):
    _git(component, "remote", "set-url", "origin", url)
    assert drift.github_slug(component) == slug


# --------------------------------------------------------------------------- #
# the command
# --------------------------------------------------------------------------- #


def _argv(repo, component, *extra):
    return ["drift", "check", "--specs-repo", str(repo), "--specs-ref", "HEAD",
            "--repo", str(component), *extra]


def test_exit_0_when_clean(specs, component, capsys):
    repo, _ = specs
    assert cli.main(_argv(repo, component)) == 0
    assert "ok: every generated group is current" in capsys.readouterr().out


def test_exit_1_when_behind_with_text_report(specs, component, capsys):
    repo, _ = specs
    _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})
    assert cli.main(_argv(repo, component, "--input", "api/specs/v3")) == 1
    out = capsys.readouterr().out
    assert "behind" in out and "api/specs/v3/a.yaml" in out
    assert "2 group(s) behind, 0 unknown" in out


def test_exit_1_when_unknown(specs, tmp_path):
    repo, _ = specs
    comp = _init(tmp_path / "app")
    _commit(comp, {"gen-src/specfuse-stamp.App.json": _stamp("App", "f" * 40)})
    assert cli.main(_argv(repo, comp)) == 1


def test_covered_groups_exit_0(specs, component, capsys):
    repo, _ = specs
    _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})
    prs = [{"number": 9, "title": "Regenerate", "files": [
        {"path": "Domain/gen-src/specfuse-stamp.Domain.json"}]}]
    rc = drift.main(["check", "--specs-repo", str(repo), "--specs-ref", "HEAD",
                     "--repo", str(component), "--covered-by-open-prs"],
                    list_open_prs=lambda slug: prs)
    assert rc == 0
    assert "regeneration in flight in #9" in capsys.readouterr().out


def test_json_shape(specs, component, capsys):
    repo, base = specs
    _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})
    assert cli.main(_argv(repo, component, "--input", "api/specs/v3",
                          "--generator-version", "0.31.0", "--json")) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False
    assert data["specs_ref"] == "HEAD"
    assert data["specs_head"] == _git(repo, "rev-parse", "HEAD")
    assert data["inputs"] == ["api/specs/v3"]
    assert data["generator_version"] == "0.31.0"
    assert data["summary"] == {"current": 0, "behind": 2, "unknown": 0, "covered": 0}
    assert data["warnings"] == []
    [r] = data["repos"]
    assert r["repo"] == str(component) and r["ref"] == "HEAD" and r["github"] == "acme/backend"
    api = next(g for g in r["groups"] if g["group"] == "API")
    assert api == {"group": "API", "stamp": "Api/gen-src/specfuse-stamp.API.json",
                   "generator_version": "0.31.0", "specs_commit": base, "status": "behind",
                   "reasons": api["reasons"], "changed_inputs": 1,
                   "changed_sample": ["api/specs/v3/a.yaml"], "covered_by": None,
                   "covering_pr": None}


def test_several_repos(specs, component, tmp_path, capsys):
    repo, base = specs
    other = _init(tmp_path / "app")
    _commit(other, {"gen-src/specfuse-stamp.App.json": _stamp("App", base, "0.30.0")})
    rc = cli.main(_argv(repo, component, "--repo", str(other), "--generator-version",
                        "0.31.0", "--json"))
    assert rc == 1
    data = json.loads(capsys.readouterr().out)
    assert [r["repo"] for r in data["repos"]] == [str(component), str(other)]
    assert data["summary"]["behind"] == 1 and data["summary"]["current"] == 2


@pytest.mark.parametrize("extra", [
    ["--specs-ref", "origin/main"],          # not fetched
    ["--input", "api/specs/v9"],             # no such input
])
def test_usage_errors_exit_2(specs, component, extra, capsys):
    repo, _ = specs
    argv = ["drift", "check", "--specs-repo", str(repo), "--repo", str(component)]
    if "--specs-ref" not in extra:
        argv += ["--specs-ref", "HEAD"]
    assert cli.main(argv + extra) == 2
    assert "error:" in capsys.readouterr().err


def test_a_path_that_is_not_a_repo_exits_2(specs, tmp_path):
    repo, _ = specs
    assert cli.main(["drift", "check", "--specs-repo", str(repo), "--specs-ref", "HEAD",
                     "--repo", str(tmp_path / "nope")]) == 2
    assert cli.main(["drift", "check", "--specs-repo", str(tmp_path / "nope"),
                     "--repo", str(repo)]) == 2


def test_a_repo_without_stamps_is_noted(specs, tmp_path, capsys):
    repo, _ = specs
    bare = _init(tmp_path / "empty")
    _commit(bare, {"README.md": "x\n"})
    assert cli.main(_argv(repo, bare)) == 0
    assert "note: no specfuse-stamp.*.json at HEAD" in capsys.readouterr().out


def test_it_writes_nothing(specs, component):
    repo, _ = specs
    _commit(repo, {"api/specs/v3/a.yaml": "a: 2\n"})
    before = [_git(r, "status", "--porcelain", "--ignored") + _git(r, "for-each-ref")
              for r in (repo, component)]
    cli.main(_argv(repo, component))
    after = [_git(r, "status", "--porcelain", "--ignored") + _git(r, "for-each-ref")
             for r in (repo, component)]
    assert before == after
