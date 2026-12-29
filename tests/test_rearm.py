"""Re-arm a unit the environment refused, under the standing authorization (#252).

The runner re-arms a `could_not_run` / `environment` unit citing an active standing
authorization for `re-arm-non-code-failure`, once the feature's preflight checks pass, at most
twice; the write matches `/unblock-wu`'s and carries what the loop's lint requires.
"""

from __future__ import annotations

import argparse
import json

import pytest
import yaml

from specfuse.orchestrator import rearm, runner

A = "INIT-2026-0121"


def _registry(standing="", preflight="    preflight: [env-up]\n"):
    return f"""---
correlation_id: {A}
state: in_progress
involved_repos: [acme/api]
autonomy_default: review
next_step:
  summary: "go"
  owner: runner
  updated: "2026-12-20"
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
{preflight}{standing}---

# A
"""


ACTIVE = """history:
  standing_authorizations:
    - {id: sa-1, text: "Re-arm infrastructure failures without asking me.", at: "2026-12-01T00:00:00Z", via: chat, scope: [re-arm-non-code-failure]}
"""
REVOKED = """history:
  standing_authorizations:
    - {id: sa-1, text: "x", at: "2026-12-01T00:00:00Z", via: chat, scope: [re-arm-non-code-failure], revoked_at: "2026-12-02T00:00:00Z", revoked_text: "ask me"}
"""
WRONG_SCOPE = """history:
  standing_authorizations:
    - {id: sa-1, text: "x", at: "2026-12-01T00:00:00Z", via: chat, scope: [something-else]}
"""

WU = """---
id: INIT-2026-0121/F01/T02
type: implementation
status: blocked_human
attempts: 1
escalation_reason: could_not_run
cost_usd: 0.4
duration_seconds: 120.0
produces:
  - src/x.py
---

# T02
"""


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / f"{A}.md").write_text(_registry(ACTIVE))
    (root / "project" / "preflight.yml").write_text("checks:\n  env-up:\n    command: 'test -f env.ok'\n")
    (root / "env.ok").write_text("")
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(root))
    return root


@pytest.fixture
def feature(tmp_path):
    fdir = tmp_path / "wt" / ".specfuse" / "features" / f"{A}-F01-x"
    fdir.mkdir(parents=True)
    (fdir / "WU-02-x.md").write_text(WU)
    return fdir


def _refused(fdir, failure_class="environment", outcome="could_not_run"):
    with (fdir / "events.jsonl").open("a") as fh:
        fh.write(json.dumps({"event_type": "attempt_outcome", "correlation_id": f"{A}/F01/T02",
                             "timestamp": "2026-12-20T10:00:00+00:00", "payload": {
                                 "attempt": 1, "outcome": outcome, "failure_class": failure_class,
                                 "gate": "tests", "command": "dotnet test X.csproj",
                                 "marker": "connection refused",
                                 "output": "SqlException: A network-related error: connection refused"}}) + "\n")


ENTRY = {"id": "F01", "type": "implementation", "preflight": ["env-up"]}


def _fm(path):
    text = path.read_text()
    return yaml.safe_load(text[3:text.index("\n---", 3)])


def test_rearms_an_environment_refusal_once_preflight_passes(state, feature, capsys):
    _refused(feature)
    assert rearm.standing_rearm(state, A, ENTRY, feature, dry_run=False) == [f"{A}/F01/T02"]
    fm = _fm(feature / "WU-02-x.md")
    assert fm["status"] == "pending" and fm["attempts"] == 0 and fm["re_arm_count"] == 1
    (entry,) = fm["re_arm_history"]
    assert entry["answer_ref"] == f"{A}#standing/sa-1"
    assert entry["prior_status"] == "blocked_human" and entry["prior_attempts"] == 1
    assert entry["prior_cost_usd"] == 0.4
    assert entry["failure_evidence"] == {"command": "dotnet test X.csproj",
                                         "output": "SqlException: A network-related error: connection refused"}
    assert "standing authorization" in entry["reason"] and entry["timestamp"]
    assert fm["produces"] == ["src/x.py"]  # the rest of the frontmatter is kept
    assert f"[re-armed] {A}/F01/T02 under {A}#standing/sa-1" in capsys.readouterr().out


def test_a_second_rearm_appends_and_the_third_is_refused(state, feature):
    for _ in range(2):
        _refused(feature)
        rearm.standing_rearm(state, A, ENTRY, feature, dry_run=False)
        text = (feature / "WU-02-x.md").read_text()
        (feature / "WU-02-x.md").write_text(text.replace("status: pending", "status: blocked_human"))
    fm = _fm(feature / "WU-02-x.md")
    assert fm["re_arm_count"] == 2 and len(fm["re_arm_history"]) == 2
    _refused(feature)
    assert rearm.standing_rearm(state, A, ENTRY, feature, dry_run=False) == []


@pytest.mark.parametrize("change, needle", [
    (lambda s, f: _refused(f, failure_class="sandbox"), "refused by the sandbox"),
    (lambda s, f: (s / "features" / f"{A}.md").write_text(_registry(REVOKED)), "no active standing"),
    (lambda s, f: (s / "features" / f"{A}.md").write_text(_registry(WRONG_SCOPE)), "no active standing"),
    (lambda s, f: (s / "env.ok").unlink(), "preflight checks still fail"),
])
def test_anything_else_stays_with_the_person(state, feature, capsys, change, needle):
    _refused(feature)
    change(state, feature)
    assert rearm.standing_rearm(state, A, ENTRY, feature, dry_run=False) == []
    assert needle in capsys.readouterr().out
    assert _fm(feature / "WU-02-x.md")["status"] == "blocked_human"


def test_a_code_failure_is_never_touched(state, feature, capsys):
    _refused(feature, outcome="failed", failure_class="test")
    assert rearm.standing_rearm(state, A, ENTRY, feature, dry_run=False) == []
    assert capsys.readouterr().out == ""


def test_a_feature_without_checks_stays_with_the_person(state, feature, capsys):
    _refused(feature)
    assert rearm.standing_rearm(state, A, {"id": "F01"}, feature, dry_run=False) == []
    assert "declares no preflight check" in capsys.readouterr().out


def test_the_runner_rearms_and_runs_the_unit_again(state, feature, tmp_path, monkeypatch, capsys):
    _refused(feature)
    loops = []

    def fake_loop(path, name, dry_run):
        loops.append(name)
        return 1  # blocked: the first time on the refusal, then (still blocked) after the re-arm

    monkeypatch.setattr(runner, "run_poller", lambda *a, **k: 0)
    monkeypatch.setattr(runner.poller, "loop_command", lambda *a, **k: ["loop"])
    monkeypatch.setattr(runner, "feature_worktree", lambda *a, **k: (tmp_path / "wt", "worktree"))
    monkeypatch.setattr(runner, "find_adopted_dir", lambda *a: feature)
    monkeypatch.setattr(runner, "plan_complete", lambda *a, **k: False)
    monkeypatch.setattr(runner, "record_dispatch", lambda *a, **k: False)
    monkeypatch.setattr(runner, "run_loop", fake_loop)

    class _Line:
        def update(self, *a):
            pass

        def note(self, *a):
            pass

    args = argparse.Namespace(dry_run=False, approve=False)
    assert runner.drive(args, state / "features" / f"{A}.md", tmp_path, A, ["acme/api"], _Line()) == 0
    assert len(loops) == 2  # re-armed once, then the unit (still pending in this stub) ran again
    assert _fm(feature / "WU-02-x.md")["re_arm_count"] == 1
