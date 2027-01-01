#
# Copyright 2026 Specfuse contributors.
#
"""`specfuse pm status`: where each initiative stands, read only (#153).

Coordinators (the hub's Needs-you panel, a flow line) used to read the orchestrator
by guessing from prose. This command reads the orchestration repo — registries,
event logs, the human-escalation inbox — and the component checkouts' git worktree
lists, and prints one structured view. It writes nothing and makes no network call
unless `--github` is passed.

The `--json` output is a contract: every field, its meaning and its stability are
in `docs/status-json.md`, and `tests/test_status.py` fails if the two disagree.

Usage:
    specfuse pm status                         # open initiatives, human-readable
    specfuse pm status --json                  # the same, as JSON
    specfuse pm status --initiative INIT-2026-0036
    specfuse pm status --all                   # include done / abandoned initiatives
    specfuse pm status --github                # also read live labels from GitHub, evaluate
                                               # next_step.blocked_by (#206) and read the checks
                                               # of each regen entry's pull request (#228)
    specfuse pm status --feature-table         # the generated feature-states tables (#156)
    specfuse pm status --check-resources       # also run project/resources.yml check commands (#209)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import yaml

from specfuse.orchestrator import (
    blockers,
    decisions,
    herdr,
    ids,
    limits,
    locate,
    paths,
    regen,
    registry_history,
    resources,
)

SCHEMA_VERSION = 1
TERMINAL_STATES = {"done", "abandoned"}
ESCALATION_DIR = Path("inbox") / "human-escalation"

# Best-known feature label from the event log, before `feature_label_changed` existed or
# for changes it has not recorded. `feature_label_changed` always wins when present.
_TASK_EVENT_LABEL = {
    "task_created": "state:pending",
    "task_ready": "state:ready",
    "task_started": "state:in-progress",
}

_FRONTMATTER_RE = re.compile(r"\A---\n(.*?\n)---\n?(.*)\Z", re.DOTALL)
_SECTION_RE = re.compile(r"^##\s+(.+?)\s*$")


# --------------------------------------------------------------------------- #
# readers
# --------------------------------------------------------------------------- #


def read_registry(path: Path) -> tuple[dict, str]:
    """(frontmatter, body) of a registry file."""
    m = _FRONTMATTER_RE.match(path.read_text(encoding="utf-8"))
    if not m:
        raise ValueError(f"{path}: no YAML frontmatter")
    fm = yaml.safe_load(m.group(1)) or {}
    return fm, m.group(2)


def read_events(state_root: Path, initiative: str) -> list[dict]:
    """Every event in `events/<initiative>.jsonl`, in file order; unparseable lines skipped."""
    log = state_root / "events" / f"{initiative}.jsonl"
    if not log.is_file():
        return []
    out = []
    for line in log.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def registries(state_root: Path) -> list[Path]:
    """`features/INIT-*.md` registries, excluding plan and dry-run companions."""
    return ids.registry_paths(state_root / "features")


def _title(body: str) -> str | None:
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return None


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _jsonable(value):
    """YAML may yield dates/datetimes; the JSON contract carries strings."""
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return value


# --------------------------------------------------------------------------- #
# derivations
# --------------------------------------------------------------------------- #


def state_since(events: list[dict], initiative: str, state: str) -> str | None:
    """Timestamp of the latest initiative `feature_state_changed` into *state*."""
    since = None
    for ev in events:
        if (ev.get("event_type") == "feature_state_changed"
                and ev.get("correlation_id") == initiative
                and (ev.get("payload") or {}).get("to_state") == state):
            since = ev.get("timestamp")
    return since


def _means_done(ev: dict) -> bool:
    """Whether a `task_completed` is the `in_review → done` one: the merge watcher's, or a
    closure recorded by hand (`to_state: done`). An agent's own means it moved to review."""
    return ev.get("source") == "merge-watcher" or (ev.get("payload") or {}).get("to_state") == "done"


def _event_label(ev: dict) -> str | None:
    etype = ev.get("event_type")
    payload = ev.get("payload") or {}
    if etype == "feature_label_changed":
        return payload.get("to")
    if etype in _TASK_EVENT_LABEL:
        return _TASK_EVENT_LABEL[etype]
    if etype == "task_blocked":
        return "state:blocked-spec" if payload.get("reason") == "spec_level_blocker" else "state:blocked-human"
    if etype == "task_completed":
        return "state:done" if _means_done(ev) else "state:in-review"
    return None


