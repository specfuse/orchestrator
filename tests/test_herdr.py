"""The runner and the poller report each initiative's state to Herdr (OSC 7501) (#175).

The protocol is the loop's (`specfuse/loop/herdr.py`): on inside a Herdr terminal, one
reporter per terminal (`SPECFUSE_HERDR_OWNER`), written to the controlling terminal, never
raising. The orchestrator reports the initiative's rolled-up state, not the last child's.
"""

from __future__ import annotations

import io
import os
import sys

import pytest

from specfuse.orchestrator import herdr, poller, runner

INIT = "INIT-2026-0050"
SEQ = "\x1b]7501;state={}:app=specfuse-pm:INIT-2026-0050\x1b\\"

REGISTRY = f"""---
correlation_id: {INIT}
state: {{state}}
involved_repos:
  - acme/Backend
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/Backend
  - id: F02
    type: implementation
    depends_on: []
    assigned_repo: acme/Backend
---

# Herdr test initiative
"""

ESCALATION = f"""## Correlation ID

{INIT}/F01

## Reason

spec_level_blocker
"""


class _Tty(io.StringIO):
    """A terminal that keeps what was written after it is closed."""

    def __init__(self, sink: list):
        super().__init__()
        self._sink = sink

    def close(self) -> None:
        self._sink.append(self.getvalue())
        super().close()


@pytest.fixture
def herdr_env(monkeypatch):
    """Inside a Herdr terminal, nobody owning it yet; the terminal is captured."""
    for var in (herdr.ENV_SWITCH, herdr.ENV_OWNER, herdr.ENV_HOLD):
        # set first so teardown restores the variable even when the code sets it directly
        monkeypatch.setenv(var, "")
        monkeypatch.delenv(var)
    monkeypatch.setenv(herdr.ENV_TERMINAL, "t3")
    sink: list[str] = []
    monkeypatch.setattr(herdr, "_open_tty", lambda: _Tty(sink))
    return sink


@pytest.fixture
def state_root(tmp_path, monkeypatch):
    for d in ("features", "events", "project", "inbox/human-escalation"):
        (tmp_path / d).mkdir(parents=True)
    monkeypatch.setenv("SPECFUSE_ORCH_STATE", str(tmp_path))
    return tmp_path


def _registry(root, state="in_progress"):
    path = root / "features" / f"{INIT}.md"
    path.write_text(REGISTRY.format(state=state))
    return path


def _view(state="in_progress", labels=(), needs=(), escalations=(), under_review=0):
    return {
        "state": state,
        "next_step": {"needs_human": [{"what": "x", "level": lv, "since": "s"} for lv in needs]}
        if needs else None,
        "features": [{"id": f"F{i}", "label": {"state": lab} if lab else None}
                     for i, lab in enumerate(labels)],
        "decisions": {"under_review": under_review} if under_review is not None else None,
        "escalations": list(escalations),
    }


# --------------------------------------------------------------------------- #
# the roll-up table
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("view, kw, expected", [
    (_view("done"), {}, "done"),
    (_view("abandoned", needs=["stops"]), {}, "done"),
    (_view(needs=["stops"]), {}, "blocked"),
    (_view(escalations=[{"file": "inbox/human-escalation/x.md"}]), {}, "blocked"),
    (_view("plan_review"), {}, "blocked"),
    (_view("blocked"), {}, "blocked"),
    (_view(under_review=1), {}, "blocked"),
    (_view(labels=["state:blocked-human"]), {}, "blocked"),
    (_view(labels=["state:blocked-spec", "state:in-progress"]), {}, "blocked"),
    (_view(), {"stopped": {"F01"}}, "blocked"),
    (_view(), {"stopped": {"F01"}, "driving": True}, "blocked"),
    (_view(labels=["state:in-progress"]), {}, "working"),
    (_view(), {"driving": True}, "working"),
    (_view(needs=["call"]), {}, "working"),
    (_view(needs=["call", "stops"]), {}, "blocked"),
    (_view(labels=["state:in-review", "state:done"]), {}, "idle"),
    (_view(labels=["state:pending", None], under_review=None), {}, "idle"),
    (_view("planning"), {}, "idle"),
])
def test_rollup_table(view, kw, expected):
    assert herdr.rollup(view, **kw) == expected


def test_initiative_state_reads_registry_inbox_and_decisions(state_root):
    reg = _registry(state_root)
    assert herdr.initiative_state(reg, state_root) == "idle"
    assert herdr.initiative_state(reg, state_root, labels={"F01": "state:in-progress"}) == "working"
    (state_root / "inbox" / "human-escalation" / f"{INIT}-F01-x.md").write_text(ESCALATION)
    assert herdr.initiative_state(reg, state_root, labels={"F01": "state:in-progress"}) == "blocked"


