"""Shared execution resources (#209): declare them, and do not start a feature while one is held.

Holders come from two places: the claims drivers write while a feature runs (any initiative of
the orchestration repo), and the check commands of `project/resources.yml` (sessions the
orchestrator did not start). A check that fails or times out is unknown: a warning, not a block.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys

import pytest

from specfuse.orchestrator import qa_dispatcher, resources, runner, validate_frontmatter

A = "INIT-2026-0060"
B = "INIT-2026-0061"

REGISTRY_A = f"""---
correlation_id: {A}
state: in_progress
involved_repos: [acme/api]
autonomy_default: review
next_step:
  summary: "Run the runner"
  owner: runner
  updated: "2026-12-20"
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
    resources:
      - {{name: bench, mode: exclusive}}
  - id: F02
    type: implementation
    depends_on: []
    assigned_repo: acme/api
    resources:
      - {{name: bench, mode: exclusive}}
      - {{name: e2e-users, mode: shared}}
  - id: F03
    type: implementation
    depends_on: [F01]
    assigned_repo: acme/api
    resources:
      - {{name: bench, mode: exclusive}}
  - id: F04
    type: qa_execution
    depends_on: []
    assigned_repo: acme/api
    resources:
      - {{name: e2e-users, mode: exclusive}}
      - {{name: gpu, mode: shared}}
  - id: F05
    type: implementation
    depends_on: []
    assigned_repo: acme/api
---

# A
"""

RESOURCES_YML = """resources:
  bench:
    description: The local functional-test bench.
  e2e-users:
    description: Standing end-to-end users.
