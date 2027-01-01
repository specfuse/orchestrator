# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""`specfuse pm transition`: one checked writer of an initiative's state (#272).

Changing an initiative's `state:` by hand risked an edge the state machine does not have, a
`next_step` the new state does not allow (or a missing one it requires), and no
`feature_state_changed` event, so the log and the registry disagreed. This command does the
whole change and commits it once:

    specfuse pm transition --initiative INIT-2026-0040 --to plan_review --trigger plan_ready \\
        [--summary TEXT --owner OWNER [--owner-repo OWNER/REPO] [--blocking-on TEXT]] \\
        [--state-root PATH] [--no-commit] [--dry-run]

1. The edge is checked against the feature state machine of `shared/rules/state-vocabulary.md`
   (its diagram is read, so the command and the rule cannot drift). The current state is the
   registry's; when the event log's last `feature_state_changed` says otherwise, the command
   refuses until the two agree.
2. `state:` and `next_step` are written the way the poller writes them: a state that requires
   `next_step` (planning, plan_review, generating, in_progress, blocked) gets the one given
   with `--summary`/`--owner`, else that state's default; a state that has none (drafting,
   validating, done, abandoned) has it removed. The history lists (answered needs, cleared
   blockers, authorizations) are kept. The registry is validated before anything else happens.
3. `feature_state_changed` (`from_state`, `to_state`, `trigger`, and the `next_step` snapshot)
   is validated and appended to `events/<INIT>.jsonl`.
4. The roadmap's next-step block for the initiative is projected, when `roadmap.md` has one.
5. One commit, `chore(<INIT>): <from> -> <to> (<trigger>)`, of exactly the files written.

Who may take an edge is the role's to know (`state-vocabulary.md` §"Transition ownership"):
the command checks that the edge exists, not who runs it.

Exit codes: 0 done (or would be, with --dry-run); 1 a check failed, or the commit did; 2 usage
error (no state root, no registry, an edge that does not exist, a next_step the target
state cannot have).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from specfuse.orchestrator import paths, poller, update

_PROG = "specfuse pm transition"
_EDGE = re.compile(r"^\s*([a-z_]+)\s*-->\s*([a-z_]+)\s*$")


class TransitionError(Exception):
    """A problem with the inputs or the files; nothing has been written."""


def edges(vocabulary: Path | None = None) -> set[tuple[str, str]]:
    """The feature state machine's edges, read from the diagram under `## Feature states` in
    state-vocabulary.md (the entry and exit markers `[*]` are left out)."""
    text = (vocabulary or paths.substrate("rules", "state-vocabulary.md")).read_text(encoding="utf-8")
    m = re.search(r"^## Feature states\n(.*?)(?=^## )", text, re.DOTALL | re.MULTILINE)
    if not m:
        raise RuntimeError("state-vocabulary.md has no `## Feature states` section")
    found = {(a, b) for a, b in (e.groups() for e in map(_EDGE.match, m.group(1).splitlines()) if e)}
    if not found:
        raise RuntimeError("state-vocabulary.md's feature-state diagram has no edges")
    return found


def log_state(state_root: Path, initiative: str) -> str | None:
    """The `to_state` of the initiative's last `feature_state_changed` event, if any."""
    log = state_root / "events" / f"{initiative}.jsonl"
    last = None
    if log.is_file():
        for line in log.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("event_type") == "feature_state_changed" and ev.get("correlation_id") == initiative:
                last = (ev.get("payload") or {}).get("to_state") or last
    return last


def _next_step(to: str, old_step: dict | None, given: dict | None) -> dict | None:
    if to not in poller.STATES_REQUIRING_NEXT_STEP:
        if given:
            raise TransitionError(f"state {to} has no next_step: leave out --summary and --owner", 2)
        return None
    if given:
        step = {k: v for k, v in given.items() if v}
        step["updated"] = dt.datetime.now(dt.timezone.utc).date().isoformat()
    else:
        step = poller._default_next_step(to)
    return poller.carry_history(old_step, step)


