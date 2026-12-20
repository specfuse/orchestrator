# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""merge-watcher.yml: push retry (#92, #130, #162), orchestration repo, branch matching."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOW = Path(__file__).resolve().parent.parent / "shared" / "ci" / "merge-watcher.yml"
APPEND_STEP = "Append task_completed event to the orchestration event log"
LOOP_MARKER = "# Tolerate concurrent merges racing on the event log"


def _push_loop() -> str:
    doc = yaml.safe_load(WORKFLOW.read_text())
    steps = [s for job in doc["jobs"].values() for s in job["steps"]]
    run = next(s["run"] for s in steps if s.get("name") == APPEND_STEP)
    return run[run.index(LOOP_MARKER):]


def _run_loop(tmp_path: Path, push_results: list[int], push_stderr: str = "") -> subprocess.CompletedProcess:
    """Run the loop against a stub `git` whose Nth push exits push_results[N], printing
    `push_stderr` on every rejected push."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (tmp_path / "pushes").write_text("")
    codes = " ".join(str(c) for c in push_results)
    stub = bindir / "git"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        f'if [ "$1" = push ]; then\n'
        f'  n=$(wc -l < "{tmp_path}/pushes"); echo x >> "{tmp_path}/pushes"\n'
        f"  codes=({codes}); code=${{codes[$n]:-1}}\n"
        f'  [ "$code" = 0 ] || printf %s "$PUSH_STDERR" >&2\n'
        "  exit $code\n"
        "fi\n"
        'if [ "$1" = rev-parse ]; then echo main; fi\n'
        # the remote tip never holds this run's event, so a reset empties the local log again
        'if [ "$1" = reset ]; then : > events/INIT-2026-0012.jsonl; fi\n'
        "exit 0\n"
    )
    stub.chmod(0o755)
    (tmp_path / "events").mkdir(exist_ok=True)
    (tmp_path / "events" / "INIT-2026-0012.jsonl").write_text("")
    (tmp_path / "mw_event.jsonl").write_text('{"event_type": "task_completed"}\n')
    script = "set -euo pipefail\n" + _push_loop()
    return subprocess.run(
        ["bash", "-c", script],
        cwd=tmp_path,
        env={"PATH": f"{bindir}:/usr/bin:/bin", "RUNNER_TEMP": str(tmp_path), "CID": "INIT-2026-0012/F08",
             "INIT": "INIT-2026-0012", "MW_BACKOFF_SECONDS": "0", "PUSH_STDERR": push_stderr},
        capture_output=True,
        text=True,
    )


pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def test_step_fails_when_every_push_is_rejected(tmp_path):
    result = _run_loop(tmp_path, [1, 1, 1, 1, 1])
    assert result.returncode != 0, result.stdout
    assert "pushed" not in result.stdout.splitlines()


def test_step_succeeds_on_first_push(tmp_path):
    result = _run_loop(tmp_path, [0])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "pushed" in result.stdout.splitlines()


def test_step_succeeds_after_a_rejected_push(tmp_path):
    result = _run_loop(tmp_path, [1, 1, 0])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "pushed" in result.stdout.splitlines()


# --- #130: a push refused by a ruleset is not a race; retrying cannot help -----------------

GH013 = ("remote: error: GH013: Repository rule violations found for refs/heads/main.\n"
         " ! [remote rejected] main -> main (push declined due to repository rule violations)\n")


def _pushes(tmp_path: Path) -> int:
    return len((tmp_path / "pushes").read_text().splitlines())


def test_ruleset_rejection_fails_on_the_first_push_with_the_bypass_fix(tmp_path):
    result = _run_loop(tmp_path, [1, 1, 1, 1, 1], push_stderr=GH013)
    assert result.returncode != 0, result.stdout
    assert _pushes(tmp_path) == 1, "a ruleset rejection was retried as if it were a race"
    assert "re-appending" not in result.stdout
    assert "bypass" in result.stdout and "INIT-2026-0012/F08" in result.stdout


def test_protected_branch_rejection_fails_on_the_first_push(tmp_path):
    err = "remote: error: GH006: Protected branch update failed for refs/heads/main.\n"
    result = _run_loop(tmp_path, [1, 1, 1], push_stderr=err)
    assert result.returncode != 0
    assert _pushes(tmp_path) == 1


def test_race_rejection_still_retries(tmp_path):
    err = " ! [rejected] main -> main (fetch first)\n"
    result = _run_loop(tmp_path, [1, 0], push_stderr=err)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _pushes(tmp_path) == 2 and "pushed" in result.stdout.splitlines()


def test_header_documents_the_ruleset_bypass():
    header = WORKFLOW.read_text().split("\nname:", 1)[0]
    assert "bypass" in header and "ruleset" in header


# --- orchestration repo slug and branch matching ------------------------------------------

def _steps() -> list[dict]:
    doc = yaml.safe_load(WORKFLOW.read_text())
    return [s for job in doc["jobs"].values() for s in job["steps"]]


def _step(step_id: str) -> dict:
    return next(s for s in _steps() if s.get("id") == step_id)


def _run_step(tmp_path: Path, step_id: str, env: dict[str, str]) -> tuple[int, dict[str, str], str]:
    out = tmp_path / f"{step_id}.out"
    out.write_text("")
    r = subprocess.run(
        ["bash", "-c", _step(step_id)["run"]],
        env={"PATH": "/usr/bin:/bin", "GITHUB_OUTPUT": str(out), **env},
        capture_output=True, text=True,
    )
    outputs = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)
    return r.returncode, outputs, r.stdout + r.stderr


def test_template_carries_no_example_org():
    assert "acme" not in WORKFLOW.read_text()


def test_orchestration_repo_comes_from_the_repository_variable():
    doc = yaml.safe_load(WORKFLOW.read_text())
    assert doc["env"]["ORCH_REPO"] == "${{ vars.SPECFUSE_ORCH_REPO }}"
    token = next(s for s in _steps() if s.get("id") == "orchtoken")["with"]
    assert token["owner"] == "${{ steps.orch.outputs.owner }}"
    assert token["repositories"] == "${{ steps.orch.outputs.name }}"
    checkout = next(s for s in _steps() if s.get("uses", "").startswith("actions/checkout@")
                    and s["with"].get("path") == "orchestrator")
    assert checkout["with"]["repository"] == "${{ env.ORCH_REPO }}"


def test_orchestration_repo_resolves_owner_and_name(tmp_path):
    code, outputs, _ = _run_step(tmp_path, "orch", {"ORCH_REPO": "example-org/orchestration"})
    assert code == 0
    assert outputs == {"owner": "example-org", "name": "orchestration"}


@pytest.mark.parametrize("value", ["", "orchestration", "a/b/c", "owner/"])
def test_orchestration_repo_step_fails_clearly_when_variable_is_unusable(tmp_path, value):
    code, _, output = _run_step(tmp_path, "orch", {"ORCH_REPO": value})
    assert code != 0
    assert "SPECFUSE_ORCH_REPO" in output


def test_feature_branch_resolves_initiative_and_feature(tmp_path):
    code, outputs, _ = _run_step(tmp_path, "cid", {"BRANCH": "feat/INIT-2026-0011-F03-guardrails"})
    assert code == 0
    assert outputs == {"cid": "INIT-2026-0011/F03", "init": "INIT-2026-0011", "skip": "false"}


@pytest.mark.parametrize("branch", ["feat/FEAT-2026-0042-loop-local", "fix/typo", "INIT-2026-0011"])
def test_non_initiative_branches_are_skipped(tmp_path, branch):
    code, outputs, _ = _run_step(tmp_path, "cid", {"BRANCH": branch})
    assert code == 0
    assert outputs == {"skip": "true"}


def test_orchestration_repo_is_checked_before_the_issue_is_closed():
    ids = [s.get("id") or s.get("name") for s in _steps()]
    assert ids.index("orch") < ids.index("Flip feature issue to state:done and close")


# --- #163: a partial (gate) merge does not complete the feature ----------------------------

CID = "INIT-2026-0036/F01"


def _plan(root: Path, folder: str, feature_id: str, status: str | None) -> None:
    d = root / "component" / ".specfuse" / "features" / folder
    d.mkdir(parents=True)
    lines = ["---", f"feature_id: {feature_id}", "title: Triggered work items"]
    if status is not None:
        lines.append(f"status: {status}")
    d.joinpath("PLAN.md").write_text("\n".join(lines + ["---", "", "# Plan", "status: done", ""]))


def _decide(tmp_path: Path, partial_label: bool = False) -> tuple[int, dict[str, str], str]:
    out = tmp_path / "complete.out"
    out.write_text("")
    r = subprocess.run(
        ["bash", "-c", _step("complete")["run"]],
        env={"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "GITHUB_OUTPUT": str(out),
             "CID": CID, "PARTIAL_LABEL": "true" if partial_label else "false",
             "FEATURES_DIR": str(tmp_path / "component" / ".specfuse" / "features")},
        capture_output=True, text=True,
    )
    outputs = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)
    return r.returncode, outputs, r.stdout + r.stderr


def test_gate_merge_with_plan_still_active_is_partial(tmp_path):
    _plan(tmp_path, "INIT-2026-0036-F01-triggered-work-items", CID, "active")
    code, outputs, output = _decide(tmp_path)
    assert code == 0, output
    assert outputs == {"complete": "false"}
    assert "partial merge" in output


def test_final_merge_with_plan_done_completes(tmp_path):
    _plan(tmp_path, "INIT-2026-0036-F01-triggered-work-items", CID, "done")
    code, outputs, output = _decide(tmp_path)
    assert code == 0, output
    assert outputs == {"complete": "true"}


def test_quoted_and_commented_frontmatter_values_are_read(tmp_path):
    d = tmp_path / "component" / ".specfuse" / "features" / "x"
    d.mkdir(parents=True)
    d.joinpath("PLAN.md").write_text(f'---\nfeature_id: "{CID}"\nstatus: \'done\'  # closed\n---\n')
    code, outputs, output = _decide(tmp_path)
    assert outputs == {"complete": "true"}, output


def test_status_in_the_body_is_not_the_frontmatter_status(tmp_path):
    _plan(tmp_path, "INIT-2026-0036-F01-triggered-work-items", CID, None)
    code, outputs, output = _decide(tmp_path)
    assert outputs == {"complete": "false"}, output


def test_other_features_plans_are_ignored(tmp_path):
    _plan(tmp_path, "INIT-2026-0036-F02-banking", "INIT-2026-0036/F02", "done")
    _plan(tmp_path, "INIT-2026-0036-F01-triggered-work-items", CID, "active")
    code, outputs, _ = _decide(tmp_path)
    assert outputs == {"complete": "false"}


def test_no_plan_for_the_feature_completes_as_before(tmp_path):
    _plan(tmp_path, "INIT-2026-0036-F02-banking", "INIT-2026-0036/F02", "active")
    code, outputs, output = _decide(tmp_path)
    assert code == 0, output
    assert outputs == {"complete": "true"}


def test_no_features_folder_completes_as_before(tmp_path):
    code, outputs, output = _decide(tmp_path)
    assert code == 0, output
    assert outputs == {"complete": "true"}


def test_partial_label_wins_over_a_done_plan(tmp_path):
    _plan(tmp_path, "INIT-2026-0036-F01-triggered-work-items", CID, "done")
    code, outputs, output = _decide(tmp_path, partial_label=True)
    assert code == 0, output
    assert outputs == {"complete": "false"}
    assert "specfuse:partial" in output


def test_partial_label_is_read_from_the_pr_labels():
    env = _step("complete")["env"]
    assert env["PARTIAL_LABEL"] == "${{ contains(github.event.pull_request.labels.*.name, 'specfuse:partial') }}"


def test_plans_are_read_at_the_merge_commit():
    checkout = next(s for s in _steps() if s.get("name") == "Check out the merged feature plans")
    assert checkout["with"]["ref"] == "${{ github.event.pull_request.merge_commit_sha }}"
    assert checkout["with"]["sparse-checkout"] == ".specfuse/features"
    assert checkout["with"]["path"] == "component"
    assert checkout["with"]["persist-credentials"] is False


def test_nothing_closes_or_records_unless_the_merge_completes_the_feature():
    ids = [s.get("id") or s.get("name") for s in _steps()]
    flip = ids.index("Flip feature issue to state:done and close")
    assert ids.index("complete") < flip
    for step in _steps()[flip:]:
        assert step["if"] == "steps.complete.outputs.complete == 'true'", step.get("name")


# --- #162: concurrent merges racing on the event log ----------------------------------------

def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _clone(remote: Path, dest: Path) -> Path:
    _git(remote.parent, "clone", "-q", str(remote), str(dest))
    _git(dest, "config", "user.name", "t")
    _git(dest, "config", "user.email", "t@example.invalid")
    _git(dest, "config", "commit.gpgsign", "false")
    return dest


def _append_commit(clone: Path, line: str) -> None:
    with (clone / "events" / "INIT-2026-0036.jsonl").open("a") as f:
        f.write(line + "\n")
    _git(clone, "add", "events/INIT-2026-0036.jsonl")
    _git(clone, "commit", "-q", "-m", line)


@pytest.fixture
def raced(tmp_path):
    """Two watcher checkouts of one orchestration repo; the other merge's event lands first."""
    if shutil.which("git") is None:
        pytest.skip("needs git")
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init", "-q", "-b", "main")
    for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false")):
        _git(seed, "config", k, v)
    (seed / "events").mkdir()
    (seed / "events" / "INIT-2026-0036.jsonl").write_text('{"n": 0}\n')
    _git(seed, "add", ".")
    _git(seed, "commit", "-q", "-m", "seed")
    remote = tmp_path / "remote.git"
    _git(tmp_path, "clone", "-q", "--bare", str(seed), str(remote))
    other, mine = _clone(remote, tmp_path / "other"), _clone(remote, tmp_path / "mine")
    ours = '{"correlation_id": "INIT-2026-0036/F04"}'
    theirs = '{"correlation_id": "INIT-2026-0036/F05"}'
    _append_commit(other, theirs)
    _append_commit(mine, ours)
    _git(other, "push", "-q")
    temp = tmp_path / "runner_temp"
    temp.mkdir()
    (temp / "mw_event.jsonl").write_text(ours + "\n")
    return remote, mine, temp, ours, theirs


