"""Project preflight (#224): named checks run before a feature that needs a host is started.

`project/preflight.yml` declares named checks (a command, the exit code expected of it, an
optional timeout and description). A graph entry names the ones it needs (`preflight: [...]`).
`specfuse pm preflight` runs them; `specfuse runner` and the QA dispatcher run a feature's
checks before starting it, and a failed check stops the dispatch as "could not run": no loop,
no QA session, no failed attempt, no `qa_execution_failed`.
"""

from __future__ import annotations

import argparse
import json

import pytest
import yaml

from specfuse.orchestrator import cli, preflight, qa_dispatcher, resources, runner

A = "INIT-2026-0071"

REGISTRY = f"""---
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
    preflight: [dev-cert]
    resources:
      - {{name: bench, mode: exclusive}}
  - id: F02
    type: qa_execution
    depends_on: [F01]
    assigned_repo: acme/api
    preflight: [dev-cert, test-users]
    resources:
      - {{name: e2e-users, mode: exclusive}}
  - id: F03
    type: implementation
    depends_on: []
    assigned_repo: acme/api
---

# A
"""

PREFLIGHT_YML = """checks:
  dev-cert:
    description: The local HTTPS development certificate is valid.
    command: "test -f cert.ok"
  test-users:
    description: The standing test users can sign in.
    command: "test -f users.ok"
    timeout_seconds: 5
"""


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / f"{A}.md").write_text(REGISTRY)
    (root / "project" / "preflight.yml").write_text(PREFLIGHT_YML)
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    return root


def _checks(state, text):
    (state / "project" / "preflight.yml").write_text(text)


# ---- configuration ---------------------------------------------------------


def test_load_config_reads_the_declared_checks(state):
    config, problems = preflight.load_config(state)
    assert problems == []
    assert list(config) == ["dev-cert", "test-users"]
    assert config["dev-cert"] == {"description": "The local HTTPS development certificate is valid.",
                                  "command": "test -f cert.ok", "expected_exit": 0,
                                  "timeout": preflight.DEFAULT_TIMEOUT}
    assert config["test-users"]["timeout"] == 5.0


def test_no_file_declares_nothing(state):
    (state / "project" / "preflight.yml").unlink()
    assert preflight.load_config(state) == ({}, [])


@pytest.mark.parametrize("text, phrase", [
    ("checks: [a, b]\n", "map"),
    ("checks:\n  a:\n    description: no command\n", "command"),
    ("checks:\n  a:\n    command: 'true'\n    expected_exit: zero\n", "expected_exit"),
    ("checks:\n  a:\n    command: 'true'\n    timeout_seconds: -1\n", "timeout_seconds"),
    ("checks:\n  'Dev Cert':\n    command: 'true'\n", "kebab-case"),
    ("checks: {a: {command: 'true'\n", "not valid YAML"),
])
def test_a_malformed_file_is_a_problem_not_a_crash(state, text, phrase):
    _checks(state, text)
    _config, problems = preflight.load_config(state)
    assert problems and phrase in problems[0], problems


def test_the_timeout_is_capped(state):
    _checks(state, "checks:\n  a:\n    command: 'true'\n    timeout_seconds: 99999\n")
    config, problems = preflight.load_config(state)
    assert problems == [] and config["a"]["timeout"] == preflight.MAX_TIMEOUT


def test_feature_checks_reads_the_entry():
    assert preflight.feature_checks({"preflight": ["a", "b", "a"]}) == ["a", "b"]
    assert preflight.feature_checks({}) == []
    assert preflight.feature_checks({"preflight": "a"}) == []


# ---- running checks --------------------------------------------------------


def test_a_passing_check(state):
    (state / "cert.ok").write_text("")
    report = preflight.run(state, ["dev-cert"])
    assert report.ok is True
    (result,) = report.results
    assert result["name"] == "dev-cert" and result["ok"] is True and result["exit_code"] == 0


