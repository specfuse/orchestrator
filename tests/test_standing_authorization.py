"""Standing authorizations, and decisions that cite the human's words (#212).

`specfuse pm answer standing` records the human's standing instruction verbatim in the
registry's root `history.standing_authorizations`; `specfuse pm answer revoke` marks one
withdrawn and keeps it; `specfuse pm answer show --ref` and `answer.resolve` read both
`<INIT>#needs_human/<id>` and `<INIT>#standing/<id>`. A decision's `answer_ref` points at one of
them, and `specfuse pm decisions check` resolves it. The one scope, by the human's policy, is
`re-arm-non-code-failure`.
"""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import pytest

from specfuse.orchestrator import answer, decisions, poller, validate_frontmatter

INIT = "INIT-2026-0042"
REPO = Path(__file__).resolve().parent.parent
EXAMPLE = json.loads((REPO / "shared" / "schemas" / "examples" / "decision.json").read_text())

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
    - id: waiver
      what: "Approve the coverage waiver for F03"
      level: call
      since: "2026-12-19T15:41:00Z"
  updated: "2026-12-19"
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
---

# Fixture initiative
"""

DONE = """---
correlation_id: INIT-2026-0042
state: done
involved_repos:
  - acme/api
autonomy_default: review
feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
---

# Closed initiative
"""

STANDING = 'Re-arm any unit\r\nthat failed on the "bench" or the sandbox \\ not the code — ok 😀  \n'
SCOPE = "re-arm-non-code-failure"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    root = tmp_path / "orch"
    for d in ("features", "events", "project"):
        (root / d).mkdir(parents=True)
    (root / "features" / f"{INIT}.md").write_text(REGISTRY, encoding="utf-8")
    return root


def _registry(root: Path) -> Path:
    return root / "features" / f"{INIT}.md"


def _fm(root: Path) -> dict:
    path = _registry(root)
    return validate_frontmatter.extract_frontmatter(path.read_text(encoding="utf-8"), str(path))


def _standing_list(root: Path) -> list[dict]:
    return _fm(root).get("history", {}).get("standing_authorizations", [])


def _standing(root: Path, *args: str) -> int:
    return answer.main(["standing", "--initiative", INIT, "--state-root", str(root), *args])


def _revoke(root: Path, *args: str) -> int:
    return answer.main(["revoke", "--state-root", str(root), *args])


def _show(root: Path, *args: str) -> int:
    return answer.main(["show", "--state-root", str(root), *args])


def _record(root: Path, text: str = STANDING, at: str = "2026-12-10T09:00:00Z") -> None:
    assert _standing(root, "--scope", SCOPE, "--via", "chat", "--text", text, "--at", at,
                     "--no-commit") == 0


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #

ITEM = {"id": "sa-1", "text": "Re-arm infra failures.", "at": "2026-12-10T09:00:00Z", "via": "chat",
        "scope": [SCOPE]}


def _errors(items: list) -> list[str]:
    fm = {"correlation_id": INIT, "state": "in_progress", "involved_repos": ["acme/api"],
          "autonomy_default": "review", "feature_graph": [],
          "next_step": {"summary": "s", "owner": "pm-agent", "updated": "2026-12-19"},
          "history": {"standing_authorizations": items}}
    return validate_frontmatter.errors_for(validate_frontmatter.load_validator(), fm, "x")


@pytest.mark.parametrize("items", [
    [ITEM],
    [ITEM, {**ITEM, "id": "sa-2", "revoked_at": "2026-12-11T00:00:00Z", "revoked_text": "Stop."}],
])
def test_standing_authorizations_accepted(items):
    assert _errors(items) == []


@pytest.mark.parametrize(("items", "needle"), [
    ([ITEM, {**ITEM}], "used more than once in standing_authorizations"),
    ([{**ITEM, "scope": ["waiver"]}], "is not one of"),
    ([{**ITEM, "scope": ["judge-disable"]}], "is not one of"),
    ([{**ITEM, "scope": ["human-step-evidence"]}], "is not one of"),
    ([{**ITEM, "scope": []}], "should be non-empty"),
    ([{**ITEM, "revoked_at": "2026-12-11T00:00:00Z"}], "'revoked_text' is a dependency"),
    ([{**ITEM, "revoked_text": "Stop."}], "'revoked_at' is a dependency"),
    ([{k: v for k, v in ITEM.items() if k != "scope"}], "'scope' is a required property"),
    ([{**ITEM, "at": "2026-12-10"}], "does not match"),
    ([{**ITEM, "via": "email"}], "is not one of"),
    ([{**ITEM, "extra": 1}], "Additional properties"),
])
def test_bad_standing_authorizations_are_errors(items, needle):
    errors = _errors(items)
    assert errors and any(needle in e for e in errors), errors


def test_only_one_scope_exists():
    """The human's policy: a standing instruction covers only a re-arm after a non-code failure."""
    schema = json.loads((REPO / "shared" / "schemas" / "feature-frontmatter.schema.json").read_text())
    scope = schema["properties"]["history"]["properties"]["standing_authorizations"]["items"][
        "properties"]["scope"]
    assert scope["items"]["enum"] == [SCOPE] == list(answer.SCOPES)
    for excluded in ("Waivers", "AI judge", "human steps"):
        assert excluded in scope["description"]