def label_from_events(events: list[dict], cid: str) -> dict | None:
    """`{state, since, source: "events"}`: the feature's last label the log records."""
    best: dict | None = None
    for ev in events:
        if ev.get("correlation_id") != cid:
            continue
        label = _event_label(ev)
        if label and (best is None or str(ev.get("timestamp", "")) >= str(best["since"] or "")):
            best = {"state": label, "since": ev.get("timestamp"), "source": "events"}
    return best


def blocked_from_events(events: list[dict], cid: str) -> dict | None:
    """`{reason, at, detail}` of the feature's last `task_blocked`, while no later labelled
    event has moved it on (#303): "tried, blocked by the environment" is told from "never
    tried" by this."""
    last: dict | None = None
    for ev in sorted((e for e in events if e.get("correlation_id") == cid),
                     key=lambda e: str(e.get("timestamp", ""))):
        if ev.get("event_type") == "task_blocked":
            payload = ev.get("payload") or {}
            last = {"reason": payload.get("reason"), "at": ev.get("timestamp"),
                    "detail": payload.get("detail")}
        elif _event_label(ev):
            last = None
    return last


def issue_from_events(events: list[dict], cid: str) -> str | None:
    """`owner/repo#N` of the feature's issue, from the latest event that names it."""
    issue = None
    for ev in events:
        if ev.get("correlation_id") == cid:
            ref = (ev.get("payload") or {}).get("issue")
            if isinstance(ref, str) and "#" in ref:
                issue = ref
    return issue


# --------------------------------------------------------------------------- #
# done without a met close (#229)
# --------------------------------------------------------------------------- #

CLOSE_KEYS = ("verdict", "judged", "judge_disabled", "source")
# close.source values that mean a person closed the feature over the loop's close
OVERRIDE_SOURCES = {"human", "pm"}
_CLOSE_REASON_TEXT = {
    "verdict_not_met": "verdict {verdict}",
    "judge_disabled": "judge disabled",
    "human_override": "closed by human override",
}
_GAP_RE = re.compile(r"^###\s+(.+?)\s*$")
_TRACKED_RE = re.compile(r"^\*\*Tracked as ((?:[\w.-]+/[\w.-]+)?#\d+)")


def close_from_events(events: list[dict], cid: str) -> dict | None:
    """`payload.close` of the feature's latest `task_completed` that means done, with every
    key of the contract present (None for one the event leaves out). None when that event
    carries no `close`: nothing is inferred from its absence."""
    best: dict | None = None
    for ev in events:
        if ev.get("correlation_id") != cid or ev.get("event_type") != "task_completed" or not _means_done(ev):
            continue
        if best is None or str(ev.get("timestamp", "")) >= str(best.get("timestamp", "")):
            best = ev
    close = (best or {}).get("payload", {}).get("close")
    if not isinstance(close, dict):
        return None
    return {k: close.get(k) for k in CLOSE_KEYS}


def close_reasons(close: dict | None) -> list[str]:
    """Why a done feature's close is not a clean one; empty when it is, or when unknown."""
    if not close:
        return []
    reasons = []
    if close.get("verdict") is not None and close["verdict"] != "met":
        reasons.append("verdict_not_met")
    if close.get("judge_disabled") is True:
        reasons.append("judge_disabled")
    if close.get("source") in OVERRIDE_SOURCES:
        reasons.append("human_override")
    return reasons


def describe_close(close: dict, reasons: list[str]) -> str:
    return ", ".join(_CLOSE_REASON_TEXT[r].format(verdict=close.get("verdict")) for r in reasons)


def read_gaps(folder: Path, repo_slug: str) -> list[dict]:
    """The entries of the loop's `FOLLOW-UPS.md` in *folder*: `[{title, tracked_as}]`, one per
    `### ` heading. `tracked_as` is the issue the loop filed for it (`**Tracked as #N.**`),
    as `owner/repo#N`; None when it was never filed."""
    path = folder / "FOLLOW-UPS.md"
    if not path.is_file():
        return []
    gaps: list[dict] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _GAP_RE.match(line)
        if m:
            gaps.append({"title": m.group(1), "tracked_as": None})
            continue
        m = _TRACKED_RE.match(line.strip())
        if m and gaps and gaps[-1]["tracked_as"] is None:
            ref = m.group(1)
            gaps[-1]["tracked_as"] = f"{repo_slug}{ref}" if ref.startswith("#") else ref
    return gaps