def test_a_failing_check_is_named_with_its_output(state):
    _checks(state, "checks:\n  dev-cert:\n    command: \"echo 'certificate expired 2026-12-01' >&2; exit 3\"\n")
    report = preflight.run(state, ["dev-cert"])
    assert report.ok is False
    (result,) = report.results
    assert result["ok"] is False and result["exit_code"] == 3 and result["expected_exit"] == 0
    assert "certificate expired 2026-12-01" in result["output"]
    message = report.message()
    assert "dev-cert" in message and "exited 3" in message and "expected 0" in message
    assert "certificate expired 2026-12-01" in message


def test_the_expected_exit_code_may_be_non_zero(state):
    _checks(state, "checks:\n  port-free:\n    command: 'exit 1'\n    expected_exit: 1\n")
    assert preflight.run(state, ["port-free"]).ok is True
    _checks(state, "checks:\n  port-free:\n    command: 'exit 0'\n    expected_exit: 1\n")
    assert preflight.run(state, ["port-free"]).ok is False


def test_checks_run_from_the_orchestration_repo_root_with_the_callers_environment(state, monkeypatch):
    monkeypatch.setenv("PREFLIGHT_PROBE", "from-the-caller")
    _checks(state, "checks:\n  where:\n    command: 'pwd; test \"$PREFLIGHT_PROBE\" = from-the-caller'\n")
    report = preflight.run(state, ["where"])
    assert report.ok is True
    assert report.results[0]["output"].strip().endswith(state.name)


def test_a_timeout_is_a_failed_check(state):
    _checks(state, "checks:\n  slow:\n    command: 'sleep 5'\n    timeout_seconds: 0.2\n")
    report = preflight.run(state, ["slow"])
    assert report.ok is False and "timed out" in report.results[0]["error"]
    assert "slow" in report.message() and "timed out" in report.message()


def test_a_name_the_project_does_not_declare_is_a_failed_check(state):
    report = preflight.run(state, ["dev-certificate"])
    assert report.ok is False
    assert "not declared in project/preflight.yml" in report.results[0]["error"]


def test_a_malformed_file_fails_every_check(state):
    _checks(state, "checks: [a]\n")
    report = preflight.run(state, ["dev-cert"])
    assert report.ok is False and "project/preflight.yml" in report.message()


def test_every_check_runs_even_after_one_fails(state):
    (state / "users.ok").write_text("")
    report = preflight.run(state, ["dev-cert", "test-users"])
    assert [(r["name"], r["ok"]) for r in report.results] == [("dev-cert", False), ("test-users", True)]
    assert report.failed() == ["dev-cert"]


def test_no_checks_is_ok_and_runs_nothing(state):
    report = preflight.run(state, [])
    assert report.ok is True and report.results == []


def test_long_output_is_cut_to_its_tail(state):
    _checks(state, "checks:\n  noisy:\n    command: 'seq 1 5000; echo the-last-line; exit 1'\n")
    (result,) = preflight.run(state, ["noisy"]).results
    assert len(result["output"]) <= preflight.MAX_OUTPUT_CHARS + 100
    assert "the-last-line" in result["output"] and result["output_truncated"] is True


def test_the_report_never_carries_environment_values(state, monkeypatch):
    monkeypatch.setenv("PREFLIGHT_SECRET", "hunter2-not-printed")
    _checks(state, "checks:\n  quiet:\n    command: 'test -n \"$PREFLIGHT_SECRET\"; exit 1'\n")
    report = preflight.run(state, ["quiet"])
    assert "hunter2-not-printed" not in json.dumps(report.as_dict())
    assert "hunter2-not-printed" not in report.message()


# ---- "could not run" records -----------------------------------------------