# --------------------------------------------------------------------------- #
# Recording
# --------------------------------------------------------------------------- #


def test_record_keeps_the_text_verbatim(repo, tmp_path, capsys):
    reply = tmp_path / "standing.txt"
    reply.write_bytes(STANDING.encode("utf-8"))
    assert _standing(repo, "--scope", SCOPE, "--via", "chat", "--text-file", str(reply),
                     "--at", "2026-12-10T09:00:00Z", "--no-commit") == 0
    assert (f"recorded {INIT}#standing/sa-1 ({SCOPE}; chat, 2026-12-10T09:00:00Z)"
            in capsys.readouterr().out)
    assert validate_frontmatter.check(_registry(repo))[0] == []
    assert _standing_list(repo) == [{"id": "sa-1", "text": STANDING, "at": "2026-12-10T09:00:00Z",
                                     "via": "chat", "scope": [SCOPE]}]
    fm = _fm(repo)
    assert fm["next_step"]["needs_human"][0]["id"] == "waiver"  # next_step untouched
    assert _registry(repo).read_text(encoding="utf-8").endswith("# Fixture initiative\n")


def test_ids_increment_and_default_time(repo):
    _record(repo, "first")
    assert _standing(repo, "--scope", SCOPE, "--via", "issue-comment", "--text", "second",
                     "--no-commit") == 0
    items = _standing_list(repo)
    assert [i["id"] for i in items] == ["sa-1", "sa-2"]
    assert items[1]["at"].endswith("Z") and items[1]["via"] == "issue-comment"


def test_record_on_a_closed_initiative(repo):
    _registry(repo).write_text(DONE, encoding="utf-8")
    _record(repo)
    assert "next_step" not in _fm(repo)
    assert _standing_list(repo)[0]["id"] == "sa-1"


@pytest.mark.parametrize(("args", "needle"), [
    (["--scope", SCOPE, "--via", "chat", "--text", "  "], "is empty"),
    (["--scope", SCOPE, "--via", "chat", "--text", "x", "--at", "yesterday"], "not an ISO-8601"),
])
def test_record_refusals_leave_the_registry_unchanged(repo, capsys, args, needle):
    before = _registry(repo).read_bytes()
    assert _standing(repo, *args, "--no-commit") == 2
    assert needle in capsys.readouterr().err
    assert _registry(repo).read_bytes() == before


@pytest.mark.parametrize("scope", ["waiver", "judge-disable", "human-step-evidence"])
def test_scopes_outside_the_policy_are_refused(repo, scope):
    with pytest.raises(SystemExit):
        _standing(repo, "--scope", scope, "--via", "chat", "--text", "x", "--no-commit")


def test_record_commits(repo, capsys):
    _git(repo, "init", "--quiet")
    _git(repo, "config", "user.email", "ci@example.com")
    _git(repo, "config", "user.name", "ci")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "add", ".")
    _git(repo, "commit", "--quiet", "-m", "init")
    assert _standing(repo, "--scope", SCOPE, "--via", "chat", "--text", "ok") == 0
    assert _git(repo, "log", "-1", "--format=%s").strip() == (
        f"chore(pm): record the human's standing authorization {INIT}#standing/sa-1")
    assert _revoke(repo, "--ref", f"{INIT}#standing/sa-1", "--text", "stop") == 0
    assert _git(repo, "log", "-1", "--format=%s").strip() == (
        f"chore(pm): record the human's revocation of {INIT}#standing/sa-1")
    assert _git(repo, "status", "--porcelain").strip() == ""


# --------------------------------------------------------------------------- #
# Revoking
# --------------------------------------------------------------------------- #


