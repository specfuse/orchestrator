#
# Copyright 2026 Specfuse contributors.
#
"""`specfuse pm answer`: record a person's answer to a `needs_human` item, verbatim (#212).

Some loop fields must be in the human's own words: a re-arm reason, a judge-disable
reason, a waiver, the evidence for a human step. The PM asks through
`next_step.needs_human` (#152); the human replies in chat, on an issue or in a review. This
command keeps that reply exactly as given, so the PM copies it into the loop field instead
of retyping it, and the field can point back at it:

- the item gets an `answer: {text, at, via}` and a stable `id` (assigned when missing);
- it moves from `next_step.needs_human` to the registry's root `history.needs_human_answered`
  (never deleted, and kept when next_step is removed at done or abandoned),
  so it stops showing as owed;
- the registry is validated and committed (unless `--no-commit`).

`specfuse pm answer show` prints a stored answer and its reference,
`<INIT>#needs_human/<id>`, the string a loop field cites.

A standing authorization is the human's standing instruction ("accept your recommendations"),
recorded the same way, verbatim, in the registry's root `history.standing_authorizations`, and
cited as `<INIT>#standing/<id>`. Its `scope` is a closed list with one value,
`re-arm-non-code-failure`: it may cover only re-arming a work unit after a failure that is not
the code's fault (environment, infrastructure, flaky tooling, a harness or sandbox problem).
Waivers, disabling the AI judge and the evidence of a human step are deliberately not scopes:
each needs a recorded needs_human answer for that case. `specfuse pm answer revoke` marks a
standing authorization withdrawn and keeps the record.

Usage:
    specfuse pm answer --initiative INIT-2026-0001 --id nh-1 --via chat --text "Go ahead."
    specfuse pm answer --initiative INIT-2026-0001 --what "Approve the waiver" \\
        --via issue-comment --text-file reply.txt      # `-` reads stdin
    specfuse pm answer show --initiative INIT-2026-0001 --id nh-1 [--json | --text-only]
    specfuse pm answer show --ref "INIT-2026-0001#needs_human/nh-1"
    specfuse pm answer standing --initiative INIT-2026-0001 --scope re-arm-non-code-failure \\
        --via chat --text "Re-arm after an infrastructure failure without asking me."
    specfuse pm answer revoke --ref "INIT-2026-0001#standing/sa-1" --text "Ask me again."
    specfuse pm answer show --ref "INIT-2026-0001#standing/sa-1" --json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

from specfuse.orchestrator import paths, poller, status

VIA = ("chat", "issue-comment", "pr-review", "pr-comment")
_INIT = re.compile(r"^INIT-\d{4}-\d{4}$")
# The two kinds of reference a loop field or a decision cites: a recorded needs_human answer
# and a standing authorization.
NEEDS_HUMAN = "needs_human"
STANDING = "standing"
_REF = re.compile(r"^(?P<init>INIT-\d{4}-\d{4})#(?P<kind>needs_human|standing)/"
                  r"(?P<id>[a-z0-9][a-z0-9-]{0,63})$")
# What a standing authorization may cover. One value, by the human's policy: waivers, disabling
# the AI judge and the evidence of a human step always need a recorded needs_human answer.
SCOPES = ("re-arm-non-code-failure",)
STANDING_KEY = "standing_authorizations"
_AUTO_STANDING_ID = re.compile(r"^sa-(\d+)$")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_AUTO_ID = re.compile(r"^nh-(\d+)$")
_DT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


class AnswerError(Exception):
    """A request this command refuses: printed as `error: …`, exit 2."""


def reference(initiative: str, item_id: str) -> str:
    """The string a loop field cites for an answer: `<INIT>#needs_human/<id>`."""
    return f"{initiative}#needs_human/{item_id}"


def standing_reference(initiative: str, item_id: str) -> str:
    """The string a re-arm or a decision cites for a standing authorization: `<INIT>#standing/<id>`."""
    return f"{initiative}#standing/{item_id}"


def parse_ref(ref: str) -> tuple[str, str, str] | None:
    """(kind, initiative, id) of `<INIT>#needs_human/<id>` or `<INIT>#standing/<id>`; None
    when *ref* is neither."""
    m = _REF.match(ref or "") if isinstance(ref, str) else None
    return (m.group("kind"), m.group("init"), m.group("id")) if m else None


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _registry(state_root: Path, initiative: str) -> Path:
    if not _INIT.match(initiative or ""):
        raise AnswerError(f"{initiative!r} is not an initiative id (INIT-YYYY-NNNN)")
    path = state_root / "features" / f"{initiative}.md"
    if not path.is_file():
        raise AnswerError(f"no registry features/{initiative}.md")
    return path


def _step(path: Path) -> dict:
    """The registry's next_step, with the answered history (kept in the root `history` block)
    merged in, so ids stay unique across both and an answer is found wherever it is kept."""
    fm, _body = status.read_registry(path)
    if not isinstance(fm.get("next_step"), dict):
        raise AnswerError(f"{path.name} has no next_step, so nothing is owed")
    return poller.history_view(fm)


def _answers(path: Path) -> dict:
    """Every recorded answer of the registry, open or closed: the root `history` block and
    next_step's lists (an initiative at done or abandoned has no next_step)."""
    fm, _body = status.read_registry(path)
    return poller.history_view(fm)