def test_initiative_state_never_raises(state_root):
    assert herdr.initiative_state(state_root / "features" / "missing.md", state_root) is None
    bad = state_root / "features" / f"{INIT}.md"
    bad.write_text("no frontmatter")
    assert herdr.initiative_state(bad, state_root) is None


# --------------------------------------------------------------------------- #
# the emitter
# --------------------------------------------------------------------------- #


def test_reports_the_initiative_line_once_per_change(herdr_env):
    rep = herdr.Reporter(INIT)
    assert rep.report("working") is True
    assert rep.report("working") is False
    assert rep.report("blocked") is True
    assert herdr_env == [SEQ.format("working"), SEQ.format("blocked")]
    # The first write claims the terminal for this process's children, like the loop.
    assert os.environ[herdr.ENV_OWNER] == str(os.getpid())


def test_outside_herdr_nothing_is_written(herdr_env, monkeypatch):
    monkeypatch.delenv(herdr.ENV_TERMINAL)
    assert herdr.Reporter(INIT).report("blocked") is False
    assert herdr_env == []
    assert herdr.ENV_OWNER not in os.environ


def test_switch_forces_on_and_off(herdr_env, monkeypatch):
    monkeypatch.setenv(herdr.ENV_SWITCH, "0")
    assert herdr.Reporter(INIT).report("blocked") is False
    monkeypatch.delenv(herdr.ENV_TERMINAL)
    monkeypatch.setenv(herdr.ENV_SWITCH, "1")
    assert herdr.Reporter(INIT).report("blocked") is True


def test_a_process_that_does_not_own_the_terminal_stays_quiet(herdr_env, monkeypatch):
    monkeypatch.setenv(herdr.ENV_OWNER, str(os.getpid() + 1))
    assert herdr.Reporter(INIT).report("blocked") is False
    assert herdr_env == []


def test_dry_run_reports_nothing(herdr_env):
    assert herdr.Reporter(INIT, active=False).report("working") is False
    assert herdr_env == []


def test_no_terminal_and_bad_state_never_raise(herdr_env, monkeypatch):
    def no_tty():
        raise OSError("no controlling terminal")

    monkeypatch.setattr(herdr, "_open_tty", no_tty)
    assert herdr.Reporter(INIT).report("working") is False
    assert herdr.Reporter(INIT).report("sleeping") is False
    assert herdr.Reporter(INIT).report(None) is False


def test_hold_waits_for_enter_on_the_last_state(herdr_env):
    rep = herdr.Reporter(INIT)
    assert rep.hold(reader=lambda: io.StringIO("\n")) is False  # nothing reported yet
    rep.report("blocked")
    assert rep.hold(reader=lambda: io.StringIO("\n")) is True
    assert "blocked in Herdr. Press Enter to return to the shell." in herdr_env[-1]


def test_claim_keeps_a_parents_owner(herdr_env, monkeypatch):
    monkeypatch.setenv(herdr.ENV_OWNER, "1")
    herdr.claim()
    assert os.environ[herdr.ENV_OWNER] == "1"


# --------------------------------------------------------------------------- #
# the runner
# --------------------------------------------------------------------------- #


def test_child_drivers_get_the_runners_owner_and_no_hold(herdr_env, monkeypatch, tmp_path):
    monkeypatch.setenv(herdr.ENV_HOLD, "1")
    monkeypatch.setattr(runner.poller, "loop_command", lambda repo, name: ["loop"])
    envs = []

    class _R:
        returncode = 0

    def fake_run(cmd, cwd=None, env=None, **kw):
        envs.append(env)
        return _R()

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    herdr.claim()
    runner.run_poller(tmp_path / "reg.md", tmp_path, dry_run=True)
    runner.run_loop(tmp_path, "INIT-2026-0050-F01-x", dry_run=True)
    assert len(envs) == 2
    for env in envs:
        assert env[herdr.ENV_OWNER] == str(os.getpid())
        assert herdr.ENV_HOLD not in env
    assert os.environ[herdr.ENV_HOLD] == "1"  # the runner keeps it for its own exit


