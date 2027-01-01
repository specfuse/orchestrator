"""#302: QA inbox artifacts (regressions and authoring-time findings) and their disposition."""
from __future__ import annotations

import json

import pytest

from specfuse.orchestrator import cli, paths, poller, qa_inbox, transition

INIT = "INIT-2026-0040"

REGISTRY = """---
correlation_id: INIT-2026-0040
state: in_progress
involved_repos: [acme/api]
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
  - id: F02
    type: qa_authoring
    depends_on: [F01]
    assigned_repo: acme/specs
next_step:
  summary: "Finish"
  owner: runner
  updated: "2026-12-20"
---

# Pilot
"""

FINDING = """---
correlation_id_feature: {init}
found_by: {init}/F02
finding_id: rf-1
severity: high
target_repo: acme/api
spec_ref: product/openapi.yaml#/paths/~1widgets/post
evidence:
  - src/widgets.py:42
{disposition}---

## Finding

The handler accepts an empty name the spec forbids.
"""

REGRESSION = """---
correlation_id_feature: {init}
test_id: widgets-create-rejects-empty
regressed_implementation_task_correlation_id: {init}/F01
failing_qa_execution_event_ts: 2026-12-20T10:00:00Z
failing_commit_sha: {sha}
test_plan_path: /product/test-plans/{init}-F02.md
target_repo: acme/api
{disposition}---

## Failed test
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    for d in ("features", "events", "project", "inbox/qa-finding", "inbox/qa-regression"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    (tmp_path / "features" / f"{INIT}.md").write_text(REGISTRY)
    monkeypatch.setattr(paths, "state_root", lambda explicit=None: tmp_path)
    return tmp_path


def _finding(root, name="INIT-2026-0040-F02-rf-1.md", init=INIT, disposition=""):
    (root / "inbox" / "qa-finding" / name).write_text(FINDING.format(init=init, disposition=disposition))


def _regression(root, name="INIT-2026-0040-F02-widgets.md", disposition=""):
    (root / "inbox" / "qa-regression" / name).write_text(
        REGRESSION.format(init=INIT, sha="a" * 40, disposition=disposition))


def _open(root):
    return qa_inbox.open_items(root, INIT, {"F01", "F02", "F03"})


def test_an_undisposed_finding_and_regression_are_open(root):
    _finding(root)
    _regression(root)
    items = _open(root)
    assert sorted(i["kind"] for i in items) == ["qa-finding", "qa-regression"]
    assert all(i["status"] == "open" for i in items)


def test_other_initiatives_artifacts_are_ignored(root):
    _finding(root, name="INIT-2026-0041-F01-rf-1.md", init="INIT-2026-0041")
    assert _open(root) == []


@pytest.mark.parametrize("disposition", [
    "disposition: feature\nfeature: F03\n",
    "disposition: deferred\nanswer_ref: INIT-2026-0040#needs_human/nh-1\n",
    "disposition: rejected\nanswer_ref: INIT-2026-0040#needs_human/nh-2\n",
])
def test_a_disposed_artifact_is_routed(root, disposition):
    _finding(root, disposition=disposition)
    assert _open(root) == []


@pytest.mark.parametrize("disposition, reason", [
    ("disposition: feature\n", "names no feature"),
    ("disposition: feature\nfeature: F09\n", "F09 is not in the feature graph"),
    ("disposition: deferred\n", "needs the person's recorded answer"),
    ("disposition: waived\n", "unknown disposition"),
])
def test_a_malformed_disposition_stays_open(root, disposition, reason):
    _finding(root, disposition=disposition)
    [item] = _open(root)
    assert item["status"] == "malformed" and reason in item["reason"]


def test_an_artifact_with_no_frontmatter_is_named_by_file(root):
    (root / "inbox" / "qa-finding" / "INIT-2026-0040-F02-rf-9.md").write_text("no frontmatter\n")
    [item] = _open(root)
    assert item["status"] == "malformed"


def test_poller_holds_the_close_on_an_open_artifact(root, capsys):
    _finding(root)
    init = poller.load_initiative(root / "features" / f"{INIT}.md")
    for f in init.features.values():
        f.state_label = "state:done"
    poller.progress_initiative(init, dry_run=False, version="1.0.0")
    out = capsys.readouterr().out
    assert "1 QA inbox artifact(s) have no disposition" in out and "INIT-2026-0040-F02-rf-1.md" in out
    log = root / "events" / f"{INIT}.jsonl"
    assert not log.is_file() or '"to_state": "done"' not in log.read_text()


def test_poller_closes_once_every_artifact_is_disposed(root):
    _finding(root, disposition="disposition: rejected\nanswer_ref: INIT-2026-0040#needs_human/nh-2\n")
    init = poller.load_initiative(root / "features" / f"{INIT}.md")
    for f in init.features.values():
        f.state_label = "state:done"
    poller.progress_initiative(init, dry_run=False, version="1.0.0")
    assert '"to_state": "done"' in (root / "events" / f"{INIT}.jsonl").read_text()


def test_transition_to_done_refuses_an_open_artifact(root):
    _regression(root)
    with pytest.raises(transition.TransitionError) as exc:
        transition.run(root, INIT, to="done", trigger="all_features_done", commit=False, dry_run=True)
    assert "no disposition" in str(exc.value) and "qa-regression" in str(exc.value)


def test_cli_lists_and_json(root, capsys):
    _finding(root)
    _regression(root, disposition="disposition: feature\nfeature: F01\n")
    assert cli.main(["inbox", "--initiative", INIT, "--state-root", str(root)]) == 1
    out = capsys.readouterr().out
    assert "open" in out and "rf-1" in out and "routed" in out
    assert cli.main(["inbox", "--initiative", INIT, "--json", "--state-root", str(root)]) == 1
    data = json.loads(capsys.readouterr().out)
    assert {i["status"] for i in data} == {"open", "routed"}


def test_cli_exit_zero_when_nothing_is_open(root, capsys):
    assert cli.main(["inbox", "--state-root", str(root)]) == 0


def test_the_finding_template_ships():
    from pathlib import Path

    text = (Path(__file__).resolve().parent.parent / "shared" / "templates" / "qa-finding.md").read_text()
    for field in ("correlation_id_feature", "found_by", "finding_id", "severity", "target_repo",
                  "spec_ref", "evidence", "disposition"):
        assert field in text


# --------------------------------------------------------------------------- #
# #313: a regression the QA agent already resolved does not hold the close
# --------------------------------------------------------------------------- #

REG_FILE = "inbox/qa-regression/INIT-2026-0040-F02-widgets.md"


def _ev(etype, ts, payload):
    ev = poller.event_skeleton(f"{INIT}/F02", etype, "qa", "1.10.0", payload)
    ev["timestamp"] = ts
    return ev


def _filed(ts):
    return _ev("qa_regression_filed", ts, {
        "implementation_task_correlation_id": f"{INIT}/F01", "test_id": "widgets-create-rejects-empty",
        "failing_qa_execution_event_ts": ts, "failing_commit_sha": "a" * 40,
        "regression_inbox_file": REG_FILE})


def _resolved(ts, filed_ts):
    return _ev("qa_regression_resolved", ts, {
        "implementation_task_correlation_id": f"{INIT}/F01", "test_id": "widgets-create-rejects-empty",
        "filed_event_ts": filed_ts, "resolving_qa_execution_event_ts": ts, "resolving_commit_sha": "d" * 40})


def _events(root, *events):
    (root / "events" / f"{INIT}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))


def test_a_resolved_regression_is_listed_resolved_and_does_not_hold(root, capsys):
    _regression(root)
    _events(root, _filed("2026-12-20T10:00:00Z"), _resolved("2026-12-22T10:00:00Z", "2026-12-20T10:00:00Z"))
    assert _open(root) == []
    [item] = qa_inbox.items(root, INIT)
    assert item["status"] == "resolved" and item["resolving_commit_sha"] == "d" * 40
    assert cli.main(["inbox", "--initiative", INIT, "--json", "--state-root", str(root)]) == 0
    assert json.loads(capsys.readouterr().out)[0]["resolving_commit_sha"] == "d" * 40


def test_a_failure_after_the_resolution_reopens_it(root):
    _regression(root, disposition="disposition: feature\nfeature: F01\n")
    _events(root, _filed("2026-12-20T10:00:00Z"), _resolved("2026-12-22T10:00:00Z", "2026-12-20T10:00:00Z"),
            _filed("2026-12-24T10:00:00Z"))
    [item] = _open(root)
    assert item["status"] == "open" and "failed again" in item["reason"]


def test_a_resolution_matched_by_pair_when_the_filing_names_no_file(root):
    _regression(root)
    filed = _filed("2026-12-20T10:00:00Z")
    filed["payload"]["regression_inbox_file"] = "inbox/qa-regression/elsewhere.md"
    _events(root, filed, _resolved("2026-12-22T10:00:00Z", "2026-12-20T10:00:00Z"))
    assert _open(root) == []


def test_a_resolution_of_another_test_does_not_count(root):
    _regression(root)
    other = _resolved("2026-12-22T10:00:00Z", "2026-12-20T10:00:00Z")
    other["payload"]["test_id"] = "another-test"
    _events(root, _filed("2026-12-20T10:00:00Z"), other)
    assert [i["status"] for i in _open(root)] == ["open"]