def test_a_failed_dispatch_is_recorded_and_cleared_when_it_passes(state):
    report = preflight.run(state, ["dev-cert"])
    path = preflight.record_could_not_run(state, A, "F01", report)
    record = json.loads(path.read_text())
    assert record["feature"] == f"{A}/F01" and record["outcome"] == "could_not_run"
    assert record["failed"] == ["dev-cert"] and record["at"].endswith("Z")
    assert preflight.read_could_not_run(state) == [record]
    assert (state / ".specfuse-run" / ".gitignore").read_text().strip().endswith("*")
    preflight.clear_could_not_run(state, A, "F01")
    assert preflight.read_could_not_run(state) == []


# ---- the command -----------------------------------------------------------


def _run(state, *args):
    return cli.main(["preflight", "--state-root", str(state), *args])


def test_cli_runs_a_features_checks(state, capsys):
    (state / "cert.ok").write_text("")
    assert _run(state, "--initiative", A, "--feature", "F01") == 0
    out = capsys.readouterr().out
    assert "dev-cert" in out and "ok" in out and "test-users" not in out


def test_cli_exits_1_naming_the_failed_check_and_its_output(state, capsys):
    _checks(state, "checks:\n  dev-cert:\n    command: \"echo 'certificate expired'; exit 1\"\n"
                   "  test-users:\n    command: 'true'\n")
    assert _run(state, "--initiative", A, "--feature", "F02") == 1
    captured = capsys.readouterr()
    assert "dev-cert" in captured.err and "certificate expired" in captured.err
    assert "could not run" in captured.err


def test_cli_runs_named_checks(state, capsys):
    (state / "users.ok").write_text("")
    assert _run(state, "--check", "test-users") == 0
    assert _run(state, "--check", "test-users", "--check", "dev-cert") == 1


def test_cli_without_a_selector_runs_every_declared_check(state, capsys):
    (state / "cert.ok").write_text("")
    (state / "users.ok").write_text("")
    assert _run(state) == 0
    out = capsys.readouterr().out
    assert "dev-cert" in out and "test-users" in out


def test_cli_json(state, capsys):
    assert _run(state, "--initiative", A, "--feature", "F01", "--json") == 1
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False and report["feature"] == f"{A}/F01"
    assert report["results"][0]["name"] == "dev-cert" and report["failed"] == ["dev-cert"]


def test_cli_list_runs_nothing(state, capsys):
    assert _run(state, "--list") == 0
    out = capsys.readouterr().out
    assert "dev-cert" in out and "The standing test users can sign in." in out


def test_cli_a_feature_with_no_checks_exits_0(state, capsys):
    assert _run(state, "--initiative", A, "--feature", "F03") == 0
    assert "declares no preflight check" in capsys.readouterr().out


@pytest.mark.parametrize("args", [
    ["--feature", "F01"],
    ["--initiative", A, "--feature", "F09"],
    ["--initiative", "INIT-2026-0999", "--feature", "F01"],
    ["--initiative", A, "--feature", "F01", "--check", "dev-cert"],
])
def test_cli_usage_errors_exit_2(state, args, capsys):
    assert _run(state, *args) == 2


def test_cli_a_malformed_file_exits_2(state, capsys):
    _checks(state, "checks: [a]\n")
    assert _run(state) == 2
    assert "project/preflight.yml" in capsys.readouterr().err


# ---- seeding ---------------------------------------------------------------


def test_init_seeds_a_preflight_file_declaring_nothing(tmp_path):
    from specfuse.orchestrator import paths

    assert cli.main(["init", str(tmp_path)]) == 0
    seeded = (tmp_path / "project" / "preflight.yml").read_text(encoding="utf-8")
    assert seeded == paths.substrate("templates", "preflight.yml").read_text(encoding="utf-8")
    assert yaml.safe_load(seeded) == {"checks": {}}
    assert "secret" in seeded  # the seed says checks must not echo secrets
    assert preflight.load_config(tmp_path) == ({}, [])