def feature_gaps(repos_root: Path, repo_slug: str, initiative: str, fid: str,
                 location: dict | None) -> list[dict] | None:
    """The feature's follow-up entries, from its own worktree when that still exists, else
    from the component repo's main checkout. None when neither holds its loop folder."""
    places = [Path(location["worktree"])] if location and location.get("exists") else []
    if repo_slug:
        places.append(locate.checkout_path(repos_root, repo_slug))
    for place in places:
        folder = locate.feature_dir(place, initiative, fid)
        if folder is not None:
            return read_gaps(folder, repo_slug)
    return None


def _sections(text: str) -> dict[str, str]:
    out: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        m = _SECTION_RE.match(line)
        if m:
            current = m.group(1).strip().lower()
            out[current] = []
        elif current is not None:
            out[current].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def open_escalations(state_root: Path, events_by_init: dict[str, list[dict]]) -> list[dict]:
    """Unanswered escalations: files directly under `inbox/human-escalation/` (answered ones
    move to `processed/`). `since` is the matching `human_escalation` event's timestamp."""
    folder = state_root / ESCALATION_DIR
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob("*.md")):
        sections = _sections(path.read_text(encoding="utf-8"))
        cid = (sections.get("correlation id") or "").splitlines()[0:1]
        cid = cid[0].strip().strip("`") if cid else None
        reason = (sections.get("reason") or "").splitlines()[0:1]
        reason = reason[0].strip().strip("`") if reason else None
        rel = path.relative_to(state_root).as_posix()
        since = None
        root = cid.split("/")[0] if cid else None
        for ev in events_by_init.get(root, []) if root else []:
            inbox_file = str((ev.get("payload") or {}).get("inbox_file") or "")
            if ev.get("event_type") == "human_escalation" and inbox_file.endswith(path.name):
                since = ev.get("timestamp")
        out.append({"file": rel, "correlation_id": cid, "reason": reason, "since": since})
    return out


# --------------------------------------------------------------------------- #
# the view
# --------------------------------------------------------------------------- #


def _github_labels(fm: dict, path: Path) -> dict[str, dict]:
    """`{fid: {"state", "issue"}}` read live from GitHub (only with --github)."""
    from specfuse.orchestrator import poller  # gh helpers; imported only when asked

    init = poller.load_initiative(path)
    poller.hydrate_from_github(init)
    return {fid: {"state": f.state_label,
                  "issue": f"{f.issue_repo}#{f.issue_number}" if f.issue_number else None}
            for fid, f in init.features.items()}


def blocker_views(next_step: dict | None, *, github: bool = False,
                  run: blockers.Gh | None = None) -> list[dict]:
    """`next_step.blocked_by` as the JSON contract shows it (#206): declared only
    (`status: unchecked`) offline; evaluated through `gh` with *github*."""
    declared = (next_step or {}).get("blocked_by") or []
    if not github:
        return [blockers.declared(b) for b in declared]
    return blockers.evaluate(declared, run or blockers.gh)


def _running(claim: dict | None) -> dict | None:
    """A live resource claim as the `running` field: the driver holding the feature."""
    if claim is None:
        return None
    return {"pid": claim.get("pid"), "host": claim.get("host"), "since": claim.get("started")}