def test_revoke_marks_it_and_keeps_the_record(repo, capsys):
    _record(repo)
    assert _revoke(repo, "--ref", f"{INIT}#standing/sa-1", "--text", "Ask me again.\n",
                   "--at", "2026-12-15T10:00:00Z", "--no-commit") == 0
    assert f"revoked {INIT}#standing/sa-1 (2026-12-15T10:00:00Z)" in capsys.readouterr().out
    [item] = _standing_list(repo)
    assert item["text"] == STANDING
    assert item["revoked_at"] == "2026-12-15T10:00:00Z"
    assert item["revoked_text"] == "Ask me again.\n"
    assert validate_frontmatter.check(_registry(repo))[0] == []


@pytest.mark.parametrize(("ref", "extra", "needle"), [
    (f"{INIT}#standing/sa-9", [], "no standing authorization"),
    (f"{INIT}#needs_human/waiver", [], "is not `<INIT>#standing/<id>`"),
    (f"{INIT}#sa-1", [], "is not `<INIT>#standing/<id>`"),
    (f"{INIT}#standing/sa-1", ["--at", "2026-12-01T00:00:00Z"], "before the authorization was given"),
])
def test_revoke_refusals(repo, capsys, ref, extra, needle):
    _record(repo)
    before = _registry(repo).read_bytes()
    assert _revoke(repo, "--ref", ref, "--text", "stop", *extra, "--no-commit") == 2
    assert needle in capsys.readouterr().err
    assert _registry(repo).read_bytes() == before


def test_revoking_twice_is_refused(repo, capsys):
    _record(repo)
    assert _revoke(repo, "--ref", f"{INIT}#standing/sa-1", "--text", "a", "--no-commit") == 0
    assert _revoke(repo, "--ref", f"{INIT}#standing/sa-1", "--text", "b", "--no-commit") == 2
    assert "already revoked" in capsys.readouterr().err
    assert _standing_list(repo)[0]["revoked_text"] == "a"


# --------------------------------------------------------------------------- #
# Showing and resolving
# --------------------------------------------------------------------------- #


