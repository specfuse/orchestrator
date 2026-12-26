"""Typed external blockers on `next_step.blocked_by` (#206).

A step can wait for something outside the initiative graph: an issue, a pull request or a
release in another repo. `blocked_by` names each one as `{ref, kind, until, note?}`;
`blocking_on` stays the prose summary. `specfuse pm status` lists them (and evaluates them
with `--github`), and the poller hands the step back to the PM once every one has cleared,
moving them to `blocked_by_cleared` and raising a `needs_human` notice. A `gh` failure
leaves the registry unchanged.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from specfuse.orchestrator import blockers, herdr, poller, status, validate_event, validate_frontmatter

REGISTRY = """---
correlation_id: INIT-2026-0042
state: in_progress
involved_repos:
  - acme/api
autonomy_default: review
next_step:
  summary: "Regenerate F03 once the generator fix ships"
  owner: component-loop
  owner_repo: acme/api
  blocking_on: "acme/generator#4025, its fix PR #4031 and release 0.32"
{blocked_by}  updated: "2026-12-19"
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
---

# Fixture initiative
"""

BLOCKED_BY = """  blocked_by:
    - ref: acme/generator#4025
      kind: issue
      until: closed
    - ref: acme/generator#4031
      kind: pr
      until: merged
      note: "the fix"
    - ref: "acme/generator@0.32.*"
      kind: release
      until: published
