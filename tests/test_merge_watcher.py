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


# --- #229: the loop's close verdict rides on the event --------------------------------------

import json  # noqa: E402

FOLDER = "INIT-2026-0036-F01-triggered-work-items"


def _folder(root: Path, name: str = FOLDER) -> Path:
    return root / "component" / ".specfuse" / "features" / name


def _judged(verdict, judge_verdict, cid: str = f"{CID}/G1-CLOSE", **extra) -> str:
    return json.dumps({"timestamp": "2026-12-03T06:10:26+00:00", "correlation_id": cid,
                       "event_type": "judged", "source": "driver", "source_version": "0.37.0",
                       "payload": {"gate": 1, "close_verdict": "met", "judge_verdict": judge_verdict,
                                   "verdict": verdict, **extra}})


def _done_plan(root: Path, *extra_frontmatter: str, name: str = FOLDER) -> Path:
    d = _folder(root, name)
    d.mkdir(parents=True)
    d.joinpath("PLAN.md").write_text("\n".join(
        ["---", f"feature_id: {CID}", "status: done", *extra_frontmatter, "---", "", "# Plan", ""]))
    return d


def _close_unit(d: Path, verdict: str | None, name: str = "WU-99-gate-1-close.md") -> None:
    lines = ["---", f"id: {CID}/G1-CLOSE", "type: close", "status: done"]
    if verdict is not None:
        lines.append(f"verdict: {verdict}")
    d.joinpath(name).write_text("\n".join(lines + ["---", "", "verdict: not_met in the body", ""]))


def _close(tmp_path: Path) -> dict | None:
    code, outputs, output = _decide(tmp_path)
    assert code == 0, output
    assert outputs["complete"] == "true", output
    return json.loads(outputs["close"]) if "close" in outputs else None


def test_judged_met_close_is_carried(tmp_path):
    d = _done_plan(tmp_path)
    d.joinpath("events.jsonl").write_text(_judged("met", "met") + "\n")
    assert _close(tmp_path) == {"verdict": "met", "judged": True, "judge_disabled": False, "source": "loop"}


def test_the_last_judged_event_is_the_verdict_that_stands(tmp_path):
    d = _done_plan(tmp_path)
    d.joinpath("events.jsonl").write_text("\n".join([
        _judged("not_met", "not_met"), "not json", "", json.dumps(["not", "an", "event"]),
        json.dumps({"event_type": "task_completed", "correlation_id": f"{CID}/T01", "payload": {}}),
        _judged("met", "met"), _judged("not_met", "not_met", cid="INIT-2026-0036/F02/G1-CLOSE")]) + "\n")
    assert _close(tmp_path)["verdict"] == "met"


def test_a_lowered_verdict_wins_over_the_close_units_own(tmp_path):
    # The close unit says met (edited by hand after the judge lowered it): the judged event stands.
    d = _done_plan(tmp_path)
    _close_unit(d, "met")
    d.joinpath("events.jsonl").write_text(_judged("not_met", "not_met", lowered=True) + "\n")
    assert _close(tmp_path) == {"verdict": "not_met", "judged": True, "judge_disabled": False,
                                "source": "loop"}


def test_judge_disabled_close_is_unjudged(tmp_path):
    d = _done_plan(tmp_path, "judge_disabled: true", 'judge_disabled_reason: "accepted without a judge"')
    d.joinpath("events.jsonl").write_text(
        _judged("met", None, reason="judge_disabled: true in PLAN.md frontmatter") + "\n")
    assert _close(tmp_path) == {"verdict": "met", "judged": False, "judge_disabled": True, "source": "loop"}


def test_judge_that_timed_out_did_not_judge(tmp_path):
    d = _done_plan(tmp_path)
    d.joinpath("events.jsonl").write_text(_judged("met", None, unjudged=True) + "\n")
    assert _close(tmp_path) == {"verdict": "met", "judged": False, "judge_disabled": False, "source": "loop"}


def test_without_a_judged_event_the_close_units_verdict_is_read(tmp_path):
    d = _done_plan(tmp_path)
    _close_unit(d, None, name="WU-90-gate-1-close.md")   # an intermediate close carries none
    _close_unit(d, "not_met", name="WU-99-gate-2-close.md")
    d.joinpath("WU-01-work.md").write_text("---\ntype: implementation\nverdict: met\n---\n")
    assert _close(tmp_path) == {"verdict": "not_met", "judged": False, "judge_disabled": False,
                                "source": "loop"}


def test_close_units_that_disagree_give_no_verdict(tmp_path):
    d = _done_plan(tmp_path)
    _close_unit(d, "met", name="WU-90-gate-1-close.md")
    _close_unit(d, "not_met", name="WU-99-gate-2-close.md")
    assert _close(tmp_path) is None


