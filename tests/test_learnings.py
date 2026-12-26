"""`specfuse pm learnings`: lessons that recur across component repos (#230)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from specfuse.orchestrator import cli, learnings


@pytest.fixture(autouse=True)
def _no_ambient_state_root(tmp_path, monkeypatch):
    """No orchestration repo unless a test passes --state-root."""
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    monkeypatch.chdir(tmp_path)


DOC = Path(__file__).resolve().parent.parent / "docs" / "learnings.md"


def _repo(tmp_path, name, learnings_md=None, events=None):
    """A component repo directory: `.specfuse/LEARNINGS.md` and feature event logs.

    `events` maps a feature folder name to a list of lines; a dict is dumped as JSON and
    a string is written as is (so a test can plant a malformed line).
    """
    repo = tmp_path / name
    (repo / ".specfuse" / "features").mkdir(parents=True)
    if learnings_md is not None:
        (repo / ".specfuse" / "LEARNINGS.md").write_text(learnings_md, encoding="utf-8")
    for folder, lines in (events or {}).items():
        d = repo / ".specfuse" / "features" / folder
        d.mkdir(parents=True)
        (d / "events.jsonl").write_text(
            "".join((ln if isinstance(ln, str) else json.dumps(ln)) + "\n" for ln in lines),
            encoding="utf-8")
    return repo


def _attempt(corr, ts, outcome="failed", **payload):
    return {"timestamp": ts, "correlation_id": corr, "event_type": "attempt_outcome",
            "source": "loop", "payload": {"attempt": 1, "outcome": outcome, **payload}}


def _entry(date, rule, why="It cost a blocked attempt.", how="Do it up front."):
    return (f"## {date} — {rule}\n\n**Why:** {why}\n\n**How to apply:** {how}\n\n"
            f"**Source:** FEAT-2026-0001/T03\n\n")


CLOCK = "Freeze the clock in every test that asserts on a timestamp"
CLOCK_2 = "Tests that assert on a timestamp must freeze the clock"
PIN = "Pin the formatter version the lint gate runs"
PIN_2 = "The lint gate must run a pinned formatter version"
LOCK = "Declare the lock file in produces whenever a dependency changes"


def _run(capsys, *args):
    code = learnings.main(list(args))
    return code, capsys.readouterr()


def _json(capsys, *args):
    code, out = _run(capsys, *args, "--json")
    return code, json.loads(out.out)


# --------------------------------------------------------------------------- #
# parsing LEARNINGS.md
# --------------------------------------------------------------------------- #


def test_parses_dated_heading_entries_with_blocks():
    text = "# LEARNINGS\n\nIntro prose.\n\n" + _entry("2026-06-05", CLOCK) + _entry("2026-07-01", PIN)
    entries = learnings.parse_learnings(text)
    assert [(e.date, e.rule) for e in entries] == [("2026-06-05", CLOCK), ("2026-07-01", PIN)]
    assert "blocked attempt" in entries[0].text
    assert entries[0].line == 5


def test_dated_section_gives_its_date_to_the_entries_under_it():
    text = ("# LEARNINGS\n\n## 2026-06-05 — Gate 1 (FEAT-2026-0001/Gate 1)\n\n"
            f"### L01 — {CLOCK}\n\n**Pattern.** Time moved.\n\n"
            f"### L02 — {PIN}\n\n**Pattern.** Formatter moved.\n")
    entries = learnings.parse_learnings(text)
    assert [(e.date, e.rule) for e in entries] == [("2026-06-05", CLOCK), ("2026-06-05", PIN)]
    assert entries[0].feature == "FEAT-2026-0001"


def test_parses_tagged_bullets_and_skips_fences_comments_and_structure_headings():
    text = ("# LEARNINGS\n\n## Format\n\n```\n- [FEAT-YYYY-NNNN/G1] An example that is not a lesson.\n```\n\n"
            "## Entries\n\n<!-- appended below\n- [FEAT-2026-0009/G1] Commented out.\n-->\n\n"
            f"- [FEAT-2026-0002/G1] {CLOCK}. A flaky\n  assertion cost two attempts.\n\n"
            f"- [INIT-2026-0004/F02/G1-CLOSE] {PIN}; the default moved.\n")
    entries = learnings.parse_learnings(text)
    assert [e.tag for e in entries] == ["FEAT-2026-0002/G1", "INIT-2026-0004/F02/G1-CLOSE"]
    assert entries[0].rule == CLOCK + "."
    assert "cost two attempts" in entries[0].text
    assert entries[0].date is None
    assert [e.feature for e in entries] == ["FEAT-2026-0002", "INIT-2026-0004/F02"]


def test_a_dated_lesson_followed_by_tagged_bullets_keeps_both():
    text = ("# L\n\n" + _entry("2026-06-05", CLOCK) + f"- [FEAT-2026-0002/G1] {PIN}.\n\n"
            f"## 2026-07-01 — Gate 2\n\n- [FEAT-2026-0002/G2] {LOCK}.\n")
    entries = learnings.parse_learnings(text)
    assert [(e.date, e.rule) for e in entries] == [
        ("2026-06-05", CLOCK), (None, PIN + "."), ("2026-07-01", LOCK + ".")]
    assert "Pin the formatter" not in entries[0].text
    assert entries[1].feature == "FEAT-2026-0002"


def test_undated_heading_with_a_body_is_an_entry():
    text = f"# Notes\n\n### {CLOCK}\n\nBecause time moves.\n"
    entries = learnings.parse_learnings(text)
    assert [(e.date, e.rule) for e in entries] == [(None, CLOCK)]


def test_a_rare_shared_token_weighs_more_than_a_common_one():
    a, b = learnings.tokens("gate unit quorum"), learnings.tokens("gate unit ballot")
    c, d = learnings.tokens("gate quorum ballot"), learnings.tokens("unit quorum ballot")
    weights = {"gate": 1.0, "unit": 1.0, "quorum": 3.0, "ballot": 3.0}
    assert learnings.similarity(a, b) == learnings.similarity(c, d) == 0.5
    assert learnings.similarity(a, b, weights) == 0.25   # shares the common words
    assert learnings.similarity(c, d, weights) == 0.75   # shares the rare ones


def test_tokens_are_normalised():
    assert learnings.tokens("The Tests, that `assert_on` timestamps!") == {
        "test", "assert", "timestamp"}


# --------------------------------------------------------------------------- #
# reading events
# --------------------------------------------------------------------------- #


def test_reads_non_passing_attempts_and_counts_what_it_cannot_read(tmp_path):
    repo = _repo(tmp_path, "alpha", events={"FEAT-2026-0001-x": [
        _attempt("FEAT-2026-0001/T01", "2026-06-01T10:00:00+00:00", "passed"),
        _attempt("FEAT-2026-0001/T02", "2026-06-02T10:00:00+00:00", "failed",
                 failure_class="tests", failure_signature="clock_not_frozen"),
        "{not json",
        "[1, 2]",
        "",
        {"timestamp": "2026-06-03T10:00:00+00:00", "event_type": "attempt_outcome", "payload": {}},
        {"event_type": "attempt_outcome", "correlation_id": "FEAT-2026-0001/T04",
         "payload": {"outcome": "blocked"}},
        # the fields at the top level, not under payload
        {"timestamp": "2026-06-04T10:00:00Z", "event_type": "attempt_outcome",
         "correlation_id": "FEAT-2026-0001/T05", "outcome": "failed", "failure_class": "lint"},
        {"timestamp": "2026-06-05T10:00:00Z", "event_type": "gate_started"},
    ]})
    scan = learnings.read_events(repo)
    assert scan.attempts == 5
    assert scan.malformed_lines == 2
    assert scan.attempts_without_outcome == 1
    assert scan.attempts_without_timestamp == 1
    assert [(a.outcome, a.date, a.failure_class, a.failure_signature) for a in scan.failures] == [
        ("failed", "2026-06-02", "tests", "clock_not_frozen"),
        ("blocked", None, None, None),
        ("failed", "2026-06-04", "lint", None),
    ]
    assert scan.feature_dates["FEAT-2026-0001"] == "2026-06-05"


# --------------------------------------------------------------------------- #
# clusters
# --------------------------------------------------------------------------- #


def test_reports_a_lesson_recorded_in_two_repos(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", CLOCK) + _entry("2026-06-09", PIN))
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-08-01", CLOCK_2))
    c = _repo(tmp_path, "gamma", "# L\n\n" + _entry("2026-08-02", LOCK))
    code, data = _json(capsys, "--repo", str(a), "--repo", str(b), "--repo", str(c))
    assert code == 1
    assert data["ok"] is False
    assert data["summary"] == {"entries": 4, "clusters": 1, "recurrences": 0, "identical": 0}
    (cluster,) = data["clusters"]
    assert cluster["id"] == "C01"
    assert cluster["repos"] == ["alpha", "beta"]
    assert cluster["first_recorded"] == "2026-06-05"
    assert [(e["repo"], e["date"], e["date_source"], e["rule"]) for e in cluster["entries"]] == [
        ("alpha", "2026-06-05", "heading", CLOCK), ("beta", "2026-08-01", "heading", CLOCK_2)]
    assert {"clock", "freeze", "timestamp"} <= set(cluster["keywords"])
    assert cluster["destination"] == "orchestration-learnings"
    assert cluster["reason"]
    assert data["method"]["threshold"] == learnings.THRESHOLD
    assert [r["repo"] for r in data["repos"]] == ["alpha", "beta", "gamma"]
    assert data["repos"][0]["entries"] == 2


def test_nothing_recurring_exits_zero(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", CLOCK))
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-08-01", LOCK))
    code, out = _run(capsys, "--repo", str(a), "--repo", str(b))
    assert code == 0
    assert "ok: no lesson recurs" in out.out


def test_min_repos_raises_the_bar(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", CLOCK))
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-08-01", CLOCK_2))
    code, data = _json(capsys, "--repo", str(a), "--repo", str(b), "--min-repos", "3")
    assert code == 0 and data["clusters"] == [] and data["min_repos"] == 3


def test_the_same_lesson_twice_in_one_repo_is_not_cross_repo(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", CLOCK) + _entry("2026-07-05", CLOCK_2))
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-08-01", LOCK))
    code, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert code == 0 and data["clusters"] == []


def test_output_is_deterministic_whatever_the_repo_order(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", CLOCK) + _entry("2026-06-06", PIN))
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-08-01", CLOCK_2) + _entry("2026-05-01", PIN_2))
    _, one = _json(capsys, "--repo", str(a), "--repo", str(b))
    _, two = _json(capsys, "--repo", str(b), "--repo", str(a))
    assert one["clusters"] == two["clusters"]
    assert [c["first_recorded"] for c in one["clusters"]] == ["2026-05-01", "2026-06-05"]


def test_a_shared_failure_signature_joins_lessons_worded_differently(tmp_path, capsys):
    """Too few shared tokens on their own, but both name a failure the loop records."""
    one = "A lock file missing from the declared outputs fails with `lock_file_undeclared`"
    two = "When the run ends in `lock_file_undeclared`, add the lock file and re-arm the unit"
    assert len(learnings.tokens(one) & learnings.tokens(two)) < learnings.MIN_SHARED
    events = {"FEAT-2026-0001-x": [_attempt("FEAT-2026-0001/T01", "2026-05-01T10:00:00Z",
                                            "failed", failure_signature="lock_file_undeclared")]}
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", one), events)
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-08-01", two))
    code, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert code == 1
    (cluster,) = data["clusters"]
    assert cluster["signatures"] == ["lock_file_undeclared"]
    # a failure the driver already names: a lint or driver change can refuse it earlier
    assert cluster["destination"] == "upstream-issue"


def test_identical_entries_are_seeded_not_relearned(tmp_path, capsys):
    seeded = "- [meta/first-use] Scope each acceptance criterion to the paths the unit creates.\n"
    a = _repo(tmp_path, "alpha", "# L\n\n## Entries\n\n" + seeded)
    b = _repo(tmp_path, "beta", "# L\n\n## Entries\n\n" + seeded)
    code, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert code == 0
    assert data["clusters"] == []
    assert data["summary"]["identical"] == 1
    assert data["identical"][0]["repos"] == ["alpha", "beta"]


def test_a_copied_lesson_reworded_in_a_third_repo_is_reported_with_its_copies(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", CLOCK))
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-06-06", CLOCK, why="Copied."))
    c = _repo(tmp_path, "gamma", "# L\n\n" + _entry("2026-08-01", CLOCK_2))
    _, data = _json(capsys, "--repo", str(a), "--repo", str(b), "--repo", str(c))
    assert data["summary"]["identical"] == 0
    assert data["clusters"][0]["repos"] == ["alpha", "beta", "gamma"]


# --------------------------------------------------------------------------- #
# dates for entries that carry none
# --------------------------------------------------------------------------- #


def test_an_undated_entry_takes_the_date_of_its_features_last_event(tmp_path, capsys):
    events = {"FEAT-2026-0002-y": [
        _attempt("FEAT-2026-0002/T01", "2026-03-01T10:00:00Z", "passed"),
        {"timestamp": "2026-03-04T09:00:00Z", "correlation_id": "FEAT-2026-0002/G1-CLOSE",
         "event_type": "gate_finished"}]}
    a = _repo(tmp_path, "alpha", f"# L\n\n- [FEAT-2026-0002/G1] {CLOCK}.\n", events)
    b = _repo(tmp_path, "beta", f"# L\n\n- [FEAT-2026-0077/G1] {CLOCK_2}.\n")
    _, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    (cluster,) = data["clusters"]
    assert [(e["repo"], e["date"], e["date_source"]) for e in cluster["entries"]] == [
        ("alpha", "2026-03-04", "feature-events"), ("beta", None, None)]
    assert data["repos"][1]["undated_entries"] == 1


@pytest.mark.parametrize("committed, expected", [
    ("2026-02-10", ("2026-02-10", "git-blame")),         # committed before the feature ended
    ("2026-05-20", ("2026-03-01", "feature-events")),    # a later commit reformatted the file
])
def test_an_undated_entry_takes_the_earlier_of_commit_date_and_feature_events(
        tmp_path, capsys, committed, expected):
    events = {"FEAT-2026-0002-y": [_attempt("FEAT-2026-0002/T01", "2026-03-01T10:00:00Z", "passed")]}
    a = _repo(tmp_path, "alpha", f"# L\n\n- [FEAT-2026-0002/G1] {CLOCK}.\n", events)
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-08-01", CLOCK_2))
    env = {**os.environ, "GIT_AUTHOR_DATE": f"{committed}T12:00:00+00:00",
           "GIT_COMMITTER_DATE": f"{committed}T12:00:00+00:00"}
    for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                 ["-c", "user.email=t@example.invalid", "-c", "user.name=t",
                  "-c", "commit.gpgsign=false", "commit", "-qm", "lessons"]):
        subprocess.run(["git", "-C", str(a), *args], check=True, capture_output=True, env=env)
    _, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    first = data["clusters"][0]["entries"][0]
    assert (first["repo"], first["date"], first["date_source"]) == ("alpha", *expected)


# --------------------------------------------------------------------------- #
# recurrences
# --------------------------------------------------------------------------- #


def _recurrence_repos(tmp_path):
    one = "A lock file missing from the declared outputs fails with `lock_file_undeclared`"
    two = "Declared outputs must list the lock file or the run fails `lock_file_undeclared`"
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", one))
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-09-01", two), {"FEAT-2026-0003-z": [
        # before alpha recorded the lesson: not a recurrence
        _attempt("FEAT-2026-0003/T01", "2026-06-01T10:00:00Z", "failed",
                 failure_signature="lock_file_undeclared"),
        _attempt("FEAT-2026-0003/T02", "2026-07-10T10:00:00Z", "failed",
                 failure_class="lock_file_undeclared"),
        _attempt("FEAT-2026-0003/T03", "2026-08-11T10:00:00Z", "lock_file_undeclared"),
        _attempt("FEAT-2026-0003/T04", "2026-08-12T10:00:00Z", "failed",
                 failure_signature="something_else_entirely"),
        _attempt("FEAT-2026-0003/T05", "2026-08-13T10:00:00Z", "passed"),
    ]})
    return a, b


def test_reports_failures_that_recurred_after_another_repo_recorded_the_lesson(tmp_path, capsys):
    a, b = _recurrence_repos(tmp_path)
    code, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert code == 1
    assert data["summary"]["recurrences"] == 1
    (rec,) = data["recurrences"]
    assert rec == {
        "cluster": "C01", "repo": "beta", "lesson_repo": "alpha", "lesson_date": "2026-06-05",
        "own_lesson_date": "2026-09-01", "attempts": 2, "first": "2026-07-10",
        "last": "2026-08-11", "matched_by": "signature", "signatures": ["lock_file_undeclared"],
        "sample": ["FEAT-2026-0003/T02", "FEAT-2026-0003/T03"],
    }
    # it recurred where the lesson was only local: distribute it as a rule... unless a lint can
    (cluster,) = data["clusters"]
    assert cluster["destination"] == "upstream-issue"


def test_recurrence_matched_through_cluster_keywords(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", CLOCK))
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-09-01", CLOCK_2), {"FEAT-2026-0003-z": [
        _attempt("FEAT-2026-0003/T02", "2026-07-10T10:00:00Z", "failed", failure_class="tests",
                 failure_signature="assert on timestamp: clock was not frozen"),
        _attempt("FEAT-2026-0003/T03", "2026-07-11T10:00:00Z", "failed", failure_class="tests",
                 failure_signature="AssertionError: 3 != 4"),
    ]})
    _, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    (rec,) = data["recurrences"]
    assert (rec["repo"], rec["attempts"], rec["matched_by"]) == ("beta", 1, "keywords")
    # recurred with the lesson recorded elsewhere, and nothing mechanical names it
    assert data["clusters"][0]["destination"] == "shared-rule"


def test_a_lesson_recorded_in_one_repo_is_reported_when_its_failure_recurs_elsewhere(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry(
        "2026-06-05", "A lock file missing from the declared outputs fails with `lock_file_undeclared`")
        + _entry("2026-06-20", "Re-arm after `lock_file_undeclared` only once the lock file is declared"))
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-06-01", LOCK), {"FEAT-2026-0003-z": [
        _attempt("FEAT-2026-0003/T02", "2026-07-10T10:00:00Z", "lock_file_undeclared")]})
    code, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert code == 1
    assert data["summary"]["clusters"] == 0  # no lesson is in two repos
    # one row, against the first lesson that named the signature, not one per lesson naming it
    (rec,) = data["recurrences"]
    assert (rec["repo"], rec["lesson_repo"], rec["lesson_date"], rec["attempts"]) == (
        "beta", "alpha", "2026-06-05", 1)
    (cluster,) = data["clusters"]
    assert (cluster["id"], cluster["repos"]) == (rec["cluster"], ["alpha"])
    assert cluster["destination"] == "upstream-issue"


def test_no_recurrence_without_a_dated_lesson_elsewhere(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", f"# L\n\n- [x/y] {CLOCK}.\n")
    b = _repo(tmp_path, "beta", f"# L\n\n- [x/z] {CLOCK_2}.\n", {"FEAT-2026-0003-z": [
        _attempt("FEAT-2026-0003/T02", "2026-07-10T10:00:00Z", "failed",
                 failure_signature="assert on timestamp: clock was not frozen")]})
    _, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert len(data["clusters"]) == 1 and data["recurrences"] == []


# --------------------------------------------------------------------------- #
# destinations
# --------------------------------------------------------------------------- #


def test_a_lesson_in_three_repos_is_proposed_as_a_shared_rule(tmp_path, capsys):
    repos = [_repo(tmp_path, n, "# L\n\n" + _entry(d, r)) for n, d, r in (
        ("alpha", "2026-06-05", CLOCK), ("beta", "2026-07-05", CLOCK_2),
        ("gamma", "2026-08-05", "Freeze the clock when a test asserts on a timestamp"))]
    args = [x for r in repos for x in ("--repo", str(r))]
    _, data = _json(capsys, *args)
    (cluster,) = data["clusters"]
    assert cluster["repos"] == ["alpha", "beta", "gamma"]
    assert cluster["destination"] == "shared-rule"


def test_a_lesson_about_a_lint_or_the_driver_is_proposed_upstream(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", PIN))
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-07-05", PIN_2))
    _, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert data["clusters"][0]["destination"] == "upstream-issue"


def test_state_root_marks_a_lesson_the_orchestration_log_already_holds(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", CLOCK))
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-08-01", CLOCK_2))
    orch = tmp_path / "orch"
    orch.mkdir()
    (orch / "LEARNINGS.md").write_text("# LEARNINGS\n\n" + _entry("2026-08-20", CLOCK), encoding="utf-8")
    code, data = _json(capsys, "--repo", str(a), "--repo", str(b), "--state-root", str(orch))
    assert data["clusters"][0]["in_orchestration_learnings"] is True
    assert data["state_root"] == str(orch)
    assert code == 0 and data["ok"] is True  # nothing left to promote

    code, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert data["clusters"][0]["in_orchestration_learnings"] is False and code == 1


# --------------------------------------------------------------------------- #
# the command
# --------------------------------------------------------------------------- #


def test_text_output_names_clusters_recurrences_and_destinations(tmp_path, capsys):
    a, b = _recurrence_repos(tmp_path)
    code, out = _run(capsys, "--repo", str(a), "--repo", str(b))
    assert code == 1
    assert "C01" in out.out and "alpha" in out.out and "2026-06-05" in out.out
    assert "upstream-issue" in out.out
    assert "2 attempt(s)" in out.out
    assert "1 lesson(s) in 2 or more repos, 1 recurrence(s)" in out.out


def test_never_writes_to_a_repo(tmp_path, capsys):
    a, b = _recurrence_repos(tmp_path)

    def snapshot():
        return {str(p): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for r in (a, b) for p in sorted(r.rglob("*"))}

    before = snapshot()
    _run(capsys, "--repo", str(a), "--repo", str(b))
    assert snapshot() == before

    for repo in (a, b):  # the same through git, at origin/main
        _commit_all(repo)
        subprocess.run(["git", "-C", str(repo), "update-ref", "refs/remotes/origin/main", "HEAD"],
                       check=True)
    before = snapshot()
    _, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert data["warnings"] == [] and data["summary"]["recurrences"] == 1
    assert snapshot() == before


def test_reads_the_archive_a_curation_retired_entries_into(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n")
    (a / ".specfuse" / "LEARNINGS-archive.md").write_text(
        "# Archive\n\n" + _entry("2026-06-05", CLOCK), encoding="utf-8")
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-08-01", CLOCK_2))
    _, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert [(e["repo"], e["file"]) for e in data["clusters"][0]["entries"]] == [
        ("alpha", "LEARNINGS-archive.md"), ("beta", "LEARNINGS.md")]


def _commit_all(repo, message="lessons"):
    for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                 ["-c", "user.email=t@example.invalid", "-c", "user.name=t",
                  "-c", "commit.gpgsign=false", "commit", "-qm", message]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.mark.parametrize("default", ["main", "trunk"])
def test_reads_a_clone_at_its_origin_default_branch_not_the_working_tree(tmp_path, capsys, default):
    """A clone left on a feature branch is still measured at what origin's default branch holds."""
    events = {"FEAT-2026-0003-z": [_attempt("FEAT-2026-0003/T02", "2026-07-10T10:00:00Z", "failed")]}
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", CLOCK), events)
    _commit_all(a)
    git = ["git", "-C", str(a)]
    subprocess.run([*git, "update-ref", f"refs/remotes/origin/{default}", "HEAD"], check=True)
    if default != "main":
        subprocess.run([*git, "symbolic-ref", "refs/remotes/origin/HEAD",
                        f"refs/remotes/origin/{default}"], check=True)
    # the feature branch that is checked out: the lesson gone, another one and a log added
    subprocess.run([*git, "checkout", "-q", "-b", "feat/x"], check=True)
    (a / ".specfuse" / "LEARNINGS.md").write_text("# L\n\n" + _entry("2026-06-05", LOCK), encoding="utf-8")
    new = a / ".specfuse" / "features" / "FEAT-2026-0004-w"
    new.mkdir()
    (new / "events.jsonl").write_text(json.dumps(_attempt("FEAT-2026-0004/T01", "2026-07-11T10:00:00Z")) + "\n")
    b = _repo(tmp_path, "beta", "# L\n\n" + _entry("2026-08-01", CLOCK_2))

    _, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert data["repos"][0]["ref"] == f"origin/{default}"
    assert (data["repos"][0]["event_files"], data["repos"][0]["non_passing_attempts"]) == (1, 1)
    assert data["clusters"][0]["repos"] == ["alpha", "beta"]  # the lesson on origin's branch
    # beta is not a clone: its working tree is read, and the report says so
    assert data["repos"][1]["ref"] == "working tree"
    assert len(data["warnings"]) == 1 and data["warnings"][0].startswith("beta:")

    _, out = _run(capsys, "--repo", str(a), "--repo", str(b))
    assert f"alpha (origin/{default})" in out.out and "warning: beta:" in out.out