def initiative_view(path: Path, state_root: Path, repos_root: Path, *,
                    github: bool = False, escalations: list[dict] | None = None,
                    live: dict[str, dict] | None = None,
                    claims: list[dict] | None = None) -> dict:
    """One initiative's view. *live* (`{fid: {"state", "issue"}}`) overlays labels already
    read from GitHub, as the poller has them; *github* reads them here instead, and evaluates
    the step's external blockers. *claims* are the live resource claims (#209); read from
    the state root when not given."""
    fm, body = read_registry(path)
    if claims is None:
        claims = resources.read_claims(state_root)
    claim_by = {c.get("feature"): c for c in claims}
    init_id = fm["correlation_id"]
    events = read_events(state_root, init_id)
    state = fm.get("state")
    if live is None:
        live = _github_labels(fm, path) if github else {}
    amended = decisions.amendments(state_root, init_id)
    declared_blockers = (fm.get("next_step") or {}).get("blocked_by") or [] \
        if isinstance(fm.get("next_step"), dict) else []
    features = []
    for entry in fm.get("feature_graph") or fm.get("task_graph") or []:
        fid = entry["id"]
        cid = f"{init_id}/{fid}"
        label = label_from_events(events, cid)
        issue = issue_from_events(events, cid)
        if fid in live:
            issue = live[fid]["issue"] or issue
            if live[fid]["state"]:
                since = label["since"] if label and label["state"] == live[fid]["state"] else None
                label = {"state": live[fid]["state"], "since": since, "source": "github"}
        location = locate.feature_location(events, repos_root, entry.get("assigned_repo", ""), init_id, fid)
        close = close_from_events(events, cid)
        reasons = close_reasons(close) if label and label["state"] == "state:done" else []
        features.append({
            "id": fid,
            "type": entry.get("type"),
            "assigned_repo": entry.get("assigned_repo"),
            "depends_on": list(entry.get("depends_on") or []),
            "issue": issue,
            "label": label,
            "blocked": blocked_from_events(events, cid)
            if label and str(label.get("state", "")).startswith("state:blocked") else None,
            "close": close,
            "close_review": {"reasons": reasons,
                             "gaps": feature_gaps(repos_root, entry.get("assigned_repo", ""), init_id,
                                                  fid, location)} if reasons else None,
            "location": location,
            "amended_by": amended.get(fid, []),
            "resources": resources.feature_needs(entry),
            "running": _running(claim_by.get(cid)),
            "regen": regen.view(entry, github=github, blocked_by=declared_blockers),
            "needs_regen": regen.needs(entry),
        })
    return {
        "id": init_id,
        "title": _title(body),
        "registry": _relative(path, state_root),
        "state": state,
        "state_since": state_since(events, init_id, state),
        "next_step": _jsonable({k: v for k, v in fm["next_step"].items()
                                if k not in registry_history.KEYS}
                               if isinstance(fm.get("next_step"), dict) else fm.get("next_step")),
        "history": _jsonable(registry_history.lift(fm, None) or None),
        "blockers": blocker_views(fm.get("next_step"), github=github),
        "features": features,
        "decisions": decisions.summary(state_root, init_id),
        "limits": limits.view(state_root, repos_root, init_id,
                              fm.get("feature_graph") or fm.get("task_graph") or [], events),
        "escalations": [e for e in (escalations or [])
                        if e["correlation_id"] and e["correlation_id"].split("/")[0] == init_id],
    }


def build_status(state_root: Path, repos_root: Path, *, initiative: str | None = None,
                 include_closed: bool = False, github: bool = False,
                 check_resources: bool = False) -> dict:
    paths_ = registries(state_root)
    if initiative:
        paths_ = [p for p in paths_ if p.stem == initiative]
    events_by_init = {p.stem: read_events(state_root, p.stem) for p in registries(state_root)}
    escalations = open_escalations(state_root, events_by_init)
    claims = resources.read_claims(state_root)
    views = []
    for p in paths_:
        view = initiative_view(p, state_root, repos_root, github=github, escalations=escalations,
                               claims=claims)
        if include_closed or initiative or view["state"] not in TERMINAL_STATES:
            views.append(view)
    needed = [r["name"] for v in views for f in v["features"] for r in f["resources"]]
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "state_root": str(state_root),
        "github": github,
        "initiatives": views,
        "escalations": escalations,
        "resources_checked": check_resources,
        "resources": resources.overview(state_root, needed, run_checks=check_resources, claims=claims),
    }


# --------------------------------------------------------------------------- #
# generated feature-states table (#156)
# --------------------------------------------------------------------------- #

TABLE_BEGIN = "<!-- specfuse:feature-states:begin -->"
TABLE_END = "<!-- specfuse:feature-states:end -->"
_TABLE_RE = re.compile(re.escape(TABLE_BEGIN) + r".*?" + re.escape(TABLE_END), re.DOTALL)