def test_the_retrospectives_verdict_is_the_last_resort(tmp_path):
    d = _done_plan(tmp_path)
    d.joinpath("RETROSPECTIVE.md").write_text(
        f"---\nfeature_id: {CID}\nclosed_by: {CID}/G1-CLOSE\nverdict: met_locally\n---\n")
    assert _close(tmp_path) == {"verdict": "met_locally", "judged": False, "judge_disabled": False,
                                "source": "loop"}


def test_no_verdict_anywhere_means_no_close(tmp_path):
    d = _done_plan(tmp_path, "judge_disabled: true")
    _close_unit(d, None)
    d.joinpath("events.jsonl").write_text(_judged(None, None) + "\n")
    assert _close(tmp_path) is None


def test_a_verdict_that_is_not_a_token_is_not_carried(tmp_path):
    d = _done_plan(tmp_path)
    _close_unit(d, "Mostly met")
    assert _close(tmp_path) is None


def test_no_feature_folder_means_no_close(tmp_path):
    assert _close(tmp_path) is None


def test_two_folders_for_the_feature_mean_no_close(tmp_path):
    for name in (FOLDER, "INIT-2026-0036-F01-copy"):
        d = _done_plan(tmp_path, name=name)
        d.joinpath("events.jsonl").write_text(_judged("met", "met") + "\n")
    assert _close(tmp_path) is None


def test_partial_merge_reads_no_close(tmp_path):
    d = _done_plan(tmp_path)
    d.joinpath("events.jsonl").write_text(_judged("met", "met") + "\n")
    code, outputs, output = _decide(tmp_path, partial_label=True)
    assert outputs == {"complete": "false"}, output


def _append(tmp_path: Path, close: str) -> tuple[subprocess.CompletedProcess, list[dict]]:
    """Run the append step up to its commit, with `specfuse validate-event` being this
    checkout's validator and `pip` and `git` stubbed (git reports nothing staged)."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stubs = {
        "pip": "exit 0\n",
        "git": 'if [ "$1" = diff ]; then exit 0; fi\nexit 0\n',
        "specfuse": f'shift\nexec "{sys.executable}" -m specfuse.orchestrator.validate_event "$@"\n',
        "python3": f'exec "{sys.executable}" "$@"\n',
    }
    for name, body in stubs.items():
        (bindir / name).write_text("#!/usr/bin/env bash\n" + body)
        (bindir / name).chmod(0o755)
    (tmp_path / "orchestrator" / "events").mkdir(parents=True)
    step = next(s for s in _steps() if s.get("name") == APPEND_STEP)
    r = subprocess.run(
        ["bash", "-c", step["run"]], cwd=tmp_path,
        env={"PATH": f"{bindir}:/usr/bin:/bin", "RUNNER_TEMP": str(tmp_path),
             "PYTHONPATH": str(WORKFLOW.parent.parent.parent),
             "CID": CID, "INIT": "INIT-2026-0036", "CLOSE": close,
             "PR_URL": "https://github.com/example-org/api/pull/28",
             "MERGE_SHA": "0123456789abcdef0123456789abcdef01234567",
             "GITHUB_REPOSITORY": "example-org/api", "ISSUE_NUM": "24"},
        capture_output=True, text=True,
    )
    log = tmp_path / "orchestrator" / "events" / "INIT-2026-0036.jsonl"
    events = [json.loads(line) for line in log.read_text().splitlines()] if log.is_file() else []
    return r, events


def test_event_carries_the_close_the_watcher_read(tmp_path):
    close = {"verdict": "not_met", "judged": True, "judge_disabled": False, "source": "loop"}
    r, events = _append(tmp_path, json.dumps(close))
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(events) == 1 and events[0]["source"] == "merge-watcher"
    assert events[0]["payload"] == {"pr_url": "https://github.com/example-org/api/pull/28",
                                    "merge_commit_sha": "0123456789abcdef0123456789abcdef01234567",
                                    "issue": "example-org/api#24", "close": close}


def test_event_has_no_close_when_the_watcher_read_none(tmp_path):
    r, events = _append(tmp_path, "")
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(events) == 1 and "close" not in events[0]["payload"]


def test_event_with_a_malformed_close_is_not_appended(tmp_path):
    r, events = _append(tmp_path, json.dumps({"verdict": "met", "source": "loop"}))
    assert r.returncode != 0
    assert events == []


def test_append_step_reads_the_close_from_the_decide_step():
    step = next(s for s in _steps() if s.get("name") == APPEND_STEP)
    assert step["env"]["CLOSE"] == "${{ steps.complete.outputs.close }}"


def test_header_documents_the_close_verdict():
    header = WORKFLOW.read_text().split("\nname:", 1)[0]
    assert "payload.close" in header and "judged" in header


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
