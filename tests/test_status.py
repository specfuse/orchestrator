"""`specfuse pm status` (#153): a read-only, offline view of where initiatives stand.

The `--json` output is a contract documented in `docs/status-json.md`; the doc and the
output must name the same fields. The command writes nothing and calls no network unless
`--github` is passed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

from specfuse.orchestrator import cli, status

DOC = Path(__file__).resolve().parent.parent / "docs" / "status-json.md"

HUMAN = """---
correlation_id: INIT-2026-0036
state: in_progress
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
    depends_on: [F01]
    assigned_repo: acme/Backend
    resources:
      - {name: bench, mode: exclusive}
  - id: F03
    type: qa_authoring
    depends_on: []
    assigned_repo: acme/Backend
next_step:
  summary: "Release Backend #2379, then re-arm F02/T01"
  owner: human
  blocking_on: "Backend release"
  needs_human:
    - id: release
      what: "Release Backend #2379 to production"
      do: "gh workflow run deploy-release.yaml --repo acme/Backend"
      level: stops
      since: "2026-12-19T15:40:00Z"
  updated: "2026-12-19"
  needs_human_answered:
    - id: nh-1
      what: "Say why F02/T01 may be re-armed"
      do: "reply in chat"
      level: call
      since: "2026-12-18T09:00:00Z"
      answer:
        text: "Re-arm it: the failure was the network, not the code."
        at: "2026-12-18T09:30:00Z"
        via: chat
---

# Banking change requests
"""

LOOP = """---
correlation_id: INIT-2026-0040
state: in_progress
involved_repos:
  - acme/Backend
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/Backend
    regen:
      groups: [Orders]
      specs_ref: 3f2a9c1d0
      pr: acme/Backend#412
      acceptance: "build and generated suites green on the regen branch"
next_step:
  summary: "Loop grinds F01"
  owner: component-loop
  owner_repo: acme/Backend
  blocking_on: "the generator fix release"
  blocked_by:
    - ref: "acme/generator@0.32.*"
      kind: release
      until: published
      note: "F01 needs the fixed template"
      feature: F01
  updated: "2026-12-19"
  blocked_by_cleared:
    - ref: acme/generator#4025
      kind: issue
      until: closed
      note: "the template bug"
      cleared_at: "2026-12-17T10:00:00Z"
      evidence: "closed 2026-12-17T09:58:00Z"
---

# Second
"""

DONE = """---
correlation_id: INIT-2026-0001
state: done
involved_repos:
  - acme/Backend
autonomy_default: review
history:
  standing_authorizations:
    - id: sa-1
      text: "Re-arm infrastructure failures without asking me."
      at: "2026-11-02T09:00:00Z"
      via: chat
      scope:
        - re-arm-non-code-failure
      revoked_at: "2026-11-20T09:00:00Z"
      revoked_text: "Ask me again from now on."
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/Backend
---

# Old
"""

ESCALATION = """## Correlation ID

INIT-2026-0036/F02

## Reason

spec_level_blocker

## Agent state

stuck
"""


NOT_MET = {"verdict": "not_met", "judged": True, "judge_disabled": False, "source": "loop"}
MET = {"verdict": "met", "judged": True, "judge_disabled": False, "source": "loop"}

FOLLOW_UPS = """# Follow-ups — INIT-2026-0036/F01

Filed by the judge for gate 1.

### A request with no IBAN is accepted

**Tracked as #2018.**

**Evidence:** probe test, scratch copy only.

### T02#1