def test_upgrade_creates_a_missing_seed_and_keeps_an_existing_one(tmp_path, capsys):
    assert cli.main(["init", str(tmp_path)]) == 0
    seed = tmp_path / "project" / "preflight.yml"
    seed.unlink()
    capsys.readouterr()
    assert cli.main(["upgrade", "--dry-run", str(tmp_path)]) == 0
    assert f"would create: {seed}" in capsys.readouterr().out
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    assert seed.is_file()
    seed.write_text("checks:\n  mine:\n    command: 'true'\n")
    assert cli.main(["upgrade", str(tmp_path)]) == 0
    assert "mine" in seed.read_text()


# ---- the runner ------------------------------------------------------------


class _Line:
    def update(self, *a):
        pass

    def note(self, *a):
        pass


@pytest.fixture
def drive(state, tmp_path, monkeypatch):
    """`runner.drive` over the registry with every git / loop step stubbed; returns the loop calls."""
    calls = []
    wt = tmp_path / "wt"
    registry = state / "features" / f"{A}.md"

    def adopted(_path, cid, fid):
        fdir = wt / ".specfuse" / "features" / f"{cid}-{fid}-x"
        fdir.mkdir(parents=True, exist_ok=True)
        return fdir

    monkeypatch.setattr(runner, "run_poller", lambda *a, **k: 0)
    monkeypatch.setattr(runner.poller, "loop_command", lambda *a, **k: ["loop"])
    monkeypatch.setattr(runner, "feature_worktree", lambda *a, **k: (wt, "worktree"))
    monkeypatch.setattr(runner, "find_adopted_dir", adopted)
    monkeypatch.setattr(runner, "plan_complete", lambda *a, **k: False)
    monkeypatch.setattr(runner, "record_dispatch", lambda *a, **k: False)

    def fake_loop(path, name, dry_run):
        calls.append(name)
        return 1

    monkeypatch.setattr(runner, "run_loop", fake_loop)

    def run(dry_run=False):
        args = argparse.Namespace(dry_run=dry_run, approve=False)
        return runner.drive(args, registry, tmp_path, A, ["acme/api"], _Line())

    return run, calls


def test_runner_starts_a_feature_whose_checks_pass(drive, state, capsys):
    run, calls = drive
    (state / "cert.ok").write_text("")
    assert run() == 0
    assert calls == [f"{A}-F01-x", f"{A}-F03-x"]
    assert f"[preflight] {A}/F01: dev-cert ok" in capsys.readouterr().out


def test_runner_does_not_start_a_feature_whose_check_fails(drive, state, capsys):
    run, calls = drive
    _checks(state, "checks:\n  dev-cert:\n    command: \"echo 'certificate expired 2026-12-01'; exit 1\"\n")
    rc = run()
    out = capsys.readouterr().out
    # F01 was not started; F03, which declares no check, still ran.
    assert calls == [f"{A}-F03-x"]
    assert f"[could not run] {A}/F01" in out and "dev-cert" in out
    assert "certificate expired 2026-12-01" in out
    assert "could_not_run" in out and "FIX ENVIRONMENT F01" in out
    assert f"specfuse pm preflight --initiative {A} --feature F01" in out
    assert rc == 3  # a missing prerequisite, not a blocked work unit (1)


def test_runner_records_could_not_run_and_releases_the_resources(drive, state):
    run, _calls = drive
    run()
    (record,) = preflight.read_could_not_run(state)
    assert record["feature"] == f"{A}/F01" and record["failed"] == ["dev-cert"]
    assert resources.read_claims(state) == []


def test_runner_clears_the_record_once_the_checks_pass(drive, state):
    run, _calls = drive
    run()
    (state / "cert.ok").write_text("")
    assert run() == 0
    assert preflight.read_could_not_run(state) == []


def test_runner_dry_run_runs_no_check_command(drive, state, capsys):
    run, _calls = drive
    _checks(state, "checks:\n  dev-cert:\n    command: 'touch ran.marker'\n")
    run(dry_run=True)
    assert not (state / "ran.marker").exists()
    assert "would run preflight checks: dev-cert" in capsys.readouterr().out
    assert preflight.read_could_not_run(state) == []