def _ids(step: dict) -> set[str]:
    return {item["id"] for key in ("needs_human", "needs_human_answered")
            for item in step.get(key) or [] if isinstance(item, dict) and item.get("id")}


def next_id(step: dict) -> str:
    """`nh-<N>`, one above the highest `nh-` number used on the step."""
    numbers = [int(m.group(1)) for i in _ids(step) if (m := _AUTO_ID.match(i))]
    return f"nh-{max(numbers, default=0) + 1}"


def select(step: dict, *, item_id: str | None = None, what: str | None = None) -> int:
    """Index in `needs_human` of the item named by *item_id*, or by *what* (the exact text,
    else the one item whose `what` contains it, case ignored)."""
    needs = [i for i in step.get("needs_human") or [] if isinstance(i, dict)]
    answered = {i.get("id") for i in step.get("needs_human_answered") or [] if isinstance(i, dict)}
    if item_id is not None:
        for n, item in enumerate(needs):
            if item.get("id") == item_id:
                return n
        if item_id in answered:
            raise AnswerError(f"needs_human {item_id!r} is already answered "
                              "(see `specfuse pm answer show`)")
        raise AnswerError(f"no owed needs_human item with id {item_id!r}{_listing(needs)}")
    exact = [n for n, item in enumerate(needs) if item.get("what") == what]
    if len(exact) == 1:
        return exact[0]
    loose = [n for n, item in enumerate(needs)
             if str(what).casefold() in str(item.get("what", "")).casefold()]
    if len(exact) > 1 or len(loose) > 1:
        raise AnswerError(f"{what!r} names more than one needs_human item; pass --id"
                          f"{_listing(needs)}")
    if not loose:
        raise AnswerError(f"no owed needs_human item matches {what!r}{_listing(needs)}")
    return loose[0]


def _listing(needs: list[dict]) -> str:
    if not needs:
        return " (nothing is owed)"
    text = "; owed: " + "; ".join(f"[{i.get('id') or 'no id'}] {i.get('what')}" for i in needs)
    if any(not i.get("id") for i in needs):
        text += (" — give each item an `id` (`id: nh-1`, unique on the step) in the registry's "
                 "next_step.needs_human, then answer with --id (#305)")
    return text