def test_a_repo_without_a_learnings_file_is_a_note_not_an_error(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", CLOCK))
    b = tmp_path / "bare"
    b.mkdir()
    code, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert code == 0
    assert data["repos"][1]["learnings_file"] is False and data["repos"][1]["notes"]


@pytest.mark.parametrize("extra", [["--repo", "MISSING"], ["--min-repos", "0"],
                                   ["--state-root", "MISSING"]])
def test_usage_errors_exit_2(tmp_path, capsys, extra):
    a = _repo(tmp_path, "alpha", "# L\n")
    args = [str(tmp_path / "nope") if x == "MISSING" else x for x in extra]
    code, out = _run(capsys, "--repo", str(a), *args)
    assert code == 2 and "error:" in out.err


def test_two_repos_with_the_same_directory_name_are_told_apart(tmp_path, capsys):
    a = _repo(tmp_path / "one", "app", "# L\n\n" + _entry("2026-06-05", CLOCK))
    b = _repo(tmp_path / "two", "app", "# L\n\n" + _entry("2026-08-01", CLOCK_2))
    _, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    assert len(set(data["clusters"][0]["repos"])) == 2


def test_cli_dispatches_pm_learnings(tmp_path, capsys):
    a = _repo(tmp_path, "alpha", "# L\n\n" + _entry("2026-06-05", CLOCK))
    assert cli.main(["learnings", "--repo", str(a)]) == 0
    assert "ok: no lesson recurs" in capsys.readouterr().out


def test_every_json_field_and_threshold_is_documented(tmp_path, capsys):
    a, b = _recurrence_repos(tmp_path)
    _, data = _json(capsys, "--repo", str(a), "--repo", str(b))
    doc = DOC.read_text(encoding="utf-8")

    def keys(value):
        if isinstance(value, dict):
            return set(value) | {k for v in value.values() for k in keys(v)}
        if isinstance(value, list):
            return {k for v in value for k in keys(v)}
        return set()

    # `identical` is empty here; its entries carry `rule` and `repos`, checked with the rest
    missing = {k for k in keys(data) if f"`{k}`" not in doc}
    assert missing == set(), "output fields missing from docs/learnings.md"
    for value in (learnings.THRESHOLD, learnings.THRESHOLD_SIGNATURE, learnings.MIN_SHARED,
                  learnings.MIN_SHARED_SIGNATURE, learnings.KEYWORD_HITS):
        assert f"**{value}**" in doc
    for word in learnings.TOOLING:
        assert f"`{word}`" in doc
    for destination in (learnings.ORCHESTRATION, learnings.SHARED_RULE, learnings.UPSTREAM):
        assert f"`{destination}`" in doc