"""


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / f"{A}.md").write_text(REGISTRY_A)
    (root / "project" / "resources.yml").write_text(RESOURCES_YML)
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    return root


def _claim(state, feature, held, pid=None, host=None):
    """A claim by a live process other than this one (the test runner's parent)."""
    folder = state / ".specfuse-run" / "claims"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (feature.replace("/", "-") + ".json")
    path.write_text(json.dumps({
        "feature": feature, "initiative": feature.split("/")[0], "id": feature.split("/")[1],
        "repo": "acme/api", "resources": held, "pid": os.getppid() if pid is None else pid,
        "host": host or socket.gethostname(), "started": "2026-12-20T10:00:00Z",
    }))
    return path


def _dead_pid():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


BENCH_X = [{"name": "bench", "mode": "exclusive"}]
BENCH_S = [{"name": "bench", "mode": "shared"}]


# ---- configuration ---------------------------------------------------------


def test_load_config(state):
    config, problems = resources.load_config(state)
    assert problems == []
    assert config["bench"]["description"] == "The local functional-test bench."
    assert config["bench"]["check"] is None and config["bench"]["timeout"] == resources.CHECK_TIMEOUT


def test_load_config_without_a_file_declares_nothing(tmp_path):
    assert resources.load_config(tmp_path) == ({}, [])


def test_load_config_reports_bad_yaml(state):
    (state / "project" / "resources.yml").write_text("resources: [unclosed\n")
    config, problems = resources.load_config(state)
    assert config == {} and "not valid YAML" in problems[0]


def test_the_seed_template_declares_nothing_and_asks_the_project():
    from specfuse.orchestrator import paths

    text = paths.substrate("templates", "resources.yml").read_text(encoding="utf-8")
    assert "TODO(project):" in text
    import yaml

    assert yaml.safe_load(text) == {"resources": {}}


def test_feature_needs_dedups_with_exclusive_winning():
    entry = {"resources": [{"name": "bench", "mode": "shared"}, {"name": "bench", "mode": "exclusive"},
                           {"name": "pool", "mode": "shared"}]}
    assert resources.feature_needs(entry) == [{"name": "bench", "mode": "exclusive"},
                                              {"name": "pool", "mode": "shared"}]
    assert resources.feature_needs({}) == []


# ---- check commands --------------------------------------------------------


def test_check_holder_free_held_failed_and_timed_out(tmp_path):
    assert resources.check_holder("true", tmp_path) == (None, None)
    assert resources.check_holder("echo nightly-run; echo more", tmp_path) == ("nightly-run", None)
    holder, error = resources.check_holder("echo boom >&2; exit 3", tmp_path)
    assert holder is None and error == "check exited 3: boom"
    holder, error = resources.check_holder("sleep 5", tmp_path, timeout=0.2)
    assert holder is None and "timed out" in error


def test_check_runs_in_the_state_root(state):
    (state / "bench.lock").write_text("alice@laptop\n")
    assert resources.check_holder("cat bench.lock 2>/dev/null || true", state) == ("alice@laptop", None)
    (state / "bench.lock").unlink()
    assert resources.check_holder("cat bench.lock 2>/dev/null || true", state) == (None, None)


# ---- acquire: the dispatch guard ---------------------------------------------


def test_acquire_claims_and_release_frees(state):
    grant = resources.acquire(state, A, "F01", "acme/api", BENCH_X)
    assert grant.ok and grant.claim_path.is_file()
    claim = json.loads(grant.claim_path.read_text())
    assert claim["feature"] == f"{A}/F01" and claim["resources"] == BENCH_X and claim["pid"] == os.getpid()
    # The runtime folder ignores itself, so a claim is never committed.
    assert (state / ".specfuse-run" / ".gitignore").read_text().splitlines()[-1] == "*"
    assert [c["feature"] for c in resources.read_claims(state)] == [f"{A}/F01"]
    grant.release()
    assert resources.read_claims(state) == []


def test_held_internally_by_a_feature_of_another_initiative(state):
    _claim(state, f"{B}/F07", BENCH_X)
    grant = resources.acquire(state, A, "F01", "acme/api", BENCH_S)
    assert not grant.ok and grant.claim_path is None
    assert grant.conflicts[0]["kind"] == "internal" and grant.conflicts[0]["holder"] == f"{B}/F07"
    assert f"bench (shared) is held by {B}/F07 (exclusive" in grant.message()
    assert not (state / ".specfuse-run" / "claims" / f"{A}-F01.json").exists()


def test_shared_with_shared_is_fine_exclusive_is_not(state):
    _claim(state, f"{B}/F07", BENCH_S)
    assert resources.acquire(state, A, "F01", "acme/api", BENCH_S).ok
    assert not resources.acquire(state, A, "F02", "acme/api", BENCH_X).ok


def test_a_stale_claim_is_ignored_and_pruned(state):
    path = _claim(state, f"{B}/F07", BENCH_X, pid=_dead_pid())
    assert resources.read_claims(state) == []
    grant = resources.acquire(state, A, "F01", "acme/api", BENCH_X)
    assert grant.ok and not path.exists()


def test_a_claim_from_another_host_counts_as_held(state):
    _claim(state, f"{B}/F07", BENCH_X, pid=_dead_pid(), host="elsewhere.invalid")
    grant = resources.acquire(state, A, "F01", "acme/api", BENCH_X)
    assert not grant.ok and "on elsewhere.invalid" in grant.message()


def test_held_externally_via_the_check_command(state):
    (state / "project" / "resources.yml").write_text(
        "resources:\n  bench:\n    description: b\n    check: echo nightly-job\n")
    grant = resources.acquire(state, A, "F01", "acme/api", BENCH_S)
    assert not grant.ok
    assert grant.conflicts == [{"resource": "bench", "mode": "shared", "kind": "external",
                                "holder": "nightly-job", "holder_mode": None}]
    assert "held outside the orchestrator: nightly-job" in grant.message()


def test_a_failing_check_warns_and_does_not_block(state):
    (state / "project" / "resources.yml").write_text(
        "resources:\n  bench:\n    description: b\n    check: exit 7\n"
        "  pool:\n    description: p\n    check: sleep 5\n    check_timeout_seconds: 0.2\n")
    grant = resources.acquire(state, A, "F01", "acme/api",
                              BENCH_X + [{"name": "pool", "mode": "exclusive"}])
    assert grant.ok
    assert [u["resource"] for u in grant.unknown] == ["bench", "pool"]
    assert any("not blocking" in w for w in grant.warnings())
    grant.release()


def test_an_undeclared_resource_is_still_guarded_by_claims(state):
    _claim(state, f"{B}/F07", [{"name": "gpu", "mode": "exclusive"}])
    grant = resources.acquire(state, A, "F04", "acme/api", [{"name": "gpu", "mode": "shared"}])
    assert not grant.ok and grant.undeclared == ["gpu"]


def test_dry_run_decides_but_writes_nothing(state):
    grant = resources.acquire(state, A, "F01", "acme/api", BENCH_X, dry_run=True)
    assert grant.ok and grant.claim_path is None
    assert not (state / ".specfuse-run").exists()


def test_a_feature_without_resources_always_starts(state):
    _claim(state, f"{B}/F07", BENCH_X)
    grant = resources.acquire(state, A, "F05", "acme/api", [])
    assert grant.ok
    grant.release()


# ---- assess: for callers that start nothing ------------------------------------


def test_assess(state):
    _claim(state, f"{B}/F07", BENCH_X)
    _claim(state, f"{A}/F04", [{"name": "e2e-users", "mode": "exclusive"}, {"name": "gpu", "mode": "shared"}])
    out = {a["feature"]: a for a in resources.assess(state, A)}
    assert set(out) == {"F01", "F02", "F03", "F04"}  # F05 declares nothing
    assert out["F01"]["blocked"] and out["F01"]["conflicts"][0]["holder"] == f"{B}/F07"
    # F02 waits on the bench (B/F07) and on e2e-users (A/F04, exclusive).
    assert {c["holder"] for c in out["F02"]["conflicts"]} == {f"{B}/F07", f"{A}/F04"}
    # F04 is running: its own claim is not a conflict.
    assert out["F04"]["running"] and not out["F04"]["blocked"] and out["F04"]["conflicts"] == []
    assert out["F04"]["undeclared"] == ["gpu"]
    # Contenders: F01 and F02 both need the bench exclusively with no depends_on path;
    # F03 depends on F01, so they are ordered, but F03 and F02 are not.
    assert {c["feature"] for c in out["F01"]["contenders"]} == {"F02"}
    assert {c["feature"] for c in out["F03"]["contenders"]} == {"F02"}


def test_assess_runs_check_commands_only_when_asked(state):
    (state / "project" / "resources.yml").write_text(
        "resources:\n  bench:\n    description: b\n    check: touch probed; echo someone\n")
    out = resources.assess(state, A)
    assert not (state / "probed").exists()
    assert all(not a["conflicts"] for a in out)
    out = {a["feature"]: a for a in resources.assess(state, A, run_checks=True)}
    assert (state / "probed").exists()
    assert out["F01"]["conflicts"][0]["kind"] == "external"


# ---- the runner: the single dispatch point for implementation loops ------------


class _Line:
    def update(self, *a):
        pass

    def note(self, *a):
        pass


@pytest.fixture
def drive(state, tmp_path, monkeypatch):
    """`runner.drive` over registry A with every git / loop step stubbed; returns the loop calls."""
    calls = []
    wt = tmp_path / "wt"
    fdir = wt / ".specfuse" / "features" / f"{A}-F01-x"
    fdir.mkdir(parents=True)
    registry = state / "features" / f"{A}.md"
    # Only F01 is an impl feature the runner would start; keep the others out of the way.
    text = REGISTRY_A.split("  - id: F02")[0] + "---\n\n# A\n"
    registry.write_text(text)
    monkeypatch.setattr(runner, "run_poller", lambda *a, **k: 0)
    monkeypatch.setattr(runner.poller, "loop_command", lambda *a, **k: ["loop"])
    monkeypatch.setattr(runner, "feature_worktree", lambda *a, **k: (wt, "worktree"))
    monkeypatch.setattr(runner, "find_adopted_dir", lambda *a, **k: fdir)
    monkeypatch.setattr(runner, "plan_complete", lambda *a, **k: False)
    monkeypatch.setattr(runner, "record_dispatch", lambda *a, **k: False)

    def fake_loop(path, name, dry_run):
        calls.append({"claims": [c["feature"] for c in resources.read_claims(state)]})
        return 1

    monkeypatch.setattr(runner, "run_loop", fake_loop)

    def run():
        args = argparse.Namespace(dry_run=False, approve=False)
        return runner.drive(args, registry, tmp_path, A, ["acme/api"], _Line())

    return run, calls


def test_runner_starts_a_free_feature_and_holds_its_claim_while_the_loop_runs(drive, state):
    run, calls = drive
    assert run() == 0
    assert calls == [{"claims": [f"{A}/F01"]}]
    assert resources.read_claims(state) == []


def test_runner_leaves_a_feature_waiting_while_another_initiative_holds_its_resource(drive, state, capsys):
    run, calls = drive
    _claim(state, f"{B}/F07", BENCH_X)
    assert run() == 0
    assert calls == []
    out = capsys.readouterr().out
    assert f"[wait] {A}/F01: bench (exclusive) is held by {B}/F07" in out
    assert "waiting_resource" in out
    assert "WAIT F01:" in out and "every pass retries" in out


def test_runner_leaves_a_feature_waiting_while_the_check_reports_a_holder(drive, state, capsys):
    run, calls = drive
    (state / "project" / "resources.yml").write_text(
        "resources:\n  bench:\n    description: b\n    check: echo 'nightly run (pid 42)'\n")
    assert run() == 0
    assert calls == []
    assert "held outside the orchestrator: nightly run (pid 42)" in capsys.readouterr().out


def test_runner_starts_when_the_check_fails(drive, state, capsys):
    run, calls = drive
    (state / "project" / "resources.yml").write_text(
        "resources:\n  bench:\n    description: b\n    check: exit 2\n")
    assert run() == 0
    assert len(calls) == 1
    assert "holder unknown (check exited 2); not blocking" in capsys.readouterr().out


def test_runner_prints_the_close_scope(drive, state, capsys):
    run, _calls = drive
    run()
    assert f"[verification] {A}/F01: close runs the full suite" in capsys.readouterr().out


# ---- the QA dispatcher ---------------------------------------------------------


def test_qa_dispatcher_waits_while_a_resource_is_held(state, monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(qa_dispatcher.subprocess, "run", lambda cmd, *a, **k: ran.append(cmd))
    _claim(state, f"{B}/F07", [{"name": "e2e-users", "mode": "shared"}])
    issue = {"_repo": "acme/api", "number": 4, "title": f"[{A}/F04] run the plan"}
    qa_dispatcher.dispatch_one(issue, dry=False)
    assert ran == []
    assert f"[wait] {A}/F04: e2e-users (exclusive) is held by {B}/F07" in capsys.readouterr().out


def test_qa_dispatcher_claims_while_the_session_runs(state, monkeypatch):
    seen = []

    class _Proc:
        returncode = 0

    def fake_run(cmd, *a, **k):
        seen.append((cmd[0], [c["feature"] for c in resources.read_claims(state)]))
        return _Proc()

    monkeypatch.setattr(qa_dispatcher.subprocess, "run", fake_run)
    qa_dispatcher.dispatch_one({"_repo": "acme/api", "number": 4, "title": f"[{A}/F04] x"}, dry=False)
    assert seen == [("gh", [f"{A}/F04"]), ("claude", [f"{A}/F04"])]
    assert resources.read_claims(state) == []


# ---- the schema ------------------------------------------------------------


def _fm(entry_extra):
    return {"correlation_id": A, "state": "drafting", "involved_repos": ["acme/api"],
            "autonomy_default": "review",
            "feature_graph": [{"id": "F01", "type": "implementation", "depends_on": [],
                               "assigned_repo": "acme/api", **entry_extra}]}


def _errors(fm):
    return validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "doc")


@pytest.mark.parametrize("extra", [
    {},
    {"resources": []},
    {"resources": [{"name": "bench", "mode": "exclusive"}]},
    {"resources": [{"name": "bench", "mode": "exclusive"}, {"name": "mcp-e2e-users", "mode": "shared"}]},
])
def test_schema_accepts_resources(extra):
    assert _errors(_fm(extra)) == []


@pytest.mark.parametrize("extra", [
    {"resources": [{"name": "bench"}]},
    {"resources": [{"name": "bench", "mode": "sometimes"}]},
    {"resources": [{"name": "Bench", "mode": "shared"}]},
    {"resources": [{"name": "bench", "mode": "shared", "check": "x"}]},
    {"resources": ["bench"]},
    {"resources": {"bench": "exclusive"}},
])
def test_schema_rejects_bad_resources(extra):
    assert _errors(_fm(extra))