def render_feature_table(view: dict) -> str:
    """The registry's feature-states table for one initiative view, between its markers."""
    rows = [
        TABLE_BEGIN,
        "<!-- Generated from the event log and GitHub labels by the poller "
        "(`specfuse pm status --feature-table`). Edits inside these markers are overwritten. -->",
        "",
        "| Feature | Type | Repo | Issue | State | Since | Depends on |",
        "|---|---|---|---|---|---|---|",
    ]
    for f in view["features"]:
        label = f["label"] or {}
        state = (label.get("state") or "?").removeprefix("state:")
        if f.get("close_review"):
            state += f" (close: {describe_close(f['close'], f['close_review']['reasons']).removeprefix('verdict ')})"
        since = (label.get("since") or "-")[:10]
        rows.append(f"| {f['id']} | {f['type'] or '?'} | {f['assigned_repo'] or '?'} | "
                    f"{f['issue'] or '-'} | {state} | {since} | {', '.join(f['depends_on']) or '-'} |")
    rows.append(TABLE_END)
    return "\n".join(rows)


def replace_feature_table(text: str, table: str) -> str | None:
    """*text* with its marked block replaced by *table*; None when *text* has no markers
    (a registry opts in by adding them)."""
    if not _TABLE_RE.search(text):
        return None
    return _TABLE_RE.sub(lambda _m: table, text, count=1)


def update_feature_table(path: Path, state_root: Path, *, live: dict[str, dict] | None = None,
                         dry_run: bool = False) -> bool:
    """Regenerate the marked table in the registry at *path*. Returns whether it changed
    (or would, in dry-run). Registries without markers are left alone."""
    text = path.read_text(encoding="utf-8")
    view = initiative_view(path, state_root, state_root.parent, live=live or {})
    new = replace_feature_table(text, render_feature_table(view))
    if new is None or new == text:
        return False
    if not dry_run:
        path.write_text(new, encoding="utf-8")
    return True


# --------------------------------------------------------------------------- #
# human output
# --------------------------------------------------------------------------- #