def test_could_not_run_shows_as_stopped_in_herdr():
    assert "could_not_run" in runner.STOPPED_STATUSES
    assert "could_not_run" in runner.STATUS_LABELS


# ---- the QA dispatcher -----------------------------------------------------


ISSUE = {"_repo": "acme/api", "number": 4, "title": f"[{A}/F02] run the plan"}


def test_qa_dispatcher_does_not_start_a_session_when_a_check_fails(state, monkeypatch, capsys):
    ran = []
    real_run = qa_dispatcher.subprocess.run

    def fake_run(cmd, *a, **k):
        if cmd[0] == "sh":  # the check commands themselves
            return real_run(cmd, *a, **k)
        ran.append(cmd)

    monkeypatch.setattr(qa_dispatcher.subprocess, "run", fake_run)
    (state / "cert.ok").write_text("")
    assert qa_dispatcher.dispatch_one(ISSUE, dry=False) == qa_dispatcher.COULD_NOT_RUN
    # No label claim (the issue keeps state:ready), no QA session.
    assert ran == []
    out = capsys.readouterr().out
    assert f"[could not run] {A}/F02" in out and "test-users" in out
    assert "left state:ready" in out and "qa_execution_failed" not in out
    (record,) = preflight.read_could_not_run(state)
    assert record["feature"] == f"{A}/F02" and record["failed"] == ["test-users"]
    assert resources.read_claims(state) == []
    assert not (state / "events" / f"{A}.jsonl").exists()


def test_qa_dispatcher_dispatches_when_the_checks_pass(state, monkeypatch, capsys):
    seen = []
    real_run = qa_dispatcher.subprocess.run

    class _Proc:
        returncode = 0

    def fake_run(cmd, *a, **k):
        if cmd[0] == "sh":
            return real_run(cmd, *a, **k)
        seen.append(cmd[0])
        return _Proc()

    monkeypatch.setattr(qa_dispatcher.subprocess, "run", fake_run)
    (state / "cert.ok").write_text("")
    (state / "users.ok").write_text("")
    assert qa_dispatcher.dispatch_one(ISSUE, dry=False) == qa_dispatcher.DISPATCHED
    assert seen == ["gh", "claude"]
    assert f"[preflight] {A}/F02: dev-cert ok, test-users ok" in capsys.readouterr().out


def test_qa_dispatcher_dry_run_runs_no_check_command(state, monkeypatch, capsys):
    _checks(state, "checks:\n  dev-cert:\n    command: 'touch ran.marker'\n  test-users:\n    command: 'true'\n")
    qa_dispatcher.dispatch_one(ISSUE, dry=True)
    assert not (state / "ran.marker").exists()
    assert "would run preflight checks: dev-cert, test-users" in capsys.readouterr().out


def test_qa_dispatcher_one_pass_exits_1_when_a_feature_could_not_run(state, monkeypatch, capsys):
    monkeypatch.setattr(qa_dispatcher, "ready_qa_issues", lambda slug: [dict(ISSUE)])
    monkeypatch.setattr(qa_dispatcher.sys, "argv", ["qa_dispatcher", "--repo", "acme/api"])
    assert qa_dispatcher.main() == 1


# ---- remedies (#253) -------------------------------------------------------

REMEDY_YML = """checks:
  dev-cert:
    command: "test -f cert.ok"
    remedy: "echo renewing; touch cert.ok"
    remedy_timeout_seconds: 20
  test-users:
    command: "test -f users.ok"
"""


def test_remedy_is_read_with_its_timeout(state):
    _checks(state, REMEDY_YML)
    config, problems = preflight.load_config(state)
    assert problems == []
    assert config["dev-cert"]["remedy"] == "echo renewing; touch cert.ok"
    assert config["dev-cert"]["remedy_timeout"] == 20.0
    assert "remedy" not in config["test-users"]