"""


def _write(root: Path, blocked_by: str = BLOCKED_BY) -> Path:
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True, exist_ok=True)
    path = root / "features" / "INIT-2026-0042.md"
    path.write_text(REGISTRY.format(blocked_by=blocked_by), encoding="utf-8")
    return path


def _fm(path: Path) -> dict:
    return validate_frontmatter.extract_frontmatter(path.read_text(encoding="utf-8"), str(path))


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #


def test_blocked_by_validates(tmp_path):
    assert validate_frontmatter.check(_write(tmp_path)) == ([], [])


def test_registry_without_blockers_still_validates(tmp_path):
    assert validate_frontmatter.validate(_write(tmp_path, blocked_by="")) == []


@pytest.mark.parametrize("item", [
    {"ref": "acme/gen#1", "kind": "issue", "until": "closed"},
    {"ref": "acme/gen#1", "kind": "pr", "until": "merged"},
    {"ref": "acme/gen#1", "kind": "pr", "until": "closed"},
    {"ref": "acme/gen@0.32.0", "kind": "release", "until": "published"},
    {"ref": "acme/gen@v1.*", "kind": "release", "until": "published", "note": "n"},
])
def test_kind_until_pairs_accepted(item):
    step = {"summary": "s", "owner": "pm-agent", "updated": "2026-12-19", "blocked_by": [item]}
    fm = {"correlation_id": "INIT-2026-0042", "state": "in_progress", "involved_repos": ["acme/api"],
          "autonomy_default": "review", "feature_graph": [], "next_step": step}
    assert validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "x") == []


@pytest.mark.parametrize(("item", "needle"), [
    ({"ref": "acme/gen#1", "kind": "issue", "until": "merged"}, "does not fit kind `issue`"),
    ({"ref": "acme/gen#1", "kind": "issue", "until": "published"}, "does not fit kind `issue`"),
    ({"ref": "acme/gen#1", "kind": "pr", "until": "published"}, "does not fit kind `pr`"),
    ({"ref": "acme/gen#1", "kind": "release", "until": "published"}, "does not fit kind `release`"),
    ({"ref": "acme/gen@1.0", "kind": "release", "until": "closed"}, "does not fit kind `release`"),
    ({"ref": "acme/gen@1.0", "kind": "issue", "until": "closed"}, "does not fit kind `issue`"),
    ({"ref": "gen#1", "kind": "pr", "until": "merged"}, "does not fit kind `pr`"),
    ({"ref": "acme/gen#1", "kind": "commit", "until": "closed"}, "is not one of"),
    ({"ref": "acme/gen#1", "kind": "issue"}, "'until' is a required property"),
    ({"ref": "acme/gen#1", "kind": "issue", "until": "closed", "owner": "x"}, "unexpected"),
])
def test_bad_blockers_are_errors_with_a_clear_message(item, needle):
    step = {"summary": "s", "owner": "pm-agent", "updated": "2026-12-19", "blocked_by": [item]}
    fm = {"correlation_id": "INIT-2026-0042", "state": "in_progress", "involved_repos": ["acme/api"],
          "autonomy_default": "review", "feature_graph": [], "next_step": step}
    errors = validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "x")
    assert errors and any(needle in e for e in errors), errors


def test_empty_blocked_by_is_an_error(tmp_path):
    assert validate_frontmatter.validate(_write(tmp_path, blocked_by="  blocked_by: []\n"))


def test_cleared_entries_need_cleared_at(tmp_path):
    cleared = ("  blocked_by_cleared:\n    - ref: acme/gen#1\n      kind: issue\n      until: closed\n")
    assert validate_frontmatter.validate(_write(tmp_path, blocked_by=cleared))
    ok = cleared + '      cleared_at: "2026-12-20T10:00:00Z"\n      evidence: "closed"\n'
    assert validate_frontmatter.validate(_write(tmp_path, blocked_by=ok)) == []


def test_feature_state_changed_snapshot_accepts_blockers_and_history():
    validator = validate_event.load_per_type_validator("feature_state_changed")
    step = {"summary": "s", "owner": "pm-agent", "updated": "2026-12-19",
            "blocked_by": [{"ref": "acme/gen#1", "kind": "issue", "until": "closed"}],
            "blocked_by_cleared": [{"ref": "acme/gen#2", "kind": "pr", "until": "merged",
                                    "cleared_at": "2026-12-20T10:00:00Z", "evidence": "merged"}]}
    payload = {"from_state": "generating", "to_state": "in_progress", "trigger": "t", "next_step": step}
    assert list(validator.iter_errors(payload)) == []
    step["blocked_by"][0]["until"] = "merged"
    assert list(validator.iter_errors(payload))


# --------------------------------------------------------------------------- #
# Evaluating through gh
# --------------------------------------------------------------------------- #


class FakeGh:
    """Answers `gh` the way GitHub would, from a table; records every call."""

    def __init__(self, *, issues=None, prs=None, releases=None, tags=None, fail=()):
        self.issues = issues or {}
        self.prs = prs or {}
        self.releases = releases or {}
        self.tags = tags or {}
        self.fail = set(fail)
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if args[0] in ("issue", "pr"):
            key = f"{args[args.index('--repo') + 1]}#{args[2]}"
            if key in self.fail:
                raise blockers.BlockerError(f"gh {args[0]} view failed: HTTP 502")
            return json.dumps((self.issues if args[0] == "issue" else self.prs)[key])
        path = next(a for a in args if a.startswith("repos/"))
        repo = "/".join(path.split("/")[1:3])
        if repo in self.fail:
            raise blockers.BlockerError("gh api failed: HTTP 502")
        if path.endswith("/releases"):
            return "".join(json.dumps(r) + "\n" for r in self.releases.get(repo, []))
        prefix = path.split("/tags/", 1)[1]
        return "".join(json.dumps(f"refs/tags/{t}") + "\n"
                       for t in self.tags.get(repo, []) if t.startswith(prefix))


def _all_cleared() -> FakeGh:
    return FakeGh(
        issues={"acme/generator#4025": {"state": "CLOSED", "closedAt": "2026-12-20T10:00:00Z"}},
        prs={"acme/generator#4031": {"state": "MERGED", "mergedAt": "2026-12-21T10:00:00Z"}},
        releases={"acme/generator": [
            {"tag_name": "v0.32.0-rc1", "draft": False, "prerelease": True, "published_at": "x"},
            {"tag_name": "v0.32.0", "draft": False, "prerelease": False,
             "published_at": "2026-12-22T10:00:00Z"},
        ]},
    )


@pytest.mark.parametrize(("pattern", "tag", "ok"), [
    ("0.32.*", "v0.32.0", True),
    ("0.32.*", "0.32.1", True),
    ("0.32.*", "0.33.0", False),
    ("0.32.*", "v0.32.0-rc1", False),
    ("0.32.0-rc*", "v0.32.0-rc1", True),
    ("v0.32.*", "v0.32.4", True),
    ("0.32.0", "v0.32.0", True),
    ("0.32.0", "0.32.01", False),
])
def test_release_matches(pattern, tag, ok):
    assert blockers.release_matches(pattern, tag) is ok


def test_evaluate_all_cleared():
    step = yaml.safe_load(BLOCKED_BY)["blocked_by"]
    results = blockers.evaluate(step, _all_cleared())
    assert [r["status"] for r in results] == ["cleared"] * 3
    assert results[0]["detail"] == "closed 2026-12-20T10:00:00Z"
    assert results[1]["detail"] == "merged 2026-12-21T10:00:00Z"
    assert results[2]["detail"] == "release v0.32.0 published 2026-12-22T10:00:00Z"


def test_release_falls_back_to_tags_and_skips_drafts():
    gh = FakeGh(releases={"acme/gen": [{"tag_name": "v0.32.0", "draft": True, "prerelease": False}]},
                tags={"acme/gen": ["v0.31.9", "v0.32.2"]})
    [r] = blockers.evaluate([{"ref": "acme/gen@0.32.*", "kind": "release", "until": "published"}], gh)
    assert (r["status"], r["detail"]) == ("cleared", "tag v0.32.2")
    asked = [a for a in gh.calls if any("matching-refs" in x for x in a)]
    assert {next(x for x in a if "matching-refs" in x) for a in asked} == {
        "repos/acme/gen/git/matching-refs/tags/0.32.", "repos/acme/gen/git/matching-refs/tags/v0.32."}


def test_open_states():
    gh = FakeGh(issues={"acme/gen#1": {"state": "OPEN"}},
                prs={"acme/gen#2": {"state": "CLOSED", "closedAt": "t"}, "acme/gen#3": {"state": "OPEN"}},
                releases={"acme/gen": []})
    results = blockers.evaluate([
        {"ref": "acme/gen#1", "kind": "issue", "until": "closed"},
        {"ref": "acme/gen#2", "kind": "pr", "until": "merged"},
        {"ref": "acme/gen#3", "kind": "pr", "until": "closed"},
        {"ref": "acme/gen@9.*", "kind": "release", "until": "published"},
    ], gh)
    assert [r["status"] for r in results] == ["open"] * 4
    assert "closed without merging" in results[1]["detail"]


def test_pr_until_closed_clears_on_an_unmerged_close():
    gh = FakeGh(prs={"acme/gen#2": {"state": "CLOSED", "closedAt": "2026-12-20T00:00:00Z"}})
    [r] = blockers.evaluate([{"ref": "acme/gen#2", "kind": "pr", "until": "closed"}], gh)
    assert r["status"] == "cleared"


def test_gh_failure_is_an_error_result_not_an_exception():
    gh = FakeGh(fail={"acme/gen#1"})
    [r] = blockers.evaluate([{"ref": "acme/gen#1", "kind": "issue", "until": "closed"}], gh)
    assert r["status"] == "error" and "502" in r["detail"]


def test_real_gh_wrapper_builds_the_commands(monkeypatch):
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout='{"state": "CLOSED", "closedAt": "t"}', stderr="")

    monkeypatch.setattr(blockers.subprocess, "run", fake_run)
    [r] = blockers.evaluate([{"ref": "acme/gen#7", "kind": "issue", "until": "closed"}])
    assert r["status"] == "cleared"
    assert seen == [["gh", "issue", "view", "7", "--repo", "acme/gen", "--json", "state,closedAt"]]


def test_real_gh_wrapper_reports_a_non_zero_exit(monkeypatch):
    monkeypatch.setattr(blockers.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, stdout="", stderr="HTTP 404"))
    [r] = blockers.evaluate([{"ref": "acme/gen#7", "kind": "issue", "until": "closed"}])
    assert r["status"] == "error" and "HTTP 404" in r["detail"]


# --------------------------------------------------------------------------- #
# specfuse pm status
# --------------------------------------------------------------------------- #


def _status_json(root: Path, capsys, *args: str) -> dict:
    assert status.main(["--state-root", str(root), "--repos-root", str(root.parent), "--json", *args]) == 0
    return json.loads(capsys.readouterr().out)


def test_status_offline_lists_blockers_unchecked_and_calls_no_gh(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    _write(root)
    monkeypatch.setattr(blockers, "gh", lambda args: pytest.fail(f"gh called offline: {args}"))
    [init] = _status_json(root, capsys)["initiatives"]
    assert [b["status"] for b in init["blockers"]] == ["unchecked"] * 3
    assert init["blockers"][1] == {"ref": "acme/generator#4031", "kind": "pr", "until": "merged",
                                   "note": "the fix", "feature": None, "status": "unchecked",
                                   "detail": None}
    assert init["next_step"]["blocked_by"][0]["ref"] == "acme/generator#4025"
    assert status.main(["--state-root", str(root), "--repos-root", str(root.parent)]) == 0
    assert "blocked by acme/generator#4031 (pr until merged): unchecked" in capsys.readouterr().out


def test_status_github_evaluates_blockers(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    _write(root)
    monkeypatch.setattr(status, "_github_labels", lambda fm, path: {})
    gh = _all_cleared()
    gh.prs["acme/generator#4031"] = {"state": "OPEN"}
    monkeypatch.setattr(blockers, "gh", gh)
    [init] = _status_json(root, capsys, "--github")["initiatives"]
    assert [b["status"] for b in init["blockers"]] == ["cleared", "open", "cleared"]
    assert status.main(["--state-root", str(root), "--repos-root", str(root.parent), "--github"]) == 0
    out = capsys.readouterr().out
    assert "blocked by acme/generator#4031 (pr until merged): open — pull request open" in out


def test_status_without_blockers_has_an_empty_list(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    _write(root, blocked_by="")
    assert _status_json(root, capsys)["initiatives"][0]["blockers"] == []


# --------------------------------------------------------------------------- #
# The poller's watch
# --------------------------------------------------------------------------- #


@pytest.fixture
def registry(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    path = _write(root)
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    return path


def test_poller_hands_the_step_back_once_every_blocker_cleared(registry, capsys):
    init = poller.load_initiative(registry)
    assert poller.watch_blockers(init, dry_run=False, run=_all_cleared()) is True
    out = capsys.readouterr().out
    assert "notice: every external blocker of INIT-2026-0042 has cleared" in out

    assert validate_frontmatter.check(registry) == ([], [])
    step = _fm(registry)["next_step"]
    assert step["owner"] == "pm-agent"
    assert "owner_repo" not in step and "blocking_on" not in step and "blocked_by" not in step
    assert step["summary"].startswith("Blockers cleared (acme/generator#4025, acme/generator#4031, "
                                      "acme/generator@0.32.*); PM to pick up: Regenerate F03")
    assert "blocked_by_cleared" not in step  # kept in the root history block
    cleared = _fm(registry)["history"]["blocked_by_cleared"]
    assert [c["ref"] for c in cleared] == ["acme/generator#4025", "acme/generator#4031",
                                           "acme/generator@0.32.*"]
    assert all(c["cleared_at"].endswith("Z") for c in cleared)
    assert cleared[1]["note"] == "the fix"
    assert cleared[2]["evidence"] == "release v0.32.0 published 2026-12-22T10:00:00Z"
    [notice] = step["needs_human"]
    assert notice["id"] == "blockers-cleared" and notice["level"] == "stops"
    # the notice is what Herdr shows
    view = herdr.initiative_view(registry, registry.parent.parent)
    assert herdr.rollup(view) == herdr.BLOCKED


def test_poller_leaves_the_registry_alone_while_a_blocker_is_open(registry):
    before = registry.read_bytes()
    gh = _all_cleared()
    gh.issues["acme/generator#4025"] = {"state": "OPEN"}
    assert poller.watch_blockers(poller.load_initiative(registry), dry_run=False, run=gh) is False
    assert registry.read_bytes() == before


def test_a_gh_failure_leaves_the_registry_unchanged(registry, capsys):
    before = registry.read_bytes()
    gh = _all_cleared()
    gh.fail.add("acme/generator")  # the release lookup fails; the other two cleared
    assert poller.watch_blockers(poller.load_initiative(registry), dry_run=False, run=gh) is False
    assert registry.read_bytes() == before
    assert "registry left unchanged" in capsys.readouterr().out


def test_dry_run_writes_nothing(registry, capsys):
    before = registry.read_bytes()
    assert poller.watch_blockers(poller.load_initiative(registry), dry_run=True, run=_all_cleared()) is True
    assert registry.read_bytes() == before
    assert "[dry-run] would hand the next step to pm-agent" in capsys.readouterr().out


def test_a_write_that_would_not_validate_is_rolled_back(registry, monkeypatch, capsys):
    before = registry.read_bytes()

    def invalid(path):
        raise RuntimeError("frontmatter validation failed")

    monkeypatch.setattr(poller, "_validate_frontmatter", invalid)
    assert poller.watch_blockers(poller.load_initiative(registry), dry_run=False, run=_all_cleared()) is False
    assert registry.read_bytes() == before
    assert "registry left unchanged" in capsys.readouterr().out


def test_no_blockers_means_no_gh_call(registry):
    registry.write_text(REGISTRY.format(blocked_by=""), encoding="utf-8")
    assert poller.watch_blockers(poller.load_initiative(registry), dry_run=False,
                                 run=lambda args: pytest.fail("gh called")) is False


def test_history_and_notice_ids_accumulate(registry):
    step = _fm(registry)["next_step"]
    step["blocked_by_cleared"] = [{"ref": "acme/old#1", "kind": "issue", "until": "closed",
                                   "cleared_at": "2026-12-01T00:00:00Z"}]
    step["needs_human"] = [{"id": "blockers-cleared", "what": "w", "level": "call",
                            "since": "2026-12-01T00:00:00Z"}]
    results = blockers.evaluate(step["blocked_by"], _all_cleared())
    new = poller.handed_back_step("INIT-2026-0042", step, results, now="2026-12-26T00:00:00Z",
                                  today="2026-12-26")
    assert [c["ref"] for c in new["blocked_by_cleared"]][0] == "acme/old#1"
    assert len(new["blocked_by_cleared"]) == 4
    assert [n["id"] for n in new["needs_human"]] == ["blockers-cleared", "blockers-cleared-2"]


def test_run_pass_runs_the_watch(registry, monkeypatch):
    called = []
    monkeypatch.setattr(poller, "hydrate_from_github", lambda init: None)
    monkeypatch.setattr(poller, "reconcile_label_history", lambda init, version, dry_run: 0)
    monkeypatch.setattr(poller, "progress_initiative", lambda init, dry_run, version: None)
    monkeypatch.setattr(poller, "refresh_feature_table", lambda init, dry_run: None)
    monkeypatch.setattr(poller, "watch_blockers", lambda init, dry_run: called.append(dry_run))
    poller.run_pass(poller.load_initiative(registry), poller.StubDispatch(), dry_run=True)
    assert called == [True]


def test_a_transition_keeps_the_history(registry, monkeypatch):
    step = _fm(registry)["next_step"]
    step.pop("blocked_by")
    step["blocked_by_cleared"] = [{"ref": "acme/old#1", "kind": "issue", "until": "closed",
                                   "cleared_at": "2026-12-01T00:00:00Z"}]
    poller.write_next_step(registry, step)
    init = poller.load_initiative(registry)
    monkeypatch.setattr(poller, "emit_event", lambda init, event, dry_run: None)
    poller.transition_initiative(init, "in_progress", "blocked", "t", dry_run=False, version="1.0.0")
    new = _fm(registry)["next_step"]
    assert new["owner"] == "human"
    assert _fm(registry)["history"]["blocked_by_cleared"] == step["blocked_by_cleared"]


def test_closing_the_initiative_keeps_the_history(registry, monkeypatch):
    """next_step is removed at done; the cleared blockers it recorded are not (#212 follow-up)."""
    step = _fm(registry)["next_step"]
    step.pop("blocked_by")
    step["blocked_by_cleared"] = [{"ref": "acme/old#1", "kind": "issue", "until": "closed",
                                   "cleared_at": "2026-12-01T00:00:00Z"}]
    poller.write_next_step(registry, step)
    init = poller.load_initiative(registry)
    monkeypatch.setattr(poller, "emit_event", lambda init, event, dry_run: None)
    poller.transition_initiative(init, "in_progress", "done", "all_tasks_done", dry_run=False,
                                 version="1.0.0")
    fm = _fm(registry)
    assert "next_step" not in fm
    assert fm["history"]["blocked_by_cleared"] == step["blocked_by_cleared"]
    assert validate_frontmatter.check(registry) == ([], [])


def test_next_step_writer_keeps_every_field_and_reads_back_unchanged():
    import datetime as dt

    step = {
        "summary": 'Wait: "quoted" \\ and\na second line — é 😀', "owner": "pm-agent",
        "updated": dt.date(2026, 12, 19),
        "blocked_by": [{"ref": "acme/gen@0.32.*", "kind": "release", "until": "published"}],
        "future_field": {"nested": ["a", "b"]},
    }
    parsed = yaml.safe_load(poller._yaml_dump_block(step))["next_step"]
    assert parsed == {**step, "updated": "2026-12-19"}