def test_show_json_for_a_standing_ref(repo, capsys):
    _record(repo)
    capsys.readouterr()
    assert _show(repo, "--ref", f"{INIT}#standing/sa-1", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {
        "kind": "standing", "ref": f"{INIT}#standing/sa-1", "initiative": INIT, "id": "sa-1",
        "text": STANDING, "at": "2026-12-10T09:00:00Z", "via": "chat", "scope": [SCOPE],
        "revoked": False, "revoked_at": None, "revoked_text": None}
    assert _revoke(repo, "--ref", f"{INIT}#standing/sa-1", "--text", "stop",
                   "--at", "2026-12-15T10:00:00Z", "--no-commit") == 0
    capsys.readouterr()
    assert _show(repo, "--ref", f"{INIT}#standing/sa-1", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["revoked"], out["revoked_at"], out["revoked_text"]) == (
        True, "2026-12-15T10:00:00Z", "stop")


def test_show_text_only_is_byte_for_byte(repo, capsysbinary):
    _record(repo)
    capsysbinary.readouterr()
    assert _show(repo, "--ref", f"{INIT}#standing/sa-1", "--text-only") == 0
    assert capsysbinary.readouterr().out == STANDING.encode("utf-8")


def test_show_default_says_scope_and_revoked_state(repo, capsys):
    _record(repo, "Re-arm infra failures.")
    capsys.readouterr()
    assert _show(repo, "--ref", f"{INIT}#standing/sa-1") == 0
    assert capsys.readouterr().out == (
        f"ref: {INIT}#standing/sa-1\nkind: standing authorization\nscope: {SCOPE}\nvia: chat\n"
        "at: 2026-12-10T09:00:00Z\nrevoked: no\n\nRe-arm infra failures.\n")
    assert _revoke(repo, "--ref", f"{INIT}#standing/sa-1", "--text", "Stop.",
                   "--at", "2026-12-15T10:00:00Z", "--no-commit") == 0
    capsys.readouterr()
    assert _show(repo, "--ref", f"{INIT}#standing/sa-1") == 0
    out = capsys.readouterr().out
    assert "revoked: yes, at 2026-12-15T10:00:00Z\n" in out
    assert out.endswith("revoked at 2026-12-15T10:00:00Z:\nStop.\n")


def test_show_unknown_standing_ref(repo, capsys):
    assert _show(repo, "--ref", f"{INIT}#standing/sa-1") == 2
    assert "no standing authorization" in capsys.readouterr().err


def test_resolve(repo):
    _record(repo)
    assert answer.main(["--initiative", INIT, "--state-root", str(repo), "--id", "waiver",
                        "--via", "chat", "--text", "Waived.", "--at", "2026-12-11T00:00:00Z",
                        "--no-commit"]) == 0
    nh = answer.resolve(repo, f"{INIT}#needs_human/waiver")
    assert nh["kind"] == "needs_human" and nh["answer"]["text"] == "Waived."
    sa = answer.resolve(repo, f"{INIT}#standing/sa-1")
    assert sa["kind"] == "standing" and sa["scope"] == [SCOPE] and sa["revoked"] is False
    assert answer.resolve(repo, f"{INIT}#standing/sa-2") is None
    assert answer.resolve(repo, f"{INIT}#needs_human/sa-1") is None
    assert answer.resolve(repo, f"{INIT}#sa-1") is None
    assert answer.resolve(repo, "INIT-2026-9999#standing/sa-1") is None


# --------------------------------------------------------------------------- #
# Survival
# --------------------------------------------------------------------------- #


def test_kept_across_next_step_writes_and_at_close(repo, monkeypatch, capsysbinary):
    _record(repo)
    # a needs_human answer rewrites next_step: the standing list stays
    assert answer.main(["--initiative", INIT, "--state-root", str(repo), "--id", "waiver",
                        "--via", "chat", "--text", "ok", "--no-commit"]) == 0
    assert [i["id"] for i in _standing_list(repo)] == ["sa-1"]
    # closing removes next_step: the standing list stays and still resolves
    monkeypatch.setattr(poller, "emit_event", lambda init, event, dry_run: None)
    init = poller.load_initiative(_registry(repo))
    poller.transition_initiative(init, init.state, "done", "all_tasks_done", dry_run=False,
                                 version="1.0.0")
    fm = _fm(repo)
    assert fm["state"] == "done" and "next_step" not in fm
    assert _standing_list(repo)[0]["text"] == STANDING
    assert fm["history"]["needs_human_answered"][0]["id"] == "waiver"
    capsysbinary.readouterr()
    assert _show(repo, "--ref", f"{INIT}#standing/sa-1", "--text-only") == 0
    assert capsysbinary.readouterr().out == STANDING.encode("utf-8")
    # and a revocation after close is recorded
    assert _revoke(repo, "--ref", f"{INIT}#standing/sa-1", "--text", "stop", "--no-commit") == 0
    assert _standing_list(repo)[0]["revoked_text"] == "stop"


# --------------------------------------------------------------------------- #
# Decisions: answer_ref
# --------------------------------------------------------------------------- #


@pytest.fixture
def log(repo):
    """The registry with a standing authorization (given 2026-12-10) and a recorded answer
    (`waiver`), and an empty decision log."""
    _record(repo, "Re-arm infra failures.")
    assert answer.main(["--initiative", INIT, "--state-root", str(repo), "--id", "waiver",
                        "--via", "chat", "--text", "Waived.", "--no-commit"]) == 0
    (repo / "features" / f"{INIT}-decisions").mkdir()
    return repo


def _decision(did: str = "D-001", **changes) -> dict:
    d = copy.deepcopy(EXAMPLE)  # basis standing-authorization, date 2026-12-18
    d["id"] = did
    for k, v in changes.items():
        if v is None:
            d.pop(k, None)
        else:
            d[k] = v
    return d


def _human(did: str = "D-001", **changes) -> dict:
    return _decision(did, basis="human-answer", decided_by="human", confidence=None,
                     confidence_why=None, **changes)


def _write(root: Path, d: dict) -> None:
    (root / "features" / f"{INIT}-decisions" / f"{d['id']}.json").write_text(json.dumps(d, indent=2))


def _check(root: Path) -> tuple[list[str], list[str]]:
    _, findings, warnings = decisions.check_all(root, INIT)
    return [f["message"] for f in findings], [w["message"] for w in warnings]


def test_resolving_refs_pass(log):
    _write(log, _decision("D-001", answer_ref=f"{INIT}#standing/sa-1"))
    _write(log, _human("D-002", answer_ref=f"{INIT}#needs_human/waiver"))
    assert _check(log) == ([], [])


@pytest.mark.parametrize(("d", "needle"), [
    (_decision(answer_ref=f"{INIT}#standing/sa-7"), "does not resolve: no standing authorization"),
    (_human(answer_ref=f"{INIT}#needs_human/nope"), "does not resolve: no recorded answer"),
    (_decision(answer_ref=f"{INIT}#needs_human/waiver"),
     "basis standing-authorization cites INIT-2026-0042#needs_human/waiver, but must cite a standing"),
    (_human(answer_ref=f"{INIT}#standing/sa-1"),
     "basis human-answer cites INIT-2026-0042#standing/sa-1, but must cite a recorded needs_human"),
    (_decision(answer_ref="INIT-2026-0099#standing/sa-1"), "names another initiative"),
    (_decision(answer_ref=f"{INIT}#standing/sa-1", date="2026-12-09"), "after the decision's date"),
])
def test_bad_refs_are_errors(log, d, needle):
    _write(log, d)
    errors, _ = _check(log)
    assert any(needle in e for e in errors), errors


def test_malformed_ref_fails_the_schema(log):
    _write(log, _decision(answer_ref=f"{INIT}#sa-1"))
    errors, _ = _check(log)
    assert any("answer_ref: " in e and "does not match" in e for e in errors), errors


@pytest.mark.parametrize(("revoked_at", "fails"), [
    ("2026-12-17T23:00:00Z", True),   # before the decision's date
    ("2026-12-18T08:00:00Z", True),   # on the decision's date
    ("2026-12-19T08:00:00Z", False),  # after: the decision was taken while it was active
])
def test_a_revoked_standing_authorization(log, revoked_at, fails):
    assert _revoke(log, "--ref", f"{INIT}#standing/sa-1", "--text", "stop", "--at", revoked_at,
                   "--no-commit") == 0
    _write(log, _decision(answer_ref=f"{INIT}#standing/sa-1"))
    errors, _ = _check(log)
    assert bool(errors) is fails, errors
    if fails:
        assert "revoked at" in errors[0] and "on or before the decision's date 2026-12-18" in errors[0]


def test_missing_ref_is_a_warning_only(log, capsys):
    _write(log, _decision("D-001"))
    _write(log, _human("D-002"))
    _write(log, _decision("D-003", basis="agent-own-call"))
    errors, warnings = _check(log)
    assert errors == []
    assert len(warnings) == 2
    assert "basis standing-authorization without answer_ref" in warnings[0]
    assert "basis human-answer without answer_ref" in warnings[1]
    assert decisions.main(["check", "--state-root", str(log), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["findings"] == [] and len(out["warnings"]) == 2
    assert out["warnings"][0]["file"] == f"features/{INIT}-decisions/D-001.json"
    assert decisions.main(["check", "--state-root", str(log)]) == 0
    text = capsys.readouterr().out
    assert f"warning: features/{INIT}-decisions/D-001.json: basis standing-authorization" in text
    assert text.endswith("3 decision(s) checked: OK, 2 warning(s)\n")


def test_an_existing_log_without_answer_ref_still_passes(tmp_path, capsys):
    """A log written before answer_ref existed, next to a registry with no history at all."""
    (tmp_path / "features" / f"{INIT}-decisions").mkdir(parents=True)
    (tmp_path / "features" / f"{INIT}.md").write_text(f"---\ncorrelation_id: {INIT}\n---\n# Old\n")
    _write(tmp_path, _decision("D-001"))
    _write(tmp_path, _human("D-002"))
    assert decisions.check(tmp_path, INIT)[1] == []
    assert decisions.main(["check", "--state-root", str(tmp_path)]) == 0
    assert decisions.summary(tmp_path, INIT)["invalid"] == 0


def test_a_bad_ref_counts_as_invalid_and_is_left_off_the_page(log):
    _write(log, _decision("D-001", answer_ref=f"{INIT}#standing/sa-7"))
    _write(log, _human("D-002", answer_ref=f"{INIT}#needs_human/waiver"))
    assert decisions.summary(log, INIT)["invalid"] == 1
    assert decisions.main(["check", "--state-root", str(log)]) == 1


def test_unreadable_registry_skips_resolution_but_not_the_kind_rule(log):
    _registry(log).write_text("no frontmatter here\n", encoding="utf-8")
    _write(log, _decision("D-001", answer_ref=f"{INIT}#standing/sa-7"))
    _write(log, _human("D-002", answer_ref=f"{INIT}#standing/sa-1"))
    errors, _ = _check(log)
    assert not any("does not resolve" in e for e in errors)
    assert any("basis human-answer cites" in e for e in errors)