@pytest.mark.parametrize("extra, needle", [
    ("    remedy: ''\n", "dev-cert.remedy must be a shell command"),
    ("    remedy: 'x'\n    remedy_timeout_seconds: 0\n", "remedy_timeout_seconds must be a positive"),
])
def test_bad_remedy_is_a_problem(state, extra, needle):
    _checks(state, "checks:\n  dev-cert:\n    command: 'true'\n" + extra)
    _config, problems = preflight.load_config(state)
    assert any(needle in p for p in problems)


def test_a_remedy_that_fixes_the_check_passes_it(state, capsys):
    _checks(state, REMEDY_YML)
    (state / "users.ok").write_text("")
    report = preflight.guard(state, A, "F02", {"preflight": ["dev-cert", "test-users"]})
    assert report.ok
    assert report.remedied() == ["dev-cert"]
    assert report.passed_line() == "dev-cert ok (remedied), test-users ok"
    assert f"[remedied] {A}/F02: preflight check dev-cert failed" in capsys.readouterr().out
    record = json.loads((state / ".specfuse-run" / "remedied" / f"{A}-F02.json").read_text())
    assert record["ok"] is True
    assert record["remedies"][0]["check"] == "dev-cert" and record["remedies"][0]["remedied"] is True
    assert "renewing" in record["remedies"][0]["output"]
    # The next dispatch needs no remedy: the record goes.
    preflight.guard(state, A, "F02", {"preflight": ["dev-cert", "test-users"]})
    assert not (state / ".specfuse-run" / "remedied" / f"{A}-F02.json").exists()


def test_only_the_recheck_decides(state):
    _checks(state, "checks:\n  dev-cert:\n    command: 'test -f cert.ok'\n    remedy: 'echo done'\n")
    report = preflight.guard(state, A, "F01", {"preflight": ["dev-cert"]})
    assert not report.ok
    assert "exited 1, expected 0 after its remedy" in report.message()
    assert "remedy output:" in report.message() and "done" in report.message()
    (record,) = preflight.read_could_not_run(state)
    assert record["results"][0]["remedy"]["ok"] is True


def test_a_failing_remedy_is_a_failed_check_and_the_check_is_not_rerun(state):
    _checks(state, "checks:\n  dev-cert:\n    command: 'echo x >> runs.log; false'\n"
                   "    remedy: 'echo cannot reach the database; exit 3'\n")
    report = preflight.run(state, ["dev-cert"], remedy=True)
    assert not report.ok
    assert "its remedy failed (exited 3)" in report.message()
    assert "cannot reach the database" in report.message()
    assert (state / "runs.log").read_text().count("x") == 1


def test_the_command_runs_a_remedy_only_when_asked(state, capsys):
    _checks(state, REMEDY_YML)
    (state / "users.ok").write_text("")
    assert cli.main(["preflight", "--check", "dev-cert"]) == 1
    assert not (state / "cert.ok").exists()
    capsys.readouterr()
    assert cli.main(["preflight", "--check", "dev-cert", "--remedy"]) == 0
    assert "remedied" in capsys.readouterr().out
    assert cli.main(["preflight", "--list"]) == 0
    assert "has a remedy" in capsys.readouterr().out


def test_runner_starts_a_feature_once_its_remedy_fixed_the_check(drive, state, capsys):
    run, calls = drive
    _checks(state, REMEDY_YML)
    assert run() == 0
    assert calls == [f"{A}-F01-x", f"{A}-F03-x"]
    out = capsys.readouterr().out
    assert f"[remedied] {A}/F01" in out and "dev-cert ok (remedied)" in out


def test_dry_run_runs_no_remedy(drive, state):
    run, _calls = drive
    _checks(state, "checks:\n  dev-cert:\n    command: 'false'\n    remedy: 'touch ran.marker'\n")
    run(dry_run=True)
    assert not (state / "ran.marker").exists()
