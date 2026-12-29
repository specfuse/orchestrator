#
# Copyright 2026 Specfuse contributors.
#
"""Re-arm a unit the environment refused, under the human's standing authorization (#252).

The loop gives a work unit back as `could_not_run` when a gate failed because the session's
environment or sandbox refused something it needs, not because of the code: the attempt is
not charged, the unit goes `blocked_human` with `escalation_reason: could_not_run`, and it is
not retried, since the same refusal would meet every retry. A person re-arms it once the
cause is fixed (`/unblock-wu`).

A standing authorization (#212) with scope `re-arm-non-code-failure` already lets that re-arm
cite the human's standing instruction instead of a fresh answer. This module lets the runner
take it, when every condition the loop's own lint checks (`specfuse.loop.answer_refs`) holds,
and one more that shows the cause is gone:

1. the unit is `blocked_human` and its last `attempt_outcome` is `could_not_run` with
   `failure_class: environment`. A `sandbox` refusal is never re-armed here: getting past it
   means running outside the sandbox, which a person decides;
2. the initiative has an active standing authorization whose scope includes
   `re-arm-non-code-failure`, recorded before now and not revoked;
3. the feature declares preflight checks and they pass now (their remedies applied, #253):
   the environment the unit needs is back. A feature with no checks has nothing that shows
   it, and is left to the person;
4. the unit has had fewer than `MAX_STANDING_REARMS` re-arms under a standing authorization,
   so a refusal that keeps coming back reaches a person.

The re-arm is the frontmatter write `/unblock-wu` makes (status `pending`, `attempts: 0`,
`re_arm_count + 1`, one `re_arm_history` entry), and the entry carries `answer_ref` (the
authorization) and `failure_evidence` (`command`, `output`, from the refused attempt), as the
loop requires of a standing re-arm.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

import yaml

from specfuse.orchestrator import answer, feature_commit, poller, preflight, status

SCOPE = "re-arm-non-code-failure"
RETRYABLE_CLASS = "environment"
MAX_STANDING_REARMS = 2


def _frontmatter(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}, text
    end = text.index("\n---", 3)
    try:
        fm = yaml.safe_load(text[3:end]) or {}
    except yaml.YAMLError:
        fm = {}
    return (fm if isinstance(fm, dict) else {}), text


def active_authorization(state_root: Path, initiative: str, now: dt.datetime) -> str | None:
    """The reference of the latest active standing authorization covering re-arms, or None."""
    try:
        fm, _body = status.read_registry(Path(state_root) / "features" / f"{initiative}.md")
    except (OSError, ValueError, UnicodeDecodeError, yaml.YAMLError):
        return None
    found = None
    for item in poller.history_view(fm).get(answer.STANDING_KEY) or []:
        if not isinstance(item, dict) or item.get("revoked_at") or SCOPE not in (item.get("scope") or []):
            continue
        at = _time(item.get("at"))
        if at is None or at > now:
            continue
        found = answer.standing_reference(initiative, item["id"])
    return found


def _time(value) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        moment = value
    elif isinstance(value, dt.date):
        moment = dt.datetime(value.year, value.month, value.day)
    elif isinstance(value, str):
        try:
            moment = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)


def last_attempt(feature_dir: Path, wu_id: str) -> dict | None:
    log = feature_dir / "events.jsonl"
    found = None
    if log.is_file():
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("event_type") == "attempt_outcome" \
                    and event.get("correlation_id") == wu_id and isinstance(event.get("payload"), dict):
                found = event["payload"]
    return found


def _standing_rearms(fm: dict) -> int:
    return sum(1 for e in fm.get("re_arm_history") or []
               if isinstance(e, dict) and "#standing/" in str(e.get("answer_ref") or ""))


def _q(value) -> str:
    """One double-quoted scalar on one line. The loop's front-matter reader decodes only
    `\\` and `\"` in a double-quoted string, so whitespace is collapsed to single spaces
    (no control character is left to escape) and non-ASCII text is written as it is."""
    return json.dumps(" ".join(str(value).split()), ensure_ascii=False)


def _text(value: str, indent: int) -> str:
    """*value* exactly, as a scalar the loop's reader gives back unchanged: double-quoted
    when it fits on one line, else a `|-` literal block indented under its key."""
    if "\n" not in value and value == value.strip() and all(c.isprintable() for c in value):
        return json.dumps(value, ensure_ascii=False)
    pad = " " * (indent + 2)
    return "|-\n" + "\n".join(pad + line if line else "" for line in value.split("\n"))


def rearm_unit(wu_file: Path, ref: str, attempt: dict | None, now: str,
               reason: str | None = None) -> None:
    """The `/unblock-wu` re-arm write. With a standing *ref*, the reason is written here and
    the refused attempt's evidence recorded; with a needs_human *ref*, *reason* is the
    human's answer, written byte for byte (the loop compares the two)."""
    fm, text = _frontmatter(wu_file)
    end = text.index("\n---", 3)
    head, rest = text[:end], text[end:]
    head = re.sub(r"^status:.*$", "status: pending", head, count=1, flags=re.M)
    head = re.sub(r"^attempts:.*$", "attempts: 0", head, count=1, flags=re.M)
    count = int(fm.get("re_arm_count") or 0) + 1
    if re.search(r"^re_arm_count:.*$", head, flags=re.M):
        head = re.sub(r"^re_arm_count:.*$", f"re_arm_count: {count}", head, count=1, flags=re.M)
    else:
        head += f"\nre_arm_count: {count}"
    lines = [
        f"  - timestamp: {_q(now)}",
        "    prior_status: blocked_human",
        f"    prior_attempts: {int(fm.get('attempts') or 0)}",
        f"    prior_cost_usd: {float(fm.get('cost_usd') or 0.0)}",
        f"    prior_duration_seconds: {float(fm.get('duration_seconds') or 0.0)}",
    ]
    if reason is not None:
        lines += [f"    reason: {_text(reason, 4)}", f"    answer_ref: {_q(ref)}"]
    else:
        attempt = attempt or {}
        lines += [
            f"    reason: {_q('Re-armed by the orchestrator under the standing authorization ' + ref + ': the gate could not run because the environment refused it (' + str(attempt.get('marker') or attempt.get('failure_signature') or 'environment') + '), and the feature preflight checks now pass.')}",
            f"    answer_ref: {_q(ref)}",
            "    failure_evidence:",
            f"      command: {_q(attempt.get('command') or attempt.get('gate') or 'unknown')}",
            f"      output: {_q(attempt.get('output') or attempt.get('failure_excerpt') or 'unknown')}",
        ]
    entry = "\n".join(lines)
    block = re.search(r"^re_arm_history:[ \t]*\n((?:[ \t]+.*\n?)*)", head + "\n", flags=re.M)
    if block:
        insert_at = block.end()
        padded = head + "\n"
        head = (padded[:insert_at].rstrip("\n") + "\n" + entry + "\n" + padded[insert_at:]).rstrip("\n")
    else:
        head += "\nre_arm_history:\n" + entry
    wu_file.write_text(head + rest, encoding="utf-8")