def answered_step(step: dict, index: int, *, text: str, via: str, at: str) -> tuple[dict, dict]:
    """(*step* with `needs_human[index]` answered and moved to `needs_human_answered`, the
    moved item). Assigns an id when the item has none."""
    needs = list(step.get("needs_human") or [])
    item = dict(needs.pop(index))
    item.setdefault("id", next_id(step))
    item["answer"] = {"text": text, "at": at, "via": via}
    new = dict(step)
    if needs:
        new["needs_human"] = needs
    else:
        new.pop("needs_human", None)
    new["needs_human_answered"] = list(step.get("needs_human_answered") or []) + [item]
    return new, item


def find_answer(step: dict, item_id: str) -> dict | None:
    """The answered item *item_id*: from `needs_human_answered`, else an item in
    `needs_human` that carries an answer."""
    for key in ("needs_human_answered", "needs_human"):
        for item in step.get(key) or []:
            if isinstance(item, dict) and item.get("id") == item_id and item.get("answer"):
                return item
    return None


def find_standing(history: dict, item_id: str) -> dict | None:
    """The standing authorization *item_id* in *history* (a history view), or None."""
    for item in history.get(STANDING_KEY) or []:
        if isinstance(item, dict) and item.get("id") == item_id:
            return item
    return None


def next_standing_id(history: dict) -> str:
    """`sa-<N>`, one above the highest `sa-` number in the standing authorizations."""
    numbers = [int(m.group(1)) for item in history.get(STANDING_KEY) or []
               if isinstance(item, dict) and (m := _AUTO_STANDING_ID.match(str(item.get("id"))))]
    return f"sa-{max(numbers, default=0) + 1}"


def _view(kind: str, initiative: str, item_id: str, item: dict) -> dict:
    """What `show --json` prints and `resolve` returns for a found record."""
    if kind == NEEDS_HUMAN:
        return {"kind": NEEDS_HUMAN, "ref": reference(initiative, item_id), "initiative": initiative,
                "id": item_id, "what": item.get("what"), "answer": item["answer"]}
    return {"kind": STANDING, "ref": standing_reference(initiative, item_id),
            "initiative": initiative, "id": item_id, "text": item.get("text"),
            "at": item.get("at"), "via": item.get("via"), "scope": list(item.get("scope") or []),
            "revoked": bool(item.get("revoked_at")), "revoked_at": item.get("revoked_at"),
            "revoked_text": item.get("revoked_text")}


def resolve(state_root: Path, ref: str) -> dict | None:
    """The record *ref* names, read from the registry under *state_root*; None when *ref* is
    not a reference, the registry is missing or unreadable, or nothing is recorded under it.

    A needs_human ref gives `{kind: "needs_human", ref, initiative, id, what, answer}` (only an
    answered item resolves); a standing ref gives `{kind: "standing", ref, initiative, id, text,
    at, via, scope, revoked, revoked_at, revoked_text}`, revoked ones included: the caller
    decides whether a revoked authorization still covers what it cites."""
    parsed = parse_ref(ref)
    if parsed is None:
        return None
    kind, initiative, item_id = parsed
    path = Path(state_root) / "features" / f"{initiative}.md"
    try:
        fm, _body = status.read_registry(path)
    except (OSError, ValueError, UnicodeDecodeError, yaml.YAMLError):
        return None
    if not isinstance(fm, dict):
        return None
    history = poller.history_view(fm)
    item = find_answer(history, item_id) if kind == NEEDS_HUMAN else find_standing(history, item_id)
    return _view(kind, initiative, item_id, item) if item is not None else None


def _commit(state_root: Path, path: Path, message: str) -> None:
    rel = path.resolve().relative_to(state_root.resolve()).as_posix()
    for cmd in (["git", "-C", str(state_root), "add", "--", rel],
                ["git", "-C", str(state_root), "commit", "--quiet", "-m", message, "--", rel]):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True)
        except OSError as exc:
            raise RuntimeError(f"git not runnable: {exc}") from exc
        if proc.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd[3:5])} failed: "
                               f"{(proc.stderr or proc.stdout).strip()}")