def owed_items(state_root: Path, initiative: str, fm: dict) -> list[dict]:
    """Owed assurance items not yet met or waived (#274); empty when the registry owes nothing."""
    from specfuse.orchestrator import assurance, status

    policy, _ = assurance.load_policy(state_root)
    graph = fm.get("feature_graph") or fm.get("task_graph") or []
    done = assurance.done_from_events(initiative, status.read_events(state_root, initiative), graph)
    return assurance.unmet(fm, policy, done)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def run(state_root: Path, initiative: str, *, to: str, trigger: str, summary: str | None = None,
        owner: str | None = None, owner_repo: str | None = None, blocking_on: str | None = None,
        commit: bool = True, dry_run: bool = False, out=None, hold_until: str | None = None,
        drop_owed: bool = False) -> int:
    out = out or sys.stdout
    rel_registry = f"features/{initiative}.md"
    registry = state_root / rel_registry
    if not registry.is_file():
        raise TransitionError(f"no registry {rel_registry}", 2)
    if not trigger.strip():
        raise TransitionError("--trigger names what caused the change; it cannot be empty", 2)
    fm = poller.parse_frontmatter(registry)
    frm = str(fm.get("state") or "")
    logged = log_state(state_root, initiative)
    if logged is not None and logged != frm:
        raise TransitionError(
            f"the registry says {frm} but the event log's last feature_state_changed says {logged}; "
            "make them agree before changing the state", 1)
    if (frm, to) not in edges():
        legal = sorted(b for a, b in edges() if a == frm)
        raise TransitionError(
            f"{frm} -> {to} is not an edge of the feature state machine (state-vocabulary.md); "
            f"from {frm}: {', '.join(legal) or 'none'}", 2)

    if to == "done":
        held = owed_items(state_root, initiative, fm)
        if held:
            raise TransitionError(
                "the initiative still owes " + ", ".join(f"`{r['item']}` ({r['status']})" for r in held)
                + ": deliver each (a done feature that `delivers` it, or `assurance.delivered` with a ref) "
                "or record the deciding person's waiver (docs/assurance.md)", 1)
        step = fm.get("next_step") if isinstance(fm.get("next_step"), dict) else {}
        open_items = [i for i in step.get("needs_human") or [] if isinstance(i, dict)]
        if open_items:
            raise TransitionError(
                f"{len(open_items)} item(s) owed by a person are open (" +
                "; ".join(str(i.get("what", "")) for i in open_items) +
                "): `done` removes next_step and would drop them; record each answer with "
                "`specfuse pm answer` first (#297)", 1)
        from specfuse.orchestrator import qa_inbox

        graph = fm.get("feature_graph") or fm.get("task_graph") or []
        unrouted = qa_inbox.open_items(state_root, initiative,
                                       {str(e.get("id")) for e in graph if isinstance(e, dict)})
        if unrouted:
            raise TransitionError(
                f"{len(unrouted)} QA inbox artifact(s) have no disposition: " + qa_inbox.describe(unrouted)
                + "; route each to a fix feature, or record the person's deferral or rejection "
                "(docs/qa-inbox.md, #302)", 1)

    given = None
    if summary or owner or owner_repo or blocking_on:
        if not (summary and owner):
            raise TransitionError("a next_step needs both --summary and --owner", 2)
        if owner not in update.owners():
            raise TransitionError(f"--owner {owner}: not one of {', '.join(update.owners())}", 2)
        if owner in update.REPO_SCOPED_OWNERS and not owner_repo:
            raise TransitionError(f"owner {owner} acts in one repo: pass --owner-repo OWNER/REPO", 2)
        if owner_repo and owner not in update.REPO_SCOPED_OWNERS:
            raise TransitionError("--owner-repo is only for a repo-scoped owner "
                                  f"({', '.join(update.REPO_SCOPED_OWNERS)})", 2)
        given = {"summary": summary, "owner": owner, "owner_repo": owner_repo, "blocking_on": blocking_on}
    old_step = fm.get("next_step") if isinstance(fm.get("next_step"), dict) else None
    step = _next_step(to, old_step, given)
    # What the old step still owes (open needs_human, blocked_by) is kept, never dropped
    # silently (#315): a state with no next_step refuses unless --drop-owed says so.
    owed_needs, owed_blockers = poller.owed_of(old_step, frm)
    owed_text = poller.describe_owed(owed_needs, owed_blockers)
    if owed_text and step is None and not drop_owed:
        raise TransitionError(
            f"{to} has no next_step, so this would drop {owed_text}: answer or clear them first, "
            "or pass --drop-owed to drop them on purpose", 1)
    if step is not None and not drop_owed:
        step = poller.keep_owed(step, owed_needs, owed_blockers)
    if step is not None:
        step = poller.with_free_ids(step, fm)
    if hold_until:
        if to != "blocked":
            raise TransitionError("--hold-until parks an initiative: only with --to blocked (#304)", 2)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", hold_until):
            raise TransitionError(f"--hold-until {hold_until!r}: not a date (YYYY-MM-DD)", 2)
        step = {**step, "hold_until": hold_until}

    payload = {"from_state": frm, "to_state": to, "trigger": trigger.strip()}
    if step is not None:
        payload["next_step"] = {k: v for k, v in step.items()}
    event = poller.event_skeleton(initiative, "feature_state_changed", "pm", poller.pm_version(), payload)
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
        tf.write(json.dumps(event) + "\n")
    errors = poller.validate_event(tf.name)
    Path(tf.name).unlink(missing_ok=True)
    if errors:
        for e in errors:
            sys.stderr.write(f"{e}\n")
        sys.stderr.write("the event would not validate; nothing written.\n")
        return 1

    subject = f"chore({initiative}): {frm} -> {to} ({trigger.strip()})"
    if commit and not dry_run and _git(state_root, "rev-parse", "--is-inside-work-tree").returncode != 0:
        raise TransitionError(f"{state_root} is not in a git work tree; pass --no-commit", 2)
    if owed_text:
        verb = "drop" if (drop_owed or step is None) else "keep"
        out.write(f"{'would ' + verb if dry_run else verb.replace('drop', 'dropped').replace('keep', 'kept')}: "
                  f"{owed_text}\n")
    if dry_run:
        out.write(f"would set {rel_registry} state: {frm} -> {to}"
                  + (f", next_step owner {step['owner']}: {step['summary']}\n" if step else ", next_step removed\n"))
        out.write(f"would append feature_state_changed to events/{initiative}.jsonl\n")
        if commit:
            out.write(f"would commit: {subject}\n")
        out.write("dry run: nothing written\n")
        return 0

    original = registry.read_text(encoding="utf-8")
    try:
        poller._rewrite_registry(registry, to, step)
        problems = poller.validate_frontmatter_content(registry)
        if problems:
            raise TransitionError("the registry would not validate: " + "; ".join(problems), 1)
    except Exception:
        registry.write_text(original, encoding="utf-8")
        raise
    log = state_root / "events" / f"{initiative}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")
    roadmap = state_root / "roadmap.md"
    before = roadmap.read_text(encoding="utf-8") if roadmap.is_file() else None
    poller._project_next_step_to_roadmap(initiative, step, state_root)
    written = [rel_registry, f"events/{initiative}.jsonl"]
    if before is not None and roadmap.read_text(encoding="utf-8") != before:
        written.append("roadmap.md")
    for rel in written:
        out.write(f"wrote {rel}\n")
    if not commit:
        return 0
    added = _git(state_root, "add", "--", *written)
    done = added if added.returncode != 0 else _git(state_root, "commit", "--quiet", "-m", subject, "--", *written)
    if done.returncode != 0:
        sys.stderr.write(f"error: the files are written but the commit failed: {done.stderr.strip()}\n")
        return 1
    sha = _git(state_root, "rev-parse", "--short", "HEAD").stdout.strip()
    out.write(f"committed {sha} {subject}\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog=_PROG,
        description="Change an initiative's state along an edge of the feature state machine: "
                    "state and next_step written, feature_state_changed recorded, one commit.",
    )
    ap.add_argument("--initiative", metavar="ID", required=True, help="INIT-YYYY-NNNN")
    ap.add_argument("--to", required=True, metavar="STATE", help="the state to enter")
    ap.add_argument("--trigger", required=True,
                    help="what caused the change (feature_state_changed.trigger), e.g. plan_ready")
    ap.add_argument("--summary", help="next_step.summary (default: the target state's)")
    ap.add_argument("--owner", help="next_step.owner (with --summary)")
    ap.add_argument("--owner-repo", metavar="OWNER/REPO", help="next_step.owner_repo, for component-loop and qa-agent")
    ap.add_argument("--blocking-on", metavar="TEXT", help="next_step.blocking_on")
    ap.add_argument("--hold-until", metavar="YYYY-MM-DD",
                    help="with --to blocked: the date the person wants to be asked whether to resume (#304)")
    ap.add_argument("--drop-owed", action="store_true",
                    help="drop the old next_step's open needs_human items and blocked_by entries "
                         "instead of keeping them (#315)")
    ap.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    ap.add_argument("--no-commit", action="store_true", help="write the files, do not commit")
    ap.add_argument("--dry-run", action="store_true", help="print what would change; write nothing")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"INIT-\d{4}-\d{4}", args.initiative):
        sys.stderr.write(f"error: {args.initiative!r} is not an initiative id (INIT-YYYY-NNNN)\n")
        return 2
    try:
        state_root = paths.state_root(args.state_root)
        return run(state_root, args.initiative, to=args.to, trigger=args.trigger, summary=args.summary,
                   owner=args.owner, owner_repo=args.owner_repo, blocking_on=args.blocking_on,
                   commit=not args.no_commit, dry_run=args.dry_run, hold_until=args.hold_until,
                   drop_owed=args.drop_owed)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    except TransitionError as exc:
        code = exc.args[1] if len(exc.args) > 1 else 1
        sys.stderr.write(f"error: {exc.args[0]}; nothing written\n")
        return code


if __name__ == "__main__":
    sys.exit(main())
