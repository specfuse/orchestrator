"""`init --all` installs the loop scaffold from the installed package (#118).

Loop 0.35 ships its scaffold in the `specfuse` package (`specfuse init`); the loop
repo's `init.sh` is a shim that execs `specfuse init|upgrade`. `init --all` still
required a sibling loop *checkout* and shelled out to its `init.sh`, so on a pipx
install with no loop clone it skipped the loop kit ("loop init.sh not found"), and
with one it ran a full `specfuse upgrade` — a second orchestrator overlay plus a
self-upgrade of the installed suite in the middle of `init`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from specfuse.orchestrator import init


@pytest.fixture
def state(tmp_path, monkeypatch):
    """Orchestration state repo listing one component, its checkout, and no loop clone."""
    sroot = tmp_path / "orchestrator"
    (sroot / "project" / "repos").mkdir(parents=True)
    (sroot / "project" / "repos" / "backend.md").write_text("**Repo:** `acme/Backend`\n")
    (tmp_path / "Backend").mkdir()
    assert not (tmp_path / "loop").exists()
    monkeypatch.setattr(init.paths, "state_root", lambda: sroot)
    installs = []
    monkeypatch.setattr(init, "install_into", lambda target, repo, doc, upgrade, dry: installs.append((target, repo)))
    calls = []

    class _R:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return _R()

    monkeypatch.setattr(init.subprocess, "run", fake_run)
    return tmp_path, calls, installs


def _main(monkeypatch, *argv):
    monkeypatch.setattr(init.sys, "argv", ["init", "--all", *argv])
    return init.main()


def test_all_scaffolds_the_loop_from_the_package_without_a_loop_checkout(state, monkeypatch):
    root, calls, installs = state
    monkeypatch.setattr(init, "_specfuse_command", lambda: ["specfuse"], raising=False)
    assert _main(monkeypatch, "--repos-root", str(root)) == 0
    assert calls == [["specfuse", "init", str(root / "Backend"), "--components", "loop", "--no-self-upgrade"]]
    assert installs == [("component", root / "Backend")]


def test_all_dry_run_previews_the_loop_scaffold(state, monkeypatch):
    root, calls, _ = state
    monkeypatch.setattr(init, "_specfuse_command", lambda: ["specfuse"], raising=False)
    assert _main(monkeypatch, "--repos-root", str(root), "--dry-run") == 0
    assert calls == [["specfuse", "init", str(root / "Backend"), "--components", "loop",
                      "--no-self-upgrade", "--dry-run"]]


def test_all_without_the_umbrella_skips_the_loop_with_install_advice(state, monkeypatch, capsys):
    root, calls, installs = state
    monkeypatch.setattr(init, "_specfuse_command", lambda: None, raising=False)
    assert _main(monkeypatch, "--repos-root", str(root)) == 0
    out = capsys.readouterr().out
    assert calls == []
    assert "pipx install specfuse" in out and "init.sh" not in out
    assert installs == [("component", root / "Backend")]


def test_manifest_no_longer_claims_loop_installs_specfuse_scripts():
    doc = yaml.safe_load(Path(init.MANIFEST).read_text(encoding="utf-8"))
    slots = [inst["path"] for e in doc["entries"] for inst in e.get("install", [])]
    assert ".specfuse/scripts/" not in slots