def standing_rearm(state_root: Path, initiative: str, entry: dict, feature_dir: Path,
                   dry_run: bool) -> list[str]:
    """Re-arm each unit of the feature the environment refused, when allowed; returns the
    unit ids re-armed, printing why for each one left to the person."""
    fid = entry["id"]
    blocked = []
    for wu_file in sorted(feature_dir.glob("WU-*.md")):
        fm, _text = _frontmatter(wu_file)
        if fm.get("status") == "blocked_human" and fm.get("id"):
            blocked.append((wu_file, fm))
    if not blocked:
        return []
    now_dt = dt.datetime.now(dt.timezone.utc)
    ref = active_authorization(state_root, initiative, now_dt)
    names = preflight.feature_checks(entry)
    checks_ok: bool | None = None
    rearmed = []
    for wu_file, fm in blocked:
        wu_id = str(fm["id"])
        attempt = last_attempt(feature_dir, wu_id) or {}
        if attempt.get("outcome") != "could_not_run" or attempt.get("failure_class") != RETRYABLE_CLASS:
            if attempt.get("outcome") == "could_not_run":
                print(f"    [yours] {wu_id}: refused by the {attempt.get('failure_class')}, which only "
                      f"a person decides how to get past")
            continue
        why = None
        if ref is None:
            why = f"no active standing authorization with scope {SCOPE}"
        elif not names:
            why = "the feature declares no preflight check that would show the environment is back"
        elif _standing_rearms(fm) >= MAX_STANDING_REARMS:
            why = f"already re-armed {MAX_STANDING_REARMS} times under a standing authorization"
        else:
            if checks_ok is None:
                checks_ok = True if dry_run else preflight.run(state_root, names, remedy=True).ok
            if not checks_ok:
                why = "its preflight checks still fail"
        if why:
            print(f"    [yours] {wu_id}: the environment refused it; not re-armed: {why}")
            continue
        if dry_run:
            print(f"    [dry] {wu_id}: would re-arm under {ref}")
            continue
        rearm_unit(wu_file, ref, attempt, now_dt.isoformat(timespec="seconds"))
        if not feature_commit.commit_folder(feature_dir, f"chore({wu_id}): re-arm under {ref}"):
            continue
        print(f"    [re-armed] {wu_id} under {ref}: the environment refused it and the "
              f"preflight checks of {initiative}/{fid} now pass")
        rearmed.append(wu_id)
    return rearmed
