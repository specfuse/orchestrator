"""The human's verbatim answer on `needs_human` (#212).

`specfuse pm answer` records a person's reply to a `needs_human` item exactly as given,
moves the item to the root `history.needs_human_answered` (never deletes it), and commits.
`specfuse pm answer show` prints the stored text and its reference
`<INIT>#needs_human/<id>`, which a loop field cites. Answered items stop showing as owed.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from specfuse.orchestrator import answer, cli, herdr, poller, status, validate_frontmatter

REGISTRY = """---
correlation_id: INIT-2026-0042
state: in_progress
involved_repos:
  - acme/api
autonomy_default: review
next_step:
  summary: "Re-arm F02/T01 once the human says why"
  owner: human
  needs_human:
{needs}  updated: "2026-12-19"
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
---

# Fixture initiative
"""

NEEDS = """    - what: "Say why F02/T01 may be re-armed"
      level: stops
      since: "2026-12-19T15:40:00Z"
    - id: waiver
      what: "Approve the coverage waiver for F03"
      do: "reply in chat"
      level: call
      since: "2026-12-19T15:41:00Z"
"""

# Everything a retyping agent would get wrong: CRLF, a tab, quotes, a backslash, a colon,
# non-ASCII, an emoji, trailing spaces and a final newline.
VERBATIM = 'Re-arm it:\r\nthe flake was the "network" \\ not\tthe code — ok 😀  \n'


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / "INIT-2026-0042.md").write_text(REGISTRY.format(needs=NEEDS), encoding="utf-8")
    return root


@pytest.fixture
def git_repo(repo):
    _git(repo, "init", "--quiet")
    _git(repo, "config", "user.email", "ci@example.com")
    _git(repo, "config", "user.name", "ci")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "add", ".")
    _git(repo, "commit", "--quiet", "-m", "init")
    return repo


def _registry(root: Path) -> Path:
    return root / "features" / "INIT-2026-0042.md"


def _step(root: Path) -> dict:
    """next_step with the root `history` merged in (answers are kept in `history`)."""
    path = _registry(root)
    return poller.history_view(
        validate_frontmatter.extract_frontmatter(path.read_text(encoding="utf-8"), str(path)))


def _answer(root: Path, *args: str) -> int:
    return answer.main(["--initiative", "INIT-2026-0042", "--state-root", str(root), *args])


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #


def _fm(step_extra: dict) -> dict:
    step = {"summary": "s", "owner": "pm-agent", "updated": "2026-12-19", **step_extra}
    return {"correlation_id": "INIT-2026-0042", "state": "in_progress", "involved_repos": ["acme/api"],
            "autonomy_default": "review", "feature_graph": [], "next_step": step}


def _errors(step_extra: dict) -> list[str]:
    return validate_frontmatter.errors_for(validate_frontmatter.load_validator(), _fm(step_extra), "x")


ITEM = {"id": "nh-1", "what": "w", "level": "call", "since": "2026-12-19T00:00:00Z"}
ANSWER = {"text": "yes", "at": "2026-12-20T00:00:00Z", "via": "chat"}


def test_existing_registry_validates_unchanged(repo):
    errors, warnings = validate_frontmatter.check(_registry(repo))
    assert errors == []
    assert all("has no `id`" in w for w in warnings), "only the id warning (#305)"


@pytest.mark.parametrize("extra", [
    {"needs_human": [ITEM]},
    {"needs_human_answered": [{**ITEM, "answer": ANSWER}]},
    {"needs_human_answered": [{**ITEM, "answer": {**ANSWER, "via": "pr-review"}}]},
])
def test_ids_and_answers_accepted(extra):
    assert _errors(extra) == []


@pytest.mark.parametrize(("extra", "needle"), [
    ({"needs_human_answered": [{**ITEM, "id": None, "answer": ANSWER}]}, "id"),
    ({"needs_human_answered": [{k: v for k, v in ITEM.items() if k != "id"} | {"answer": ANSWER}]},
     "'id' is a required property"),
    ({"needs_human_answered": [ITEM]}, "'answer' is a required property"),
    ({"needs_human_answered": [{**ITEM, "answer": {**ANSWER, "via": "email"}}]}, "is not one of"),
    ({"needs_human_answered": [{**ITEM, "answer": {**ANSWER, "at": "2026-12-20"}}]}, "does not match"),
    ({"needs_human_answered": [{**ITEM, "answer": {**ANSWER, "text": ""}}]}, "should be non-empty"),
    ({"needs_human_answered": [{**ITEM, "answer": {**ANSWER, "by": "me"}}]}, "unexpected"),
    ({"needs_human": [{**ITEM, "id": "Not Kebab"}]}, "does not match"),
    ({"needs_human_answered": []}, "should be non-empty"),
    ({"needs_human": [ITEM], "needs_human_answered": [{**ITEM, "answer": ANSWER}]},
     "used more than once"),
])
def test_bad_answers_are_errors(extra, needle):
    errors = _errors(extra)
    assert errors and any(needle in e for e in errors), errors


def test_answered_item_left_in_needs_human_warns_and_is_not_owed(repo):
    step = {"summary": "s", "owner": "human", "updated": "2026-12-19",
            "needs_human": [{**ITEM, "answer": ANSWER}]}
    warnings = validate_frontmatter.needs_human_findings({"next_step": step}, "x")
    assert any("still listed as owed" in w for w in warnings)
    assert any("needs_human is missing" in w for w in warnings)  # nothing is owed any more
    assert herdr.owed(step) == []
    assert herdr.rollup({"state": "in_progress", "next_step": step}) == herdr.IDLE


# --------------------------------------------------------------------------- #
# Recording
# --------------------------------------------------------------------------- #


def test_record_by_what_moves_the_item_and_keeps_the_text_verbatim(repo, tmp_path, capsys):
    reply = tmp_path / "reply.txt"
    reply.write_bytes(VERBATIM.encode("utf-8"))
    rc = _answer(repo, "--what", "re-armed", "--via", "chat", "--text-file", str(reply),
                 "--at", "2026-12-20T09:00:00Z", "--no-commit")
    assert rc == 0
    assert "recorded INIT-2026-0042#needs_human/nh-1 (chat, 2026-12-20T09:00:00Z)" in capsys.readouterr().out
    assert validate_frontmatter.check(_registry(repo)) == ([], [])
    step = _step(repo)
    assert [i["id"] for i in step["needs_human"]] == ["waiver"]
    [done] = step["needs_human_answered"]
    assert done["id"] == "nh-1"
    assert done["what"] == "Say why F02/T01 may be re-armed"
    assert done["answer"] == {"text": VERBATIM, "at": "2026-12-20T09:00:00Z", "via": "chat"}
    # the rest of the registry is untouched
    assert _registry(repo).read_text(encoding="utf-8").endswith("# Fixture initiative\n")
    assert "feature_graph:\n  - id: F01" in _registry(repo).read_text(encoding="utf-8")


def test_record_by_id_with_text_and_default_time(repo, capsys):
    assert _answer(repo, "--id", "waiver", "--via", "issue-comment", "--text", "Waived.",
                   "--no-commit") == 0
    [done] = _step(repo)["needs_human_answered"]
    assert done["id"] == "waiver" and done["do"] == "reply in chat"
    assert done["answer"]["via"] == "issue-comment"
    assert done["answer"]["at"].endswith("Z")


def test_answering_the_last_item_removes_the_owed_list(repo):
    assert _answer(repo, "--id", "waiver", "--via", "chat", "--text", "a", "--no-commit") == 0
    assert _answer(repo, "--what", "Say why F02/T01 may be re-armed", "--via", "chat", "--text", "b",
                   "--no-commit") == 0
    step = _step(repo)
    assert "needs_human" not in step
    assert [i["id"] for i in step["needs_human_answered"]] == ["waiver", "nh-1"]
    # owner is still human, so validation warns that nothing structured is owed; not an error
    errors, warnings = validate_frontmatter.check(_registry(repo))
    assert errors == [] and warnings


def test_auto_ids_do_not_collide(repo):
    step = {"needs_human": [{"what": "a"}], "needs_human_answered": [{"id": "nh-3"}, {"id": "x"}]}
    assert answer.next_id(step) == "nh-4"


def test_text_from_stdin(repo, monkeypatch):
    class Stdin:
        buffer = type("B", (), {"read": staticmethod(lambda: VERBATIM.encode("utf-8"))})()

    monkeypatch.setattr("sys.stdin", Stdin())
    assert _answer(repo, "--id", "waiver", "--via", "chat", "--text-file", "-", "--no-commit") == 0
    assert _step(repo)["needs_human_answered"][0]["answer"]["text"] == VERBATIM


@pytest.mark.parametrize(("args", "needle"), [
    (["--id", "nope", "--via", "chat", "--text", "x"], "no owed needs_human item with id 'nope'"),
    (["--what", "zzz", "--via", "chat", "--text", "x"], "no owed needs_human item matches"),
    (["--what", "F0", "--via", "chat", "--text", "x"], "more than one"),
    (["--id", "waiver", "--via", "chat", "--text", "   "], "the answer is empty"),
    (["--id", "waiver", "--via", "chat", "--text", "x", "--at", "yesterday"], "not an ISO-8601"),
])
def test_refusals_leave_the_registry_unchanged(repo, capsys, args, needle):
    before = _registry(repo).read_bytes()
    assert _answer(repo, *args, "--no-commit") == 2
    assert needle in capsys.readouterr().err
    assert _registry(repo).read_bytes() == before


def test_bad_via_is_refused_by_the_parser(repo):
    with pytest.raises(SystemExit):
        _answer(repo, "--id", "waiver", "--via", "email", "--text", "x")


def test_answering_twice_is_refused(repo, capsys):
    assert _answer(repo, "--id", "waiver", "--via", "chat", "--text", "a", "--no-commit") == 0
    assert _answer(repo, "--id", "waiver", "--via", "chat", "--text", "b", "--no-commit") == 2
    assert "already answered" in capsys.readouterr().err
    assert _step(repo)["needs_human_answered"][0]["answer"]["text"] == "a"


def test_unknown_initiative(repo, capsys):
    assert answer.main(["--initiative", "INIT-2026-9999", "--state-root", str(repo), "--id", "x",
                        "--via", "chat", "--text", "x"]) == 2
    assert "no registry" in capsys.readouterr().err


def test_record_commits(git_repo, capsys):
    assert _answer(git_repo, "--id", "waiver", "--via", "pr-review", "--text", "Waived.") == 0
    assert "committed" in capsys.readouterr().out
    assert _git(git_repo, "log", "-1", "--format=%s").strip() == (
        "chore(pm): record the human's answer INIT-2026-0042#needs_human/waiver")
    assert _git(git_repo, "status", "--porcelain").strip() == ""


def test_record_commits_only_the_registry(git_repo):
    (git_repo / "project" / "other.md").write_text("unrelated\n")
    _git(git_repo, "add", "project/other.md")
    assert _answer(git_repo, "--id", "waiver", "--via", "chat", "--text", "ok") == 0
    assert _git(git_repo, "show", "--name-only", "--format=", "HEAD").split() == [
        "features/INIT-2026-0042.md"]
    assert "project/other.md" in _git(git_repo, "diff", "--cached", "--name-only")


def test_commit_failure_reports_but_keeps_the_answer(repo, capsys):
    # not a git repo: the answer is written, the commit fails
    assert _answer(repo, "--id", "waiver", "--via", "chat", "--text", "ok") == 1
    assert "not committed" in capsys.readouterr().err
    assert _step(repo)["needs_human_answered"][0]["answer"]["text"] == "ok"


def test_pm_answer_subcommand(repo, capsys):
    assert cli.main(["answer", "--initiative", "INIT-2026-0042", "--state-root", str(repo),
                     "--id", "waiver", "--via", "chat", "--text", "ok", "--no-commit"]) == 0
    assert cli.main(["answer", "show", "--initiative", "INIT-2026-0042", "--id", "waiver",
                     "--state-root", str(repo), "--text-only"]) == 0
    assert capsys.readouterr().out.endswith("ok")


# --------------------------------------------------------------------------- #
# Showing
# --------------------------------------------------------------------------- #


@pytest.fixture
def answered(repo, tmp_path):
    reply = tmp_path / "reply.txt"
    reply.write_bytes(VERBATIM.encode("utf-8"))
    assert _answer(repo, "--what", "re-armed", "--via", "chat", "--text-file", str(reply),
                   "--at", "2026-12-20T09:00:00Z", "--no-commit") == 0
    return repo


def _show(root: Path, *args: str) -> int:
    return answer.main(["show", "--state-root", str(root), *args])


def test_show_text_only_is_byte_for_byte(answered, capsysbinary):
    assert _show(answered, "--initiative", "INIT-2026-0042", "--id", "nh-1", "--text-only") == 0
    assert capsysbinary.readouterr().out == VERBATIM.encode("utf-8")


def test_show_json(answered, capsys):
    capsys.readouterr()
    assert _show(answered, "--ref", "INIT-2026-0042#needs_human/nh-1", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"kind": "needs_human", "ref": "INIT-2026-0042#needs_human/nh-1",
                   "initiative": "INIT-2026-0042",
                   "id": "nh-1", "what": "Say why F02/T01 may be re-armed",
                   "answer": {"text": VERBATIM, "at": "2026-12-20T09:00:00Z", "via": "chat"}}


def test_show_default_prints_the_reference_and_the_text(answered, capsys):
    capsys.readouterr()
    assert _show(answered, "--initiative", "INIT-2026-0042", "--id", "nh-1") == 0
    out = capsys.readouterr().out
    assert out.startswith("ref: INIT-2026-0042#needs_human/nh-1\nwhat: Say why F02/T01 may be re-armed\n"
                          "via: chat\nat: 2026-12-20T09:00:00Z\n\n")
    assert out.endswith(VERBATIM)


@pytest.mark.parametrize("args", [
    ["--initiative", "INIT-2026-0042", "--id", "waiver"],          # owed, not answered
    ["--initiative", "INIT-2026-0042", "--id", "nh-9"],            # unknown
    ["--ref", "INIT-2026-0042#nh-1"],                              # malformed reference
    ["--initiative", "INIT-2026-0042"],                            # no id
])
def test_show_refusals(answered, capsys, args):
    assert _show(answered, *args) == 2
    assert "error:" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# Answered items stop showing as owed
# --------------------------------------------------------------------------- #


def test_status_and_herdr_stop_showing_an_answered_item(answered, capsys):
    capsys.readouterr()
    assert status.main(["--state-root", str(answered), "--repos-root", str(answered.parent)]) == 0
    out = capsys.readouterr().out
    assert "needs you [call] Approve the coverage waiver for F03" in out
    assert "Say why F02/T01 may be re-armed" not in out
    view = herdr.initiative_view(_registry(answered), answered)
    assert herdr.rollup(view) == herdr.WORKING  # only the `call` item is still owed


def test_an_answer_is_kept_in_the_root_history(answered):
    fm = validate_frontmatter.extract_frontmatter(_registry(answered).read_text(encoding="utf-8"), "r")
    assert "needs_human_answered" not in fm["next_step"]
    assert fm["history"]["needs_human_answered"][0]["answer"]["text"] == VERBATIM


def test_an_answer_still_resolves_after_the_initiative_closes(answered, capsysbinary, monkeypatch):
    """Closing removes next_step; the reference a loop field quotes must still resolve."""
    monkeypatch.setattr(poller, "emit_event", lambda init, event, dry_run: None)
    init = poller.load_initiative(_registry(answered))
    poller.transition_initiative(init, init.state, "done", "all_tasks_done", dry_run=False,
                                 version="1.0.0")
    assert "next_step" not in validate_frontmatter.extract_frontmatter(
        _registry(answered).read_text(encoding="utf-8"), "r")
    capsysbinary.readouterr()
    assert _show(answered, "--ref", "INIT-2026-0042#needs_human/nh-1", "--text-only") == 0
    assert capsysbinary.readouterr().out == VERBATIM.encode("utf-8")


def test_an_answer_in_the_0_15_0_location_moves_to_history_on_the_next_write(repo):
    """0.15.0 kept answers under next_step: they stay readable, and the next write lifts them."""
    path = _registry(repo)
    fm = validate_frontmatter.extract_frontmatter(path.read_text(encoding="utf-8"), "r")
    step = fm["next_step"]
    step["needs_human_answered"] = [{"id": "old-1", "what": "Old question", "level": "call",
                                     "since": "2026-12-01T00:00:00Z",
                                     "answer": {"text": "Old answer", "at": "2026-12-02T00:00:00Z",
                                                "via": "chat"}}]
    text = path.read_text(encoding="utf-8")
    import yaml
    body = text.split("---\n", 2)[2]
    path.write_text("---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True) + "---\n" + body,
                    encoding="utf-8")
    assert _show(repo, "--initiative", "INIT-2026-0042", "--id", "old-1") == 0
    poller.write_next_step(path, poller.history_view(
        validate_frontmatter.extract_frontmatter(path.read_text(encoding="utf-8"), "r")))
    fm = validate_frontmatter.extract_frontmatter(path.read_text(encoding="utf-8"), "r")
    assert "needs_human_answered" not in fm["next_step"]
    assert [i["id"] for i in fm["history"]["needs_human_answered"]] == ["old-1"]