def render_text(status: dict) -> str:
    lines: list[str] = []
    if not status["initiatives"]:
        lines.append("no open initiatives")
    for init in status["initiatives"]:
        since = f" since {init['state_since']}" if init["state_since"] else ""
        title = f" — {init['title']}" if init["title"] else ""
        lines.append(f"{init['id']}  {init['state']}{since}{title}")
        step = init["next_step"]
        if step:
            lines.append(f"  next: {step.get('summary')} (owner: {step.get('owner')})")
            for item in herdr.owed(step):
                do = f" — do: {item['do']}" if item.get("do") else ""
                lines.append(f"  needs you [{item.get('level')}] {item.get('what')}{do}")
        for b in init.get("blockers") or []:
            detail = f" — {b['detail']}" if b.get("detail") else ""
            against = f" (reported against {b['feature']})" if b.get("feature") else ""
            lines.append(f"  blocked by {blockers.describe(b)}{against}: {b['status']}{detail}")
        for f in init["features"]:
            label = f["label"]["state"] if f["label"] else "?"
            deps = ",".join(f["depends_on"]) or "-"
            loc = f["location"]
            where = f"  @ {loc['worktree']}" + ("" if loc["exists"] else " (gone)") if loc else ""
            amended = f"  brief amended by {', '.join(f['amended_by'])}" if f.get("amended_by") else ""
            lines.append(f"  {f['id']} {f['type'] or '?':16} {label:20} deps={deps:10}{where}{amended}")
            if f.get("blocked"):
                b = f["blocked"]
                what = "the environment" if b.get("reason") == "environment" else (b.get("reason") or "?")
                detail = f": {b['detail']}" if b.get("detail") else ""
                lines.append(f"      blocked by {what} (last attempt {b.get('at')}){detail}")
            if f.get("regen"):
                held = "".join(f"; blocked by {ref}" for ref in f["regen"]["blocked_by"])
                lines.append(f"      regen {regen.describe(f['id'], f['regen']).split(' ', 1)[1]}{held}")
            review = f.get("close_review")
            if review:
                lines.append(f"      done without a met close ({describe_close(f['close'], review['reasons'])}): "
                             "record who accepted it and why, or open the follow-up")
                if review["gaps"] is None:
                    lines.append("      gaps: not read (no checkout holds the feature folder)")
                for gap in review["gaps"] or []:
                    filed = f"tracked as {gap['tracked_as']}" if gap["tracked_as"] else "not filed"
                    lines.append(f"      gap: {gap['title']} ({filed})")
            if f.get("running"):
                held = ", ".join(f"{r['name']} ({r['mode']})" for r in f["resources"]) or "no resources"
                lines.append(f"      running (pid {f['running']['pid']}, since {f['running']['since']}); "
                             f"holds {held}")
        dec = init.get("decisions")
        if dec:
            extra = "".join(f", {n} {what}" for n, what in ((dec["under_review"], "under review"),
                                                             (dec["invalid"], "failing the check")) if n)
            lines.append(f"  decisions: {dec['current']} current, {dec['agent_taken']} taken by agents "
                         f"({dec['low_confidence']} low confidence){extra}")
        cap = init.get("limits") or {}
        if cap.get("max_cost_usd") or cap.get("max_agent_hours") or cap.get("cost_usd"):
            of_cost = f" of ${cap['max_cost_usd']:.2f}" if cap.get("max_cost_usd") else ""
            of_hours = f" of {cap['max_agent_hours']:g} h" if cap.get("max_agent_hours") else ""
            lines.append(f"  spend: ${cap['cost_usd']:.2f}{of_cost}, agent time "
                         f"{cap['agent_hours']:.1f} h{of_hours}")
        for reason in cap.get("over") or []:
            lines.append(f"  over budget: {reason} — nothing more is started")
        if cap.get("stopped"):
            lines.append(f"  {limits.describe_stop(cap['stopped'])} — `specfuse pm resume` lifts it")
        lines.append("")
    shown = [r for r in status.get("resources") or [] if r["held_by"] or r["external"]]
    if shown:
        lines.append("resources:")
        for r in shown:
            parts = [f"{h['feature']} ({h['mode']})" for h in r["held_by"]]
            ext = r["external"] or {}
            if ext.get("holder"):
                parts.append(f"outside the orchestrator: {ext['holder']}")
            elif ext.get("error"):
                parts.append(f"check failed: {ext['error']}")
            lines.append(f"  {r['name']}: {'; '.join(parts) if parts else 'free'}")
        lines.append("")
    if status["escalations"]:
        lines.append("unanswered escalations:")
        for e in status["escalations"]:
            lines.append(f"  {e['file']}  {e['correlation_id'] or '?'}  {e['reason'] or '?'}")
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm status",
        description="Where each initiative stands. Read only; offline unless --github.",
    )
    ap.add_argument("--json", action="store_true", help="print the documented JSON contract")
    ap.add_argument("--initiative", metavar="ID", help="only this initiative (INIT-YYYY-NNNN)")
    ap.add_argument("--all", action="store_true", help="include done and abandoned initiatives")
    ap.add_argument("--github", action="store_true",
                    help="also read live feature labels and issues from GitHub, and evaluate "
                         "the next step's external blockers and each regen entry's pull request "
                         "checks (network)")
    ap.add_argument("--feature-table", action="store_true",
                    help="print each initiative's generated feature-states table (markdown)")
    ap.add_argument("--check-resources", action="store_true",
                    help="also run the check commands of project/resources.yml, to show holders "
                         "the orchestrator did not start (runs shell commands)")
    ap.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    ap.add_argument("--repos-root", metavar="PATH",
                    help="parent of the component checkouts (default: the state root's parent)")
    args = ap.parse_args(argv)
    try:
        state_root = paths.state_root(args.state_root)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    repos_root = Path(args.repos_root) if args.repos_root else state_root.parent
    if args.initiative and not (state_root / "features" / f"{args.initiative}.md").is_file():
        sys.stderr.write(f"error: no registry features/{args.initiative}.md\n")
        return 2
    status = build_status(state_root, repos_root, initiative=args.initiative,
                          include_closed=args.all, github=args.github,
                          check_resources=args.check_resources)
    if args.feature_table:
        for view in status["initiatives"]:
            sys.stdout.write(f"## {view['id']}\n\n{render_feature_table(view)}\n\n")
    elif args.json:
        sys.stdout.write(json.dumps(status, indent=2) + "\n")
    else:
        sys.stdout.write(render_text(status))
    return 0


if __name__ == "__main__":
    sys.exit(main())
