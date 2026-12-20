"""Where a dispatched feature runs (#154).

The runner records `feature_dispatched {repo, worktree, branch, feature_dir?}` when it
starts a feature's loop, once per place. `locate.feature_location()` finds a feature's
worktree from the orchestration repo alone: that event first, then
`git worktree list` of the component checkout matched on the feature branch (which also
finds hand-made worktrees such as `.runner/` ones), then the last event marked gone.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from specfuse.orchestrator import locate, paths, poller, runner, validate_event

INIT = "INIT-2026-0036"
BRANCH = f"feat/{INIT}-F02-banking-change-requests"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def workspace(tmp_path):
    """`<root>/Backend` (main checkout on main) + a hand-made `.runner/` worktree on the
    feature branch, carrying the loop feature folder."""
    root = tmp_path / "root"
    repo = root / "Backend"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init")
    _git(repo, "branch", BRANCH)
    wt = root / ".runner" / "Backend-0036-F02"
    _git(repo, "worktree", "add", "-q", str(wt), BRANCH)
    (wt / ".specfuse" / "features" / f"{INIT}-F02-banking-change-requests").mkdir(parents=True)
    # a stale copy of the folder in the main checkout must not be picked
    (repo / ".specfuse" / "features" / f"{INIT}-F02-banking-change-requests").mkdir(parents=True)
    return root, repo, wt


def _event(worktree: str, branch: str = BRANCH, ts: str = "2026-12-19T10:00:00Z") -> dict:
    return {"timestamp": ts, "correlation_id": f"{INIT}/F02", "event_type": "feature_dispatched",
            "source": "pm", "source_version": "1.0.0",
            "payload": {"repo": "acme/Backend", "worktree": worktree, "branch": branch}}


# --------------------------------------------------------------------------- #
# locate
# --------------------------------------------------------------------------- #


def test_parse_worktree_porcelain():
    text = ("worktree /a\nHEAD 1\nbranch refs/heads/main\n\n"
            "worktree /b\nHEAD 2\ndetached\n\n"
            f"worktree /c\nHEAD 3\nbranch refs/heads/{BRANCH}\n")
    assert locate.parse_worktree_porcelain(text) == [
        {"path": "/a", "branch": "main"},
        {"path": "/b", "branch": None},
        {"path": "/c", "branch": BRANCH},
    ]


def test_git_fallback_finds_hand_made_worktree(workspace):
    root, _repo, wt = workspace
    loc = locate.feature_location([], root, "acme/Backend", INIT, "F02")
    assert Path(loc.pop("worktree")).resolve() == wt.resolve()
    assert loc == {"repo": "acme/Backend", "branch": BRANCH, "source": "git_worktree", "exists": True}


def test_event_wins_when_its_worktree_exists(workspace, tmp_path):
    root, _repo, _wt = workspace
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    loc = locate.feature_location([_event(str(elsewhere))], root, "acme/Backend", INIT, "F02")
    assert loc["source"] == "event"
    assert loc["worktree"] == str(elsewhere)
    assert loc["exists"] is True


def test_latest_event_wins():
    events = [_event("/old", ts="2026-12-19T10:00:00Z"), _event("/new", ts="2026-12-19T11:00:00Z")]
    assert locate.last_dispatch(events, INIT, "F02")["worktree"] == "/new"


def test_gone_event_falls_back_to_git(workspace):
    root, _repo, wt = workspace
    loc = locate.feature_location([_event("/gone")], root, "acme/Backend", INIT, "F02")
    assert loc["source"] == "git_worktree"
    assert Path(loc["worktree"]).resolve() == wt.resolve()


def test_gone_event_reported_when_nothing_else(tmp_path):
    loc = locate.feature_location([_event("/gone")], tmp_path, "acme/Backend", INIT, "F02")
    assert loc["source"] == "event"
    assert loc["exists"] is False


def test_undispatched_feature_has_no_location(workspace):
    root, _repo, _wt = workspace
    assert locate.feature_location([], root, "acme/Backend", INIT, "F03") is None


def test_feature_dir_is_the_copy_on_the_feature_branch(workspace):
    _root, _repo, wt = workspace
    d = locate.feature_dir(wt, INIT, "F02")
    assert d is not None and d.parent.parent.parent == wt


def test_git_worktrees_of_a_non_repo_is_empty(tmp_path):
    assert locate.git_worktrees(tmp_path / "missing") == []
    assert locate.git_worktrees(tmp_path) == []


# --------------------------------------------------------------------------- #
# runner records the dispatch
# --------------------------------------------------------------------------- #


@pytest.fixture
def state_root(tmp_path, monkeypatch):
    root = tmp_path / "state"
    (root / "events").mkdir(parents=True)
    monkeypatch.setattr(paths, "state_root", lambda: root)
    monkeypatch.setattr(poller, "pm_version", lambda: "1.0.0")
    return root


def _log(state_root: Path) -> list[dict]:
    path = state_root / "events" / f"{INIT}.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()] if path.is_file() else []


def test_runner_records_dispatch_once_per_place(workspace, state_root):
    _root, _repo, wt = workspace
    fdir = locate.feature_dir(wt, INIT, "F02")
    assert runner.record_dispatch(INIT, "acme/Backend", "F02", wt, fdir, dry_run=False) is True
    assert runner.record_dispatch(INIT, "acme/Backend", "F02", wt, fdir, dry_run=False) is False
    log = _log(state_root)
    assert len(log) == 1
    ev = log[0]
    assert ev["event_type"] == "feature_dispatched"
    assert ev["correlation_id"] == f"{INIT}/F02"
    assert ev["payload"] == {"repo": "acme/Backend", "worktree": str(wt.resolve()),
                             "branch": BRANCH,
                             "feature_dir": f".specfuse/features/{INIT}-F02-banking-change-requests"}


def test_runner_records_again_when_the_place_changes(workspace, state_root, tmp_path):
    root, repo, wt = workspace
    assert runner.record_dispatch(INIT, "acme/Backend", "F02", wt, None, dry_run=False)
    _git(repo, "worktree", "remove", "--force", str(wt))
    wt2 = root / "Backend-wt" / f"{INIT}-F02"
    _git(repo, "worktree", "add", "-q", str(wt2), BRANCH)
    assert runner.record_dispatch(INIT, "acme/Backend", "F02", wt2, None, dry_run=False)
    assert [e["payload"]["worktree"] for e in _log(state_root)] == [str(wt.resolve()), str(wt2.resolve())]


def test_runner_skips_checkout_not_on_feature_branch(workspace, state_root):
    _root, repo, _wt = workspace
    assert runner.record_dispatch(INIT, "acme/Backend", "F02", repo, None, dry_run=False) is False
    assert _log(state_root) == []


def test_runner_dry_run_writes_nothing(workspace, state_root):
    _root, _repo, wt = workspace
    assert runner.record_dispatch(INIT, "acme/Backend", "F02", wt, None, dry_run=True) is True
    assert _log(state_root) == []


# --------------------------------------------------------------------------- #
# schema
# --------------------------------------------------------------------------- #


def test_payload_schema_accepts_runner_payload(workspace):
    _root, _repo, wt = workspace
    v = validate_event.load_per_type_validator("feature_dispatched")
    payload = locate.dispatch_payload("acme/Backend", wt, BRANCH, locate.feature_dir(wt, INIT, "F02"))
    assert list(v.iter_errors(payload)) == []


@pytest.mark.parametrize("payload", [
    {"repo": "acme/Backend", "worktree": "relative/path", "branch": BRANCH},
    {"repo": "Backend", "worktree": "/abs", "branch": BRANCH},
    {"repo": "acme/Backend", "worktree": "/abs"},
    {"repo": "acme/Backend", "worktree": "/abs", "branch": BRANCH, "extra": 1},
])
def test_payload_schema_rejects(payload):
    v = validate_event.load_per_type_validator("feature_dispatched")
    assert list(v.iter_errors(payload))


def test_envelope_admits_feature_dispatched(tmp_path):
    path = tmp_path / "e.jsonl"
    path.write_text(json.dumps(_event("/abs")) + "\n")
    assert validate_event.validate(path) == []
