#
# Copyright 2026 Specfuse contributors.
#
"""Show an initiative as an agent in Herdr (#175).

Herdr (https://herdr.dev) is a terminal multiplexer for coding agents. A terminal shows up
in its agents list when its program reports a status with OSC 7501,
``ESC ] 7501 ; state=<state>:app=<app> ESC \\``, where ``<state>`` is one of ``working``,
``blocked``, ``done`` or ``idle``. `specfuse run` (the loop driver) reports one line per
feature; the long-running orchestrator processes, `specfuse runner` and
`specfuse poller --interval N`, report one line per initiative, as the initiative's state
rather than the last child's. The app is ``specfuse-pm:<INIT-ID>``.

This is the loop's protocol (``specfuse/loop/herdr.py``), re-implemented here because the
orchestrator does not depend on the loop package. The rules are the same:

- **When.** Inside a Herdr terminal (``HC_TERMINAL_ID`` is set); ``SPECFUSE_HERDR=1`` forces
  reporting on and ``SPECFUSE_HERDR=0`` off.
- **One reporter per terminal.** The first process that reports records its pid in
  ``SPECFUSE_HERDR_OWNER``, which its children inherit; a process whose pid is not the
  owner's reports nothing. The runner claims the terminal before it starts any loop, so
  the drivers it runs stay quiet and the initiative's line is the only one.
- **Where.** To the controlling terminal (``/dev/tty``), never stdout. No terminal, nothing
  written.
- **Holding.** With ``SPECFUSE_HERDR_HOLD=1`` the runner, at its own exit, stays in the
  foreground showing its last state until Enter. Children never get the variable: a held
  child driver would pause the whole runner.

Reports only: never raises, never changes how a pass goes or ends, and nothing reads it
back.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import TextIO

APP_PREFIX = "specfuse-pm"
ENV_SWITCH = "SPECFUSE_HERDR"
ENV_TERMINAL = "HC_TERMINAL_ID"
ENV_OWNER = "SPECFUSE_HERDR_OWNER"
ENV_HOLD = "SPECFUSE_HERDR_HOLD"

WORKING = "working"
BLOCKED = "blocked"
DONE = "done"
IDLE = "idle"
STATES = (WORKING, BLOCKED, DONE, IDLE)

_CLOSED = {"done", "abandoned"}
_BLOCKED_INITIATIVE = {"plan_review", "blocked"}
_BLOCKED_LABELS = {"state:blocked-human", "state:blocked-spec"}
_WORKING_LABELS = {"state:in-progress"}
_TRUE = ("1", "true", "yes", "on")

_TTY = "/dev/tty"


def app_name(initiative: str) -> str:
    return f"{APP_PREFIX}:{initiative}"


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """True when this process should report to Herdr (the loop's rule, unchanged)."""
    env = os.environ if env is None else env
    switch = env.get(ENV_SWITCH, "").strip().lower()
    if switch in ("0", "false", "no", "off"):
        return False
    owner = env.get(ENV_OWNER, "").strip()
    if owner and owner != str(os.getpid()):
        return False
    if switch in _TRUE:
        return True
    return bool(env.get(ENV_TERMINAL, "").strip())


def sequence(state: str, app: str) -> str:
    """The OSC 7501 escape sequence reporting *state* for *app*."""
    if state not in STATES:
        raise ValueError(f"unknown Herdr state {state!r}")
    return f"\x1b]7501;state={state}:app={app}\x1b\\"


def claim() -> None:
    """Take the terminal for this process before it starts children, so a child driver
    stays quiet. Keeps an owner already set by a parent (then this process is quiet too)."""
    os.environ.setdefault(ENV_OWNER, str(os.getpid()))


def child_env() -> dict[str, str]:
    """The environment for a child driver: this one, without the hold request."""
    env = dict(os.environ)
    env.pop(ENV_HOLD, None)
    return env


def hold_requested(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_HOLD, "").strip().lower() in _TRUE


# --------------------------------------------------------------------------- #
# the initiative's state
# --------------------------------------------------------------------------- #


def owed(next_step: dict | None) -> list[dict]:
    """The `needs_human` items a person still owes: an item carrying an `answer` (#212) is
    answered, even before `specfuse pm answer` moves it to `history.needs_human_answered`."""
    needs = (next_step or {}).get("needs_human") or []
    return [item for item in needs if isinstance(item, dict) and not item.get("answer")]


def rollup(view: dict, *, stopped: Iterable[str] = (), driving: bool = False) -> str:
    """One Herdr state for an initiative.

    *view* has the shape of `status.initiative_view` (only `state`, `next_step`,
    `features[].label`, `decisions` and `escalations` are read). *stopped* names features
    whose loop stopped for a person under the runner; *driving* is true while the runner
    runs. Closed is `done`; anything a person must do before work goes on is `blocked`;
    a feature in progress, the runner driving, or a decision owed without work stopping
    (`level: call`) is `working`; otherwise `idle`. Answered `needs_human` items are not
    owed. When the poller hands a step back after its external blockers cleared (#206), the
    `needs_human` notice it adds (`level: stops`) is what turns the initiative `blocked`.
    """
    if view.get("state") in _CLOSED:
        return DONE
    levels = {item.get("level") for item in owed(view.get("next_step"))}
    labels = {(f.get("label") or {}).get("state") for f in view.get("features") or []}
    if (view.get("state") in _BLOCKED_INITIATIVE
            or "stops" in levels
            or view.get("escalations")
            or (view.get("decisions") or {}).get("under_review")
            or labels & _BLOCKED_LABELS
            or set(stopped)):
        return BLOCKED
    if driving or "call" in levels or labels & _WORKING_LABELS:
        return WORKING
    return IDLE


def initiative_view(registry: Path, state_root: Path, *,
                    labels: Mapping[str, str | None] | None = None) -> dict:
    """What `rollup` reads, from the same sources as `specfuse pm status`, without the
    worktree lookups. *labels* (`{fid: state:* label}`) overlays labels read from GitHub."""
    from specfuse.orchestrator import decisions, status

    fm, _body = status.read_registry(registry)
    init_id = fm["correlation_id"]
    events = status.read_events(state_root, init_id)
    features = []
    for entry in fm.get("feature_graph") or fm.get("task_graph") or []:
        fid = entry["id"]
        label = (labels or {}).get(fid)
        if label:
            features.append({"id": fid, "label": {"state": label}})
        else:
            features.append({"id": fid, "label": status.label_from_events(events, f"{init_id}/{fid}")})
    escalations = [e for e in status.open_escalations(state_root, {init_id: events})
                   if e["correlation_id"] and e["correlation_id"].split("/")[0] == init_id]
    return {
        "id": init_id,
        "state": fm.get("state"),
        "next_step": fm.get("next_step"),
        "features": features,
        "decisions": decisions.summary(state_root, init_id),
        "escalations": escalations,
    }


def initiative_state(registry: Path, state_root: Path, **kw) -> str | None:
    """`rollup` of the initiative at *registry*; None when it cannot be read. Never raises."""
    labels = kw.pop("labels", None)
    try:
        return rollup(initiative_view(registry, state_root, labels=labels), **kw)
    except Exception:  # noqa: BLE001 — reporting never fails a pass
        return None


# --------------------------------------------------------------------------- #
# the reporter
# --------------------------------------------------------------------------- #


def _open_tty() -> TextIO:
    return open(_TTY, "w", encoding="utf-8")  # noqa: SIM115 — closed by caller


def _open_tty_in() -> TextIO:
    return open(_TTY, encoding="utf-8")  # noqa: SIM115 — closed by caller


class Reporter:
    """Reports one initiative's state. *active* false (a dry run) reports nothing."""

    def __init__(self, initiative: str, *, active: bool = True,
                 env: Mapping[str, str] | None = None,
                 opener: Callable[[], TextIO] | None = None):
        self.app = app_name(initiative)
        self.active = active
        self.env = env
        self.opener = opener
        self.last: str | None = None
        self._lock = threading.Lock()

    def report(self, state: str | None) -> bool:
        """Report *state* when enabled. Returns True when a sequence was written.

        None or a repeat of the last reported state writes nothing. Never raises.
        """
        try:
            if not self.active or state is None or not enabled(self.env):
                return False
            text = sequence(state, self.app)
            with self._lock:
                if state == self.last:
                    return False
                with (self.opener or _open_tty)() as tty:
                    tty.write(text)
                    tty.flush()
                self.last = state
                if self.env is None:
                    # Children inherit this and stay quiet (see the module notes).
                    claim()
            return True
        except Exception:  # noqa: BLE001 — reporting never fails a pass
            return False

    def hold(self, *, writer: Callable[[], TextIO] | None = None,
             reader: Callable[[], TextIO] = _open_tty_in) -> bool:
        """Keep running, so Herdr keeps showing the last state, until Enter.

        Does nothing unless a state was reported. Never raises; Ctrl-C or a closed
        terminal ends the hold.
        """
        state = self.last
        if state is None:
            return False
        try:
            with (writer or self.opener or _open_tty)() as out:
                out.write(f"\nspecfuse runner: {state} in Herdr. "
                          "Press Enter to return to the shell. ")
                out.flush()
            with reader() as tty_in:
                tty_in.readline()
            return True
        except (Exception, KeyboardInterrupt):  # noqa: BLE001 — ends the hold
            return False
