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

Usage:
    specfuse pm answer --initiative INIT-2026-0001 --id nh-1 --via chat --text "Go ahead."
    specfuse pm answer --initiative INIT-2026-0001 --what "Approve the waiver" \\
        --via issue-comment --text-file reply.txt      # `-` reads stdin
    specfuse pm answer show --initiative INIT-2026-0001 --id nh-1 [--json | --text-only]
    specfuse pm answer show --ref "INIT-2026-0001#needs_human/nh-1"
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

from specfuse.orchestrator import paths, poller, status

VIA = ("chat", "issue-comment", "pr-review", "pr-comment")
_INIT = re.compile(r"^INIT-\d{4}-\d{4}$")
_REF = re.compile(r"^(?P<init>INIT-\d{4}-\d{4})#needs_human/(?P<id>[a-z0-9][a-z0-9-]{0,63})$")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_AUTO_ID = re.compile(r"^nh-(\d+)$")
_DT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


class AnswerError(Exception):
    """A request this command refuses: printed as `error: …`, exit 2."""


def reference(initiative: str, item_id: str) -> str:
    """The string a loop field cites for an answer: `<INIT>#needs_human/<id>`."""
    return f"{initiative}#needs_human/{item_id}"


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
    return "; owed: " + "; ".join(f"[{i.get('id') or 'no id'}] {i.get('what')}" for i in needs)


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
        description="Print a recorded answer exactly as stored, with its reference "
                    "`<INIT>#needs_human/<id>`.",
    )
    ap.add_argument("--initiative", metavar="ID", help="INIT-YYYY-NNNN")
    ap.add_argument("--id", dest="item_id", metavar="ID", help="the answered item's id")
    ap.add_argument("--ref", metavar="REF", help="`<INIT>#needs_human/<id>`, instead of the two above")
    out = ap.add_mutually_exclusive_group()
    out.add_argument("--json", action="store_true",
                     help="print {ref, initiative, id, what, answer} as JSON")
    out.add_argument("--text-only", action="store_true",
                     help="print the answer's text and nothing else, not even a final newline")
    ap.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    args = ap.parse_args(argv)

    try:
        if args.ref:
            m = _REF.match(args.ref)
            if not m or args.initiative or args.item_id:
                raise AnswerError("--ref takes `<INIT>#needs_human/<id>`, without --initiative/--id")
            initiative, item_id = m.group("init"), m.group("id")
        elif args.initiative and args.item_id:
            initiative, item_id = args.initiative, args.item_id
        else:
            raise AnswerError("pass --initiative and --id, or --ref")
        path = _registry(paths.state_root(args.state_root), initiative)
        item = find_answer(_answers(path), item_id)
        if item is None:
            raise AnswerError(f"no recorded answer {reference(initiative, item_id)}")
    except (AnswerError, RuntimeError, OSError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    ref = reference(initiative, item_id)
    answer = item["answer"]
    text = str(answer.get("text", ""))
    if args.json:
        sys.stdout.write(json.dumps({"ref": ref, "initiative": initiative, "id": item_id,
                                     "what": item.get("what"), "answer": answer},
                                    indent=2, ensure_ascii=False) + "\n")
    elif args.text_only:
        sys.stdout.write(text)
    else:
        sys.stdout.write(f"ref: {ref}\nwhat: {item.get('what')}\nvia: {answer.get('via')}\n"
                         f"at: {answer.get('at')}\n\n{text}{'' if text.endswith(chr(10)) else chr(10)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["show"]:
        return _show(argv[1:])
    return _record(argv)


if __name__ == "__main__":
    sys.exit(main())