def _read_text(args: argparse.Namespace) -> str:
    if args.text_file is None:
        return args.text
    # Bytes, decoded as UTF-8: text mode would turn CRLF into LF, and the answer is verbatim.
    if args.text_file == "-":
        return sys.stdin.buffer.read().decode("utf-8")
    return Path(args.text_file).read_bytes().decode("utf-8")


# --------------------------------------------------------------------------- #
# entry points
# --------------------------------------------------------------------------- #


def _record(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm answer",
        description="Record a person's answer to a needs_human item verbatim, move the item to "
                    "next_step.needs_human_answered, and commit. `specfuse pm answer show` "
                    "prints a stored answer.",
    )
    ap.add_argument("--initiative", required=True, metavar="ID", help="INIT-YYYY-NNNN")
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--id", dest="item_id", metavar="ID", help="the needs_human item's id")
    which.add_argument("--what", metavar="TEXT",
                       help="the item's `what` (exact, or a part unique to one item)")
    text = ap.add_mutually_exclusive_group(required=True)
    text.add_argument("--text", help="the answer, exactly as the person gave it")
    text.add_argument("--text-file", metavar="PATH",
                      help="read the answer from a file, byte for byte (`-` reads stdin)")
    ap.add_argument("--via", required=True, choices=VIA, help="where the person gave it")
    ap.add_argument("--at", metavar="DATETIME",
                    help="when the person gave it, ISO-8601 with Z or an offset (default: now)")
    ap.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    ap.add_argument("--no-commit", action="store_true", help="write the registry, do not commit")
    args = ap.parse_args(argv)


    try:
        state_root = paths.state_root(args.state_root)
        path = _registry(state_root, args.initiative)
        answer = _read_text(args)
        if not answer.strip():
            raise AnswerError("the answer is empty")
        at = args.at or _now()
        if not _DT.match(at):
            raise AnswerError(f"--at {at!r} is not an ISO-8601 date-time with Z or an offset")
        if args.item_id is not None and not _ID.match(args.item_id):
            raise AnswerError(f"--id {args.item_id!r} is not a kebab-case id")
        step = _step(path)
        index = select(step, item_id=args.item_id, what=args.what)
        new, item = answered_step(step, index, text=answer, via=args.via, at=at)
    except (AnswerError, RuntimeError, OSError, UnicodeDecodeError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    try:
        poller.write_next_step(path, new)
    except Exception as exc:  # noqa: BLE001 — restored by write_next_step
        sys.stderr.write(f"error: answer not recorded, registry left unchanged: {exc}\n")
        return 1
    ref = reference(args.initiative, item["id"])
    sys.stdout.write(f"recorded {ref} ({args.via}, {at})\n")
    if args.no_commit:
        return 0
    try:
        _commit(state_root, path, f"chore(pm): record the human's answer {ref}")
    except RuntimeError as exc:
        sys.stderr.write(f"error: the answer is recorded in {path.name} but not committed: {exc}\n")
        return 1
    sys.stdout.write("committed\n")
    return 0


def _show(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm answer show",
        description="Print a recorded answer, or a standing authorization, exactly as stored, "
                    "with its reference `<INIT>#needs_human/<id>` or `<INIT>#standing/<id>`.",
    )
    ap.add_argument("--initiative", metavar="ID", help="INIT-YYYY-NNNN")
    ap.add_argument("--id", dest="item_id", metavar="ID", help="the answered needs_human item's id")
    ap.add_argument("--ref", metavar="REF",
                    help="`<INIT>#needs_human/<id>` or `<INIT>#standing/<id>`, instead of the two above")
    out = ap.add_mutually_exclusive_group()
    out.add_argument("--json", action="store_true",
                     help="print the record as JSON: {kind: needs_human, ref, initiative, id, what, "
                          "answer} or {kind: standing, ref, initiative, id, text, at, via, scope, "
                          "revoked, revoked_at, revoked_text}")
    out.add_argument("--text-only", action="store_true",
                     help="print the answer's (or the standing instruction's) text and nothing else, "
                          "not even a final newline")
    ap.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    args = ap.parse_args(argv)

    try:
        if args.ref:
            parsed = parse_ref(args.ref)
            if not parsed or args.initiative or args.item_id:
                raise AnswerError("--ref takes `<INIT>#needs_human/<id>` or `<INIT>#standing/<id>`, "
                                  "without --initiative/--id")
            kind, initiative, item_id = parsed
        elif args.initiative and args.item_id:
            kind, initiative, item_id = NEEDS_HUMAN, args.initiative, args.item_id
        else:
            raise AnswerError("pass --initiative and --id, or --ref")
        state_root = paths.state_root(args.state_root)
        _registry(state_root, initiative)
        ref = (reference if kind == NEEDS_HUMAN else standing_reference)(initiative, item_id)
        view = resolve(state_root, ref)
        if view is None:
            what = "recorded answer" if kind == NEEDS_HUMAN else "standing authorization"
            raise AnswerError(f"no {what} {ref}")
    except (AnswerError, RuntimeError, OSError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if kind == NEEDS_HUMAN:
        answer = view["answer"]
        text = str(answer.get("text", ""))
        header = (f"ref: {ref}\nwhat: {view['what']}\nvia: {answer.get('via')}\n"
                  f"at: {answer.get('at')}\n\n")
        trailer = ""
    else:
        text = str(view["text"] or "")
        revoked = f"yes, at {view['revoked_at']}" if view["revoked"] else "no"
        header = (f"ref: {ref}\nkind: standing authorization\nscope: {', '.join(view['scope'])}\n"
                  f"via: {view['via']}\nat: {view['at']}\nrevoked: {revoked}\n\n")
        rtext = str(view["revoked_text"] or "")
        trailer = (f"\nrevoked at {view['revoked_at']}:\n{rtext}{_nl(rtext)}" if view["revoked"] else "")
    if args.json:
        sys.stdout.write(json.dumps(view, indent=2, ensure_ascii=False) + "\n")
    elif args.text_only:
        sys.stdout.write(text)
    else:
        sys.stdout.write(f"{header}{text}{_nl(text)}{trailer}")
    return 0


def _nl(text: str) -> str:
    return "" if text.endswith("\n") else "\n"


def _text_args(ap: argparse.ArgumentParser, what: str) -> None:
    text = ap.add_mutually_exclusive_group(required=True)
    text.add_argument("--text", help=f"{what}, exactly as the person gave it")
    text.add_argument("--text-file", metavar="PATH",
                      help=f"read {what} from a file, byte for byte (`-` reads stdin)")


def _check_at(at: str) -> str:
    if not _DT.match(at):
        raise AnswerError(f"--at {at!r} is not an ISO-8601 date-time with Z or an offset")
    return at


def _instant(at: str) -> dt.datetime:
    """*at* (checked by `_DT`) as an aware datetime, to the second (Python 3.10 parses only some
    fraction lengths)."""
    return dt.datetime.fromisoformat(re.sub(r"\.\d+", "", at).replace("Z", "+00:00"))


def _write_and_commit(state_root: Path, path: Path, items: list, ref: str, done: str,
                      message: str, no_commit: bool) -> int:
    try:
        poller.write_history(path, {STANDING_KEY: items})
    except Exception as exc:  # noqa: BLE001 — restored by write_history
        sys.stderr.write(f"error: nothing recorded, registry left unchanged: {exc}\n")
        return 1
    sys.stdout.write(f"{done}\n")
    if no_commit:
        return 0
    try:
        _commit(state_root, path, message)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {ref} is recorded in {path.name} but not committed: {exc}\n")
        return 1
    sys.stdout.write("committed\n")
    return 0


def _standing(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm answer standing",
        description="Record the human's standing instruction verbatim in the registry's root "
                    "history.standing_authorizations, and commit. Cited as `<INIT>#standing/<id>`. "
                    "Its one scope, re-arm-non-code-failure, covers only re-arming a work unit after "
                    "a failure that is not the code's fault; waivers, judge-disable and human-step "
                    "evidence always need a recorded needs_human answer.",
    )
    ap.add_argument("--initiative", required=True, metavar="ID", help="INIT-YYYY-NNNN")
    ap.add_argument("--scope", required=True, action="append", choices=SCOPES,
                    help="what the instruction covers (repeatable; one value exists)")
    _text_args(ap, "the standing instruction")
    ap.add_argument("--via", required=True, choices=VIA, help="where the person gave it")
    ap.add_argument("--at", metavar="DATETIME",
                    help="when the person gave it, ISO-8601 with Z or an offset (default: now)")
    ap.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    ap.add_argument("--no-commit", action="store_true", help="write the registry, do not commit")
    args = ap.parse_args(argv)

    try:
        state_root = paths.state_root(args.state_root)
        path = _registry(state_root, args.initiative)
        text = _read_text(args)
        if not text.strip():
            raise AnswerError("the standing instruction is empty")
        at = _check_at(args.at or _now())
        history = _answers(path)
    except (AnswerError, RuntimeError, OSError, UnicodeDecodeError, ValueError, yaml.YAMLError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    item = {"id": next_standing_id(history), "text": text, "at": at, "via": args.via,
            "scope": list(dict.fromkeys(args.scope))}
    ref = standing_reference(args.initiative, item["id"])
    items = list(history.get(STANDING_KEY) or []) + [item]
    return _write_and_commit(state_root, path, items, ref,
                             f"recorded {ref} ({', '.join(item['scope'])}; {args.via}, {at})",
                             f"chore(pm): record the human's standing authorization {ref}",
                             args.no_commit)


def _revoke(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm answer revoke",
        description="Mark a standing authorization withdrawn, with the human's words verbatim, "
                    "and commit. The record is kept, so earlier references still resolve.",
    )
    ap.add_argument("--ref", required=True, metavar="REF", help="`<INIT>#standing/<id>`")
    _text_args(ap, "the withdrawal")
    ap.add_argument("--at", metavar="DATETIME",
                    help="when the person withdrew it, ISO-8601 with Z or an offset (default: now)")
    ap.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    ap.add_argument("--no-commit", action="store_true", help="write the registry, do not commit")
    args = ap.parse_args(argv)

    try:
        parsed = parse_ref(args.ref)
        if not parsed or parsed[0] != STANDING:
            raise AnswerError(f"--ref {args.ref!r} is not `<INIT>#standing/<id>`")
        _kind, initiative, item_id = parsed
        state_root = paths.state_root(args.state_root)
        path = _registry(state_root, initiative)
        text = _read_text(args)
        if not text.strip():
            raise AnswerError("the withdrawal is empty")
        at = _check_at(args.at or _now())
        history = _answers(path)
        items = [dict(i) if isinstance(i, dict) else i for i in history.get(STANDING_KEY) or []]
        item = next((i for i in items if isinstance(i, dict) and i.get("id") == item_id), None)
        if item is None:
            raise AnswerError(f"no standing authorization {args.ref}")
        if item.get("revoked_at"):
            raise AnswerError(f"{args.ref} is already revoked (at {item['revoked_at']})")
        if _instant(at) < _instant(str(item["at"])):
            raise AnswerError(f"--at {at} is before the authorization was given ({item['at']})")
    except (AnswerError, RuntimeError, OSError, UnicodeDecodeError, ValueError, yaml.YAMLError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    item["revoked_at"] = at
    item["revoked_text"] = text
    return _write_and_commit(state_root, path, items, args.ref, f"revoked {args.ref} ({at})",
                             f"chore(pm): record the human's revocation of {args.ref}",
                             args.no_commit)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    commands = {"show": _show, "standing": _standing, "revoke": _revoke}
    if argv[:1] and argv[0] in commands:
        return commands[argv[0]](argv[1:])
    return _record(argv)


if __name__ == "__main__":
    sys.exit(main())