def _drive_runner(monkeypatch, state_root, loop_rc, *, plan_done_after=()):
    """Run `runner.main` over two features with the git/loop plumbing stubbed out."""
    reg = _registry(state_root)
    repos = state_root.parent
    seen = []  # (fid, owner in the child's env, hold in the child's env)
    ran: set[str] = set()

    class _R:
        def __init__(self, rc):
            self.returncode = rc

    def fake_run(cmd, cwd=None, env=None, **kw):  # only run_loop spawns: the rest is stubbed
        fid = cmd[cmd.index("--feature") + 1].split("-")[3]
        ran.add(fid)
        seen.append((fid, env.get(herdr.ENV_OWNER), herdr.ENV_HOLD in env))
        return _R(loop_rc[fid])

    def fake_adopted(wt, cid, fid):
        d = state_root / "wt" / f"{cid}-{fid}-slug"
        d.mkdir(parents=True, exist_ok=True)
        return d

    monkeypatch.setattr(sys, "argv", ["runner", "--feature", str(reg), "--repos-root", str(repos)])
    monkeypatch.setattr(runner, "self_provision_if_stale", lambda root: False)
    monkeypatch.setattr(runner, "run_poller", lambda *a: 0)
    monkeypatch.setattr(runner.poller, "loop_command", lambda repo, name: ["loop"])
    monkeypatch.setattr(runner, "feature_worktree", lambda *a: (state_root / "wt", "worktree"))
    monkeypatch.setattr(runner, "find_adopted_dir", fake_adopted)
    monkeypatch.setattr(runner, "plan_complete",
                        lambda d: d.name.split("-")[3] in plan_done_after and d.name.split("-")[3] in ran)
    monkeypatch.setattr(runner, "any_gate_awaiting_review", lambda d: False)
    monkeypatch.setattr(runner, "record_dispatch", lambda *a: False)
    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    return runner.main(), seen


def test_a_blocked_feature_stays_blocked_after_a_sibling_completes(herdr_env, monkeypatch,
                                                                    state_root):
    monkeypatch.setenv(herdr.ENV_HOLD, "1")
    held = []
    monkeypatch.setattr(herdr.Reporter, "hold", lambda self, **kw: held.append(self.last))
    rc, seen = _drive_runner(monkeypatch, state_root, {"F01": 1, "F02": 0},
                             plan_done_after={"F02"})
    assert rc == 0
    # Children ran with the runner as owner (so they stayed quiet) and without the hold.
    assert seen == [("F01", str(os.getpid()), False), ("F02", str(os.getpid()), False)]
    # F01's stop is not overwritten by F02's progress or completion.
    assert herdr_env == [SEQ.format("working"), SEQ.format("blocked")]
    assert held == ["blocked"]


def test_runner_reports_working_then_idle_when_nothing_stopped(herdr_env, monkeypatch, state_root):
    monkeypatch.setattr(herdr.Reporter, "hold",
                        lambda self, **kw: pytest.fail("hold without SPECFUSE_HERDR_HOLD"))
    rc, _ = _drive_runner(monkeypatch, state_root, {"F01": 0, "F02": 0},
                          plan_done_after={"F01", "F02"})
    assert rc == 0
    assert herdr_env == [SEQ.format("working"), SEQ.format("idle")]


def test_runner_reporting_errors_never_fail_the_run(herdr_env, monkeypatch, state_root):
    def broken():
        raise OSError("terminal gone")

    monkeypatch.setattr(herdr, "_open_tty", broken)
    monkeypatch.setattr(herdr, "rollup", lambda *a, **kw: 1 / 0)
    rc, seen = _drive_runner(monkeypatch, state_root, {"F01": 1, "F02": 0},
                             plan_done_after={"F02"})
    assert rc == 0 and [s[0] for s in seen] == ["F01", "F02"]


# --------------------------------------------------------------------------- #
# the poller
# --------------------------------------------------------------------------- #


def test_poller_reports_each_interval_pass_with_live_labels(herdr_env, state_root):
    reg = _registry(state_root)
    init = poller.load_initiative(reg)
    init.features["F01"].state_label = "state:in-progress"
    rep = poller.report_to_herdr(reg, init, None, dry_run=False)
    init.features["F01"].state_label = "state:blocked-human"
    assert poller.report_to_herdr(reg, init, rep, dry_run=False) is rep
    assert herdr_env == [SEQ.format("working"), SEQ.format("blocked")]


def test_poller_reporting_never_fails_a_pass(herdr_env, state_root, monkeypatch):
    monkeypatch.setattr(herdr, "initiative_state", lambda *a, **kw: 1 / 0)
    assert poller.report_to_herdr(state_root / "features" / "missing.md", None, None,
                                  dry_run=False) is None
    assert herdr_env == []


def test_one_shot_poller_reports_nothing(herdr_env, state_root, monkeypatch):
    reg = _registry(state_root)
    monkeypatch.setattr(sys, "argv", ["poller", "--feature", str(reg), "--backend", "stub"])
    monkeypatch.setattr(poller, "self_provision_if_stale", lambda root: False)
    monkeypatch.setattr(poller, "run_pass", lambda *a: None)
    assert poller.main() == 0
    assert herdr_env == []
