"""`specfuse runner --dry-run` must not create git worktrees (#121).

`main()` called `feature_worktree()` for every adopted implementation feature
regardless of `--dry-run`; when the feature branch existed and no worktree held
it, that ran `git worktree add` — a write the `--dry-run` help promises not to make.
"""

from __future__ import annotations

import subprocess

import pytest

from specfuse.orchestrator import runner

CID = "INIT-2026-0012"
FID = "F08"
BRANCH = f"feat/{CID}-{FID}-week"


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repos_root(tmp_path):
    """A component checkout on main with an existing, un-worktree'd feature branch."""
    root = tmp_path / "repos"
    repo = root / "Backend"
    (repo / ".specfuse" / "features").mkdir(parents=True)
    _git(repo, "init", "--quiet", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / ".specfuse" / "VERSION").write_text("0.35.0\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "--quiet", "-m", "init")
    _git(repo, "branch", BRANCH)
    return root


def _worktrees(repos_root):
    out = subprocess.run(["git", "-C", str(repos_root / "Backend"), "worktree", "list", "--porcelain"],
                         check=True, capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line.startswith("worktree ")]


def test_feature_worktree_dry_run_reports_without_creating(repos_root, capsys):
    before = _worktrees(repos_root)
    path, status = runner.feature_worktree(repos_root, "acme/Backend", CID, FID, dry_run=True)
    assert (path, status) == (None, "dry_run")
    assert _worktrees(repos_root) == before
    assert not (repos_root / "Backend-wt").exists()
    assert f"would create {repos_root / 'Backend-wt' / f'{CID}-{FID}'} on {BRANCH}" in capsys.readouterr().out


def test_feature_worktree_still_creates_outside_dry_run(repos_root):
    path, status = runner.feature_worktree(repos_root, "acme/Backend", CID, FID)
    assert status == "worktree"
    assert path == repos_root / "Backend-wt" / f"{CID}-{FID}"
    assert len(_worktrees(repos_root)) == 2


def test_runner_main_dry_run_leaves_worktrees_unchanged(repos_root, tmp_path, monkeypatch):
    registry = tmp_path / f"{CID}.md"
    registry.write_text(
        "---\n"
        f"correlation_id: {CID}\n"
        "involved_repos: [acme/Backend]\n"
        "feature_graph:\n"
        f"  - {{id: {FID}, type: implementation, assigned_repo: acme/Backend, depends_on: []}}\n"
        "---\n"
    )
    monkeypatch.setattr(runner, "self_provision_if_stale", lambda *a, **k: None)
    monkeypatch.setattr(runner, "run_poller", lambda *a, **k: 0)
    monkeypatch.setattr(runner.poller, "_loop_module_available", lambda module: True)
    monkeypatch.setattr(runner.sys, "argv", ["runner", "--feature", str(registry), "--dry-run",
                                             "--repos-root", str(repos_root)])
    before = _worktrees(repos_root)
    assert runner.main() == 0
    assert _worktrees(repos_root) == before
    assert not (repos_root / "Backend-wt").exists()