def _run_real_loop(mine: Path, temp: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", "set -euo pipefail\n" + _push_loop()],
        cwd=mine,
        env={**os.environ, "RUNNER_TEMP": str(temp), "CID": "INIT-2026-0036/F04", "INIT": "INIT-2026-0036",
             "MW_BACKOFF_SECONDS": "0"},
        capture_output=True, text=True,
    )


def test_racing_append_lands_both_events_without_a_merge(raced):
    remote, mine, temp, ours, theirs = raced
    result = _run_real_loop(mine, temp)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "pushed" in result.stdout.splitlines()
    log = _git(remote, "show", "main:events/INIT-2026-0036.jsonl").splitlines()
    assert log == ['{"n": 0}', theirs, ours]


def test_event_already_on_the_tip_is_not_appended_twice(raced):
    remote, mine, temp, ours, theirs = raced
    # A push that landed but reported failure: the tip already has our line.
    elsewhere = _clone(remote, remote.parent / "elsewhere")
    _append_commit(elsewhere, ours)
    _git(elsewhere, "push", "-q")
    result = _run_real_loop(mine, temp)
    assert result.returncode == 0, result.stdout + result.stderr
    log = _git(remote, "show", "main:events/INIT-2026-0036.jsonl").splitlines()
    assert log.count(ours) == 1