The export was never run.
"""

GAPS = [{"title": "A request with no IBAN is accepted", "tracked_as": "acme/Backend#2018"},
        {"title": "T02#1", "tracked_as": None}]


def _ev(ts, cid, etype, payload, source="pm"):
    return {"timestamp": ts, "correlation_id": cid, "event_type": etype, "source": source,
            "source_version": "1.0.0", "payload": payload}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    for d in ("features", "events", "project", "inbox/human-escalation/processed"):
        (root / d).mkdir(parents=True)
    (root / "features" / "INIT-2026-0036.md").write_text(HUMAN)
    (root / "features" / "INIT-2026-0036-plan.md").write_text("# plan, not a registry\n")
    (root / "features" / "INIT-2026-0040.md").write_text(LOOP)
    (root / "features" / "INIT-2026-0001.md").write_text(DONE)
    (root / "inbox" / "human-escalation" / "INIT-2026-0036-F02-blocker.md").write_text(ESCALATION)
    (root / "inbox" / "human-escalation" / "processed" / "INIT-2026-0036-F01-old.md").write_text(ESCALATION)
    wt = tmp_path / "wt-f02"
    wt.mkdir()
    f01 = tmp_path / "Backend" / ".specfuse" / "features" / "INIT-2026-0036-F01-requests"
    f01.mkdir(parents=True)
    (f01 / "FOLLOW-UPS.md").write_text(FOLLOW_UPS)
    events = [
        _ev("2026-12-10T10:00:00Z", "INIT-2026-0036", "feature_state_changed",
            {"from_state": "generating", "to_state": "in_progress", "trigger": "first_round_issues_opened"}),
        _ev("2026-12-10T10:01:00Z", "INIT-2026-0036/F01", "task_created", {"issue": "acme/Backend#1"}),
        _ev("2026-12-10T10:02:00Z", "INIT-2026-0036/F01", "task_ready", {"issue": "acme/Backend#1"}),
        # F01 merged with a not_met close (#229); its folder in the checkout lists the gaps.
        _ev("2026-12-12T10:00:00Z", "INIT-2026-0036/F01", "task_completed", {"close": NOT_MET},
            source="merge-watcher"),
        _ev("2026-12-13T10:00:00Z", "INIT-2026-0036/F02", "task_ready", {"issue": "acme/Backend#2"}),
        _ev("2026-12-14T10:00:00Z", "INIT-2026-0036/F02", "feature_label_changed",
            {"feature": "INIT-2026-0036/F02", "from": "state:ready", "to": "state:in-progress",
             "observed_via": "github_timeline"}),
        _ev("2026-12-14T11:00:00Z", "INIT-2026-0036/F02", "feature_dispatched",
            {"repo": "acme/Backend", "worktree": str(wt), "branch": "feat/INIT-2026-0036-F02-x"}),
        _ev("2026-12-15T09:00:00Z", "INIT-2026-0036/F02", "human_escalation",
            {"summary": "s", "reason": "spec_level_blocker",
             "inbox_file": "inbox/human-escalation/INIT-2026-0036-F02-blocker.md"}),
        _ev("2026-12-15T10:00:00Z", "INIT-2026-0036/F03", "task_completed", {}, source="qa"),
    ]
    (root / "events" / "INIT-2026-0036.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events) + "\n")
    log = root / "features" / "INIT-2026-0036-decisions"
    log.mkdir()
    example = json.loads((Path(__file__).resolve().parent.parent / "shared" / "schemas" / "examples"
                          / "decision.json").read_text())
    (log / "D-001.json").write_text(json.dumps({**example, "id": "D-001", "confidence": "low",
                                                "amends": ["F02"]}))
    (log / "D-002.json").write_text(json.dumps({**example, "id": "D-002", "basis": "human-answer",
                                                "decided_by": "human"}))
    (log / "D-003.json").write_text(json.dumps({**example, "id": "D-003", "chosen": "nope"}))
    # Shared resources (#209): F02's loop is running (a live claim) and holds the bench; the
    # bench's check command reports a holder the orchestrator did not start.
    (root / "project" / "resources.yml").write_text(
        "resources:\n  bench:\n    description: The functional-test bench.\n"
        "    check: echo nightly-run\n  e2e-users:\n    description: Standing test users.\n")
    claims = root / ".specfuse-run" / "claims"
    claims.mkdir(parents=True)
    (claims / "INIT-2026-0036-F02.json").write_text(json.dumps({
        "feature": "INIT-2026-0036/F02", "initiative": "INIT-2026-0036", "id": "F02",
        "repo": "acme/Backend", "resources": [{"name": "bench", "mode": "exclusive"}],
        "pid": os.getppid(), "host": socket.gethostname(), "started": "2026-12-14T11:00:00Z"}))
    return root


def _status(repo: Path, *args: str, capsys) -> tuple[int, str]:
    rc = status.main(["--state-root", str(repo), "--repos-root", str(repo.parent), *args])
    return rc, capsys.readouterr().out


def _json(repo: Path, capsys, *args: str) -> dict:
    rc, out = _status(repo, "--json", *args, capsys=capsys)
    assert rc == 0
    return json.loads(out)


# --------------------------------------------------------------------------- #
# the contract
# --------------------------------------------------------------------------- #


def _paths(value, prefix: str = "") -> set[str]:
    out: set[str] = set()
    if isinstance(value, dict):
        for k, v in value.items():
            p = f"{prefix}.{k}" if prefix else k
            out.add(p)
            out |= _paths(v, p)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, (dict, list)):
                out |= _paths(item, f"{prefix}[]")
    return out


def _documented() -> set[str]:
    rows = re.findall(r"^\| `([a-z_\[\].]+)` \|", DOC.read_text(), re.MULTILINE)
    return {r for r in rows if not r.startswith("--")}


def test_doc_and_output_name_the_same_fields(repo, capsys):
    produced = _paths(_json(repo, capsys, "--all")) | _paths(_json(repo, capsys, "--all", "--check-resources"))
    # an initiative's escalations have the top-level escalations' shape (documented once)
    produced = {p.replace("initiatives[].escalations[]", "escalations[]") for p in produced}
    documented = _documented()
    assert produced - documented == set(), "output fields missing from docs/status-json.md"
    assert documented - produced == set(), "documented fields the fixture output lacks"


def test_shape_and_values(repo, capsys):
    out = _json(repo, capsys)
    assert out["schema_version"] == 1
    assert out["github"] is False
    assert [i["id"] for i in out["initiatives"]] == ["INIT-2026-0036", "INIT-2026-0040"]
    init = out["initiatives"][0]
    assert init["title"] == "Banking change requests"
    assert init["registry"] == "features/INIT-2026-0036.md"
    assert init["state_since"] == "2026-12-10T10:00:00Z"
    assert init["next_step"]["needs_human"][0]["level"] == "stops"
    f01, f02, f03 = init["features"]
    assert f01["label"] == {"state": "state:done", "since": "2026-12-12T10:00:00Z", "source": "events"}
    assert f01["issue"] == "acme/Backend#1"
    assert f01["location"] is None
    assert f02["label"]["state"] == "state:in-progress"
    assert f02["depends_on"] == ["F01"]
    assert f02["location"]["source"] == "event" and f02["location"]["exists"] is True
    assert f03["label"]["state"] == "state:in-review"
    assert [e["file"] for e in out["escalations"]] == ["inbox/human-escalation/INIT-2026-0036-F02-blocker.md"]
    esc = out["escalations"][0]
    assert esc == {"file": "inbox/human-escalation/INIT-2026-0036-F02-blocker.md",
                   "correlation_id": "INIT-2026-0036/F02", "reason": "spec_level_blocker",
                   "since": "2026-12-15T09:00:00Z"}
    assert init["escalations"] == [esc]
    assert out["initiatives"][1]["escalations"] == []


def test_done_initiatives_need_all(repo, capsys):
    assert "INIT-2026-0001" in [i["id"] for i in _json(repo, capsys, "--all")["initiatives"]]


def test_initiative_filter_shows_it_whatever_its_state(repo, capsys):
    out = _json(repo, capsys, "--initiative", "INIT-2026-0001")
    assert [i["id"] for i in out["initiatives"]] == ["INIT-2026-0001"]
    assert out["initiatives"][0]["next_step"] is None


def test_unknown_initiative_exits_2(repo, capsys):
    rc, _ = _status(repo, "--initiative", "INIT-2026-9999", capsys=capsys)
    assert rc == 2


def test_no_state_root_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    monkeypatch.chdir(tmp_path)
    assert status.main([]) == 2


# --------------------------------------------------------------------------- #
# read only, offline
# --------------------------------------------------------------------------- #


def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_writes_nothing_and_calls_no_network(repo, capsys, monkeypatch):
    real_run = subprocess.run

    def guarded(cmd, *a, **kw):
        assert cmd[0] == "git", f"unexpected subprocess: {cmd}"
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(subprocess, "run", guarded)
    before = _snapshot(repo.parent)
    _status(repo, "--json", "--all", capsys=capsys)
    _status(repo, "--all", capsys=capsys)
    assert _snapshot(repo.parent) == before


def test_github_overrides_label(repo, capsys, monkeypatch):
    from specfuse.orchestrator import blockers

    monkeypatch.setattr(blockers, "gh", lambda args: '{"state": "OPEN"}')
    monkeypatch.setattr(status, "_github_labels", lambda fm, path: {
        "F01": {"state": "state:done", "issue": "acme/Backend#1"},
        "F02": {"state": "state:in-review", "issue": "acme/Backend#2"},
    } if fm["correlation_id"] == "INIT-2026-0036" else {})
    out = _json(repo, capsys, "--github")
    assert out["github"] is True
    f01, f02, _ = out["initiatives"][0]["features"]
    assert f01["label"] == {"state": "state:done", "since": "2026-12-12T10:00:00Z", "source": "github"}
    assert f02["label"] == {"state": "state:in-review", "since": None, "source": "github"}


# --------------------------------------------------------------------------- #
# label derivation
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(("etype", "payload", "source", "label"), [
    ("task_created", {}, "pm", "state:pending"),
    ("task_ready", {}, "pm", "state:ready"),
    ("task_started", {}, "component:api", "state:in-progress"),
    ("task_blocked", {"reason": "spec_level_blocker"}, "component:api", "state:blocked-spec"),
    ("task_blocked", {}, "component:api", "state:blocked-human"),
    ("task_completed", {}, "component:api", "state:in-review"),
    ("task_completed", {}, "merge-watcher", "state:done"),
    ("task_completed", {"to_state": "done"}, "human", "state:done"),
    ("feature_label_changed", {"to": "state:abandoned"}, "pm", "state:abandoned"),
    ("spec_issue_raised", {}, "pm", None),
])
def test_label_from_events(etype, payload, source, label):
    got = status.label_from_events([_ev("2026-12-01T00:00:00Z", "I/F01", etype, payload, source)], "I/F01")
    assert (got["state"] if got else None) == label


# --------------------------------------------------------------------------- #
# human view and CLI wiring
# --------------------------------------------------------------------------- #


def test_text_view(repo, capsys):
    rc, out = _status(repo, capsys=capsys)
    assert rc == 0
    assert "INIT-2026-0036  in_progress since 2026-12-10T10:00:00Z — Banking change requests" in out
    assert "needs you [stops] Release Backend #2379 to production" in out
    assert "unanswered escalations:" in out
    assert "INIT-2026-0001" not in out


def test_text_view_empty(tmp_path, capsys):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    assert status.main(["--state-root", str(root)]) == 0
    assert "no open initiatives" in capsys.readouterr().out


def test_pm_status_subcommand(repo, capsys):
    rc = cli.main(["status", "--state-root", str(repo), "--repos-root", str(repo.parent), "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["schema_version"] == 1


def test_yaml_dates_become_strings(tmp_path, monkeypatch, capsys):
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / "INIT-2026-0040.md").write_text(LOOP.replace('"2026-12-19"', "2026-12-19"))
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    out = _json(root, capsys)
    assert out["initiatives"][0]["next_step"]["updated"] == "2026-12-19"


# --------------------------------------------------------------------------- #
# decision log counts (#164)
# --------------------------------------------------------------------------- #

def test_decision_counts(repo, capsys):
    out = _json(repo, capsys, "--all")
    by_id = {i["id"]: i for i in out["initiatives"]}
    assert by_id["INIT-2026-0036"]["decisions"] == {
        "log": "features/INIT-2026-0036-decisions", "total": 3, "current": 2, "agent_taken": 1,
        "low_confidence": 1, "under_review": 0, "invalid": 1}
    assert by_id["INIT-2026-0040"]["decisions"] is None


def test_decision_counts_in_the_text_view(repo, capsys):
    _, out = _status(repo, capsys=capsys)
    assert "decisions: 2 current, 1 taken by agents (1 low confidence), 1 failing the check" in out


# --------------------------------------------------------------------------- #
# amended briefs (#208)
# --------------------------------------------------------------------------- #

def test_amended_briefs(repo, capsys):
    log = repo / "features" / "INIT-2026-0036-decisions"
    d4 = {**json.loads((log / "D-001.json").read_text()), "id": "D-004", "amends": ["F02"]}
    (log / "D-004.json").write_text(json.dumps(d4))
    (log / "D-005.json").write_text(json.dumps({**d4, "id": "D-005", "chosen": "nope"}))  # invalid
    out = _json(repo, capsys, "--initiative", "INIT-2026-0036")
    amended = {f["id"]: f["amended_by"] for f in out["initiatives"][0]["features"]}
    assert amended == {"F01": [], "F02": ["D-001", "D-004"], "F03": []}
    _, text = _status(repo, capsys=capsys)
    f02 = next(line for line in text.splitlines() if line.strip().startswith("F02 "))
    assert f02.endswith("brief amended by D-001, D-004")
    assert "amended" not in next(line for line in text.splitlines() if line.strip().startswith("F01 "))


# --------------------------------------------------------------------------- #
# shared execution resources (#209)
# --------------------------------------------------------------------------- #


def test_running_features_and_the_resources_they_hold(repo, capsys):
    out = _json(repo, capsys)
    f01, f02, f03 = out["initiatives"][0]["features"]
    assert f02["resources"] == [{"name": "bench", "mode": "exclusive"}]
    assert f02["running"]["since"] == "2026-12-14T11:00:00Z" and f02["running"]["pid"] == os.getppid()
    assert f01["running"] is None and f01["resources"] == []
    assert out["resources_checked"] is False
    by_name = {r["name"]: r for r in out["resources"]}
    assert by_name["bench"] == {"name": "bench", "description": "The functional-test bench.",
                                "declared": True,
                                "held_by": [{"feature": "INIT-2026-0036/F02", "mode": "exclusive"}],
                                "external": None}
    assert by_name["e2e-users"]["held_by"] == [] and by_name["e2e-users"]["external"] is None


def test_check_resources_runs_the_check_commands(repo, capsys):
    out = _json(repo, capsys, "--check-resources")
    assert out["resources_checked"] is True
    by_name = {r["name"]: r for r in out["resources"]}
    assert by_name["bench"]["external"] == {"holder": "nightly-run", "error": None}
    assert by_name["e2e-users"]["external"] is None  # no check command


def test_a_dead_drivers_claim_is_not_running(repo, capsys):
    proc = subprocess.Popen(["true"])
    proc.wait()
    claim = repo / ".specfuse-run" / "claims" / "INIT-2026-0036-F02.json"
    claim.write_text(claim.read_text().replace(str(os.getppid()), str(proc.pid)))
    out = _json(repo, capsys)
    assert out["initiatives"][0]["features"][1]["running"] is None
    assert claim.exists()  # status writes nothing, stale claims included


def test_resources_in_the_text_view(repo, capsys):
    _, out = _status(repo, capsys=capsys)
    assert "running (pid" in out and "holds bench (exclusive)" in out
    assert "  bench: INIT-2026-0036/F02 (exclusive)" in out
    _, out = _status(repo, "--check-resources", capsys=capsys)
    assert "bench: INIT-2026-0036/F02 (exclusive); outside the orchestrator: nightly-run" in out


# --------------------------------------------------------------------------- #
# done without a met close (#229)
# --------------------------------------------------------------------------- #


def _f01(repo: Path, capsys, *args: str) -> dict:
    return _json(repo, capsys, *args)["initiatives"][0]["features"][0]


def _f01_event(repo: Path, payload: dict, source: str = "merge-watcher", etype: str = "task_completed") -> None:
    log = repo / "events" / "INIT-2026-0036.jsonl"
    with log.open("a") as f:
        f.write(json.dumps(_ev("2026-12-20T10:00:00Z", "INIT-2026-0036/F01", etype, payload, source)) + "\n")


def test_done_without_a_met_close_is_marked_with_its_gaps(repo, capsys):
    init = _json(repo, capsys)["initiatives"][0]
    f01, f02, f03 = init["features"]
    assert f01["label"]["state"] == "state:done"
    assert f01["close"] == NOT_MET
    assert f01["close_review"] == {"reasons": ["verdict_not_met"], "gaps": GAPS}
    assert (f02["close"], f02["close_review"]) == (None, None)
    assert (f03["close"], f03["close_review"]) == (None, None)


@pytest.mark.parametrize(("close", "reasons"), [
    (None, []),
    (MET, []),
    ({**MET, "judged": False}, []),
    (NOT_MET, ["verdict_not_met"]),
    ({**MET, "verdict": "met_locally"}, ["verdict_not_met"]),
    ({**MET, "judged": False, "judge_disabled": True}, ["judge_disabled"]),
    ({**NOT_MET, "judge_disabled": True}, ["verdict_not_met", "judge_disabled"]),
    ({"verdict": None, "judged": None, "judge_disabled": None, "source": "human"}, ["human_override"]),
    ({**NOT_MET, "source": "pm"}, ["verdict_not_met", "human_override"]),
    ({**MET, "source": "human"}, ["human_override"]),
])
def test_close_reasons(close, reasons):
    assert status.close_reasons(close) == reasons


def test_a_met_close_is_carried_and_not_marked(repo, capsys):
    _f01_event(repo, {"close": MET})
    f01 = _f01(repo, capsys)
    assert f01["close"] == MET and f01["close_review"] is None


def test_a_completion_without_close_says_nothing(repo, capsys):
    _f01_event(repo, {})
    f01 = _f01(repo, capsys)
    assert f01["close"] is None and f01["close_review"] is None


def test_a_human_override_is_marked(repo, capsys):
    _f01_event(repo, {"to_state": "done", "issue": "acme/Backend#1", "note": "go",
                      "close": {"source": "human"}}, source="human")
    f01 = _f01(repo, capsys)
    assert f01["close"] == {"verdict": None, "judged": None, "judge_disabled": None, "source": "human"}
    assert f01["close_review"]["reasons"] == ["human_override"]


def test_an_agents_own_completion_carries_no_close(repo, capsys):
    # The component agent's task_completed means in review, whatever it claims about a close.
    _f01_event(repo, {"close": MET}, source="component:api")
    f01 = _f01(repo, capsys)
    assert f01["label"]["state"] == "state:in-review"
    assert f01["close"] == NOT_MET and f01["close_review"] is None


def test_a_feature_no_longer_done_is_not_marked(repo, capsys):
    _f01_event(repo, {"feature": "INIT-2026-0036/F01", "from": "state:done", "to": "state:in-progress",
                      "observed_via": "github_timeline"}, source="poller", etype="feature_label_changed")
    f01 = _f01(repo, capsys)
    assert f01["close"] == NOT_MET and f01["close_review"] is None


def test_gaps_are_unknown_when_no_checkout_holds_the_folder(repo, capsys):
    shutil.rmtree(repo.parent / "Backend")
    assert _f01(repo, capsys)["close_review"] == {"reasons": ["verdict_not_met"], "gaps": None}


def test_no_follow_ups_file_means_no_gaps(repo, capsys):
    (repo.parent / "Backend" / ".specfuse" / "features" / "INIT-2026-0036-F01-requests"
     / "FOLLOW-UPS.md").unlink()
    assert _f01(repo, capsys)["close_review"]["gaps"] == []


def test_gaps_are_read_from_the_features_own_worktree_first(repo, capsys, tmp_path):
    wt = tmp_path / "wt-f01"
    folder = wt / ".specfuse" / "features" / "INIT-2026-0036-F01-requests"
    folder.mkdir(parents=True)
    (folder / "FOLLOW-UPS.md").write_text("### Only this one\n\n**Tracked as other/repo#7.**\n")
    _f01_event(repo, {"repo": "acme/Backend", "worktree": str(wt), "branch": "feat/INIT-2026-0036-F01-x"},
               source="runner", etype="feature_dispatched")
    assert _f01(repo, capsys)["close_review"]["gaps"] == [{"title": "Only this one",
                                                           "tracked_as": "other/repo#7"}]


def test_text_view_marks_the_close_and_lists_the_gaps(repo, capsys):
    rc, out = _status(repo, capsys=capsys)
    assert "  F01 implementation   state:done" in out
    assert "      done without a met close (verdict not_met): record who accepted it and why, " \
           "or open the follow-up" in out
    assert "      gap: A request with no IBAN is accepted (tracked as acme/Backend#2018)" in out
    assert "      gap: T02#1 (not filed)" in out
    assert out.count("done without a met close") == 1


def test_text_view_says_when_the_gaps_could_not_be_read(repo, capsys):
    shutil.rmtree(repo.parent / "Backend")
    _f01_event(repo, {"close": {**NOT_MET, "judge_disabled": True, "source": "pm"}})
    rc, out = _status(repo, capsys=capsys)
    assert "done without a met close (verdict not_met, judge disabled, closed by human override)" in out
    assert "      gaps: not read (no checkout holds the feature folder)" in out


def test_feature_table_marks_the_close(repo, capsys):
    rc, out = _status(repo, "--feature-table", capsys=capsys)
    assert "| F01 | implementation | acme/Backend | acme/Backend#1 | done (close: not_met) | 2026-12-12 | - |" in out
    assert "| in-progress |" in out
