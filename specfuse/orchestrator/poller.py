#!/usr/bin/env python3
"""Orchestrator poller — coordination driver (MVP).

A "dumb driver" in the loop.py tradition: it holds no business logic beyond
reading state, recomputing dependencies, dispatching ready work, and recording
what happened. Per orchestrator-architecture.md §7.2 the poller is a dispatcher,
not a brain; per the architecture addendum §A.10 the loop's dispatch/verify/retry
semantics are the *reference* the poller honors — they decompose across the poller
(this file), PM dependency recomputation (here, automating
agents/pm/skills/dependency-recomputation), and the merge watcher (separate
GitHub Action).

Unit model (docs/naming-convention.md, Model B): the orchestrator coordinates an
INITIATIVE and dispatches each FEATURE to a component repo's loop, which owns the
feature's internal gates and work units. The dispatched unit is the feature
(one GitHub issue labelled `specfuse:feature`); its open/closed state plus its
`state:*` label are the canonical state (architecture §3).

What this MVP does, per pass, for one initiative registry (plus, after the initiative-level
progression, the external-blocker watch of #206: once every `next_step.blocked_by` entry has
cleared, the step goes back to `pm-agent` with the entries recorded in `blocked_by_cleared`
and a `needs_human` notice, which Herdr shows as `blocked`):
  1. Parse the registry frontmatter (feature_graph or legacy task_graph).
  2. Read live GitHub state of every feature issue (state:* label + open/closed),
     matched by the [INIT-YYYY-NNNN/FNN] title prefix across involved_repos.
  2b. QA closure (#254), only with `qa_execution_close: auto-on-pass` in
     `project/autonomy.yml`: a `qa_execution` feature in `state:in-review` whose latest
     run passed, with no regression open, is moved to `state:done`, its issue closed and a
     `task_completed` (`to_state: done`) recorded, so recomputation releases its dependants
     in the same pass. See `specfuse.orchestrator.qa_close`.
  3. Dependency recomputation: flip every `state:pending` feature whose
     depends_on targets are all `state:done` to `state:ready`, emitting one
     `task_ready` event per flip. Idempotent under replay; malformed graph state
     escalates rather than clobbers (mirrors the PM skill's correctness bar).
  4. Dispatch: hand each `state:ready` feature to the dispatch backend. The real
     backend (invoke the component-loop on the feature issue) lands with the loop
     GitHub feature-pick (Track B); until then StubDispatch records intent only.
  5. Completion: a feature whose issue is closed or carries `state:done` is
     treated as done (drives the next pass's recomputation).

Explicitly NOT in this MVP (owned elsewhere / later):
  - The actual grind (component-loop; Track B).
  - in_review -> done merge (merge watcher GitHub Action; architecture §10).
  - Spinning detection, wall-clock/token budgets (architecture §6.4).
  - feature_state_changed / feature close on last feature done.

State writers respected: this poller is the single writer of the feature-level
`pending -> ready` transition (acting as the PM agent; source: pm), and, when the operator
hands it over in `project/autonomy.yml`, of `in_review -> done` on an all-pass
`qa_execution` task (#254). It does not perform any transition it does not own.

Invocation:
    specfuse poller                      # newest INIT-*.md registry, one pass
    specfuse poller --feature features/INIT-2026-0001.md
    specfuse poller --dry-run            # no label writes, no events, no dispatch
    specfuse poller --interval 60        # loop every 60s (Ctrl-C to stop)

Requires: pyyaml (bundled with the specfuse-orchestrator package) and the `gh` CLI authenticated.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from specfuse.orchestrator import blockers, herdr, ids, paths, qa_close, regen, registry_history
from specfuse.orchestrator._version import resolve_agent_version
from specfuse.orchestrator.cli import self_provision_if_stale
from specfuse.orchestrator.validate_event import validate as validate_event
from specfuse.orchestrator.validate_frontmatter import validate as validate_frontmatter_content

try:
    import yaml
except ImportError:
    sys.stderr.write(
        "error: pyyaml required. install: pip install specfuse-orchestrator\n"
    )
    sys.exit(2)

# States that schema-require a `next_step` block per feature-frontmatter.schema.json root allOf.
STATES_REQUIRING_NEXT_STEP = {"planning", "plan_review", "generating", "in_progress", "blocked"}

# State-default next_step blocks: what `specfuse pm transition` (#272) writes when no next_step is
# given, and what the poller writes on the two transitions it owns, so either satisfies the schema
# without caller input. The commands they name are the canonical ones (no project skill).
NEXT_STEP_DEFAULTS = {
    "planning": {
        "summary": "PM session — run the `task-decomposition` skill to draft the feature_graph.",
        "owner": "pm-agent",
    },
    "plan_review": {
        "summary": "Review `features/<INIT>-plan.md`; approve with `specfuse pm transition --to generating"
                   " --trigger plan_approved` (or request edits).",
        "owner": "human",
        "blocking_on": "human approval of plan",
        "needs_human": [{
            "id": "plan-approval",
            "what": "Review and approve the initiative plan",
            "do": "specfuse pm transition --initiative <INIT> --to generating --trigger plan_approved",
            "level": "stops",
        }],
    },
    "generating": {
        "summary": "PM session — run the regeneration for the involved repos (the `regeneration-run` skill).",
        "owner": "pm-agent",
    },
    "in_progress": {
        "summary": "Re-run `specfuse runner`; dispatch any ready `qa_*` features via `python3 -m specfuse.orchestrator.qa_dispatcher`.",
        "owner": "runner",
    },
    "blocked": {
        "summary": "Resolve the open `/inbox/` blocker, then `specfuse pm transition --to in_progress`.",
        "owner": "human",
        "blocking_on": "open inbox file (see most recent human_escalation event payload)",
        "needs_human": [{
            "id": "resolve-blocker",
            "what": "Resolve the open human-escalation inbox file blocking this initiative",
            "do": "specfuse pm transition --initiative <INIT> --to in_progress --trigger blocker_resolved"
                  " (after resolving the inbox file)",
            "level": "stops",
        }],
    },
}

TITLE_ID_RE = re.compile(rf"\[({ids.ROOT_ID}(?:/F\d{{2}})?)\]")
SUBID_RE = re.compile(r"^(F\d{2}|T\d{2})$")

STATE_LABELS = {
    "state:pending", "state:ready", "state:in-progress", "state:in-review",
    "state:blocked-spec", "state:blocked-human", "state:done", "state:abandoned",
}


# --------------------------------------------------------------------------- #
# gh helpers
# --------------------------------------------------------------------------- #

def gh_json(args: list[str]) -> object:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout) if proc.stdout.strip() else None


def list_feature_issues(repo: str, initiative: str) -> list[dict]:
    """All issues for `initiative` in `repo` that carry either the impl-feature
    pick label (`specfuse:feature`) or the QA-feature pick label
    (`specfuse:qa-feature`). Returned deduped by issue number so the poller can
    project state for both impl and QA features in one pass.
    """
    out: dict[int, dict] = {}
    for label in ("specfuse:feature", "specfuse:qa-feature"):
        data = gh_json([
            "issue", "list", "--repo", repo, "--state", "all",
            "--label", label, "--search", initiative,
            "--json", "number,title,state,labels", "--limit", "200",
        ]) or []
        for issue in data:
            out[issue["number"]] = issue
    return list(out.values())


# --------------------------------------------------------------------------- #
# registry model
# --------------------------------------------------------------------------- #

@dataclass
class Feature:
    fid: str                      # e.g. "F06"
    ftype: str
    depends_on: list[str]
    assigned_repo: str
    # filled from GitHub:
    issue_number: int | None = None
    issue_repo: str | None = None
    gh_state: str | None = None   # OPEN / CLOSED
    state_label: str | None = None  # state:ready ...
    autonomy_label: str | None = None  # autonomy:review ...
    # a regeneration planned as its own entry (#228): the entry's `regen` mapping, and what
    # its pull request's checks said this pass (`regen.pr_status`); None for other features
    regen: dict | None = None
    regen_status: dict | None = None
    # the feature's state from the initiative's event log (#300), read only when no issue
    # label gives it: catch-up packages, specs and QA features, initiatives with no issues
    event_state: str | None = None


@dataclass
class Initiative:
    correlation_id: str
    involved_repos: list[str]
    autonomy_default: str
    state: str = ""               # frontmatter feature/initiative state
    features: dict[str, Feature] = field(default_factory=dict)
    registry_path: Path | None = None


def parse_frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise ValueError(f"{path}: no frontmatter block")
    end = text.index("\n---", 3)
    return yaml.safe_load(text[3:end])


def load_initiative(path: Path) -> Initiative:
    fm = parse_frontmatter(path)
    graph = fm.get("feature_graph") or fm.get("task_graph") or []
    init = Initiative(
        correlation_id=fm["correlation_id"],
        involved_repos=fm.get("involved_repos", []),
        autonomy_default=fm.get("autonomy_default", "review"),
        state=fm.get("state", ""),
        registry_path=path,
    )
    for entry in graph:
        f = Feature(
            fid=entry["id"],
            ftype=entry["type"],
            depends_on=list(entry.get("depends_on", [])),
            assigned_repo=entry["assigned_repo"],
            regen=entry.get(regen.FIELD) if isinstance(entry.get(regen.FIELD), dict) else None,
        )
        init.features[f.fid] = f
    return init


def hydrate_from_github(init: Initiative) -> None:
    """Match each feature to its issue and read live state."""
    by_id: dict[str, dict] = {}
    for repo in init.involved_repos:
        for issue in list_feature_issues(repo, init.correlation_id):
            m = TITLE_ID_RE.search(issue["title"])
            if not m:
                continue
            cid = m.group(1)  # INIT-2026-0001/F06
            if "/" not in cid:
                continue
            fid = cid.split("/", 1)[1]
            issue["_repo"] = repo
            by_id[fid] = issue
    for fid, feat in init.features.items():
        issue = by_id.get(fid)
        if not issue:
            continue
        feat.issue_number = issue["number"]
        feat.issue_repo = issue["_repo"]
        feat.gh_state = issue["state"].upper()
        labels = {lbl["name"] for lbl in issue.get("labels", [])}
        state = labels & STATE_LABELS
        feat.state_label = next(iter(state)) if state else None
        auton = {lbl for lbl in labels if lbl.startswith("autonomy:")}
        feat.autonomy_label = next(iter(auton)) if auton else None


def hydrate_from_events(init: Initiative) -> None:
    """Give each feature that has no issue label its state from the event log (#300).

    A feature with no issue (a catch-up package done outside dispatch, a specs or QA feature,
    an initiative whose issues were never written) never counted as done. A label, when there
    is one, always wins. `state:done` from the log is final: a later event does not undo a
    recorded completion; otherwise the last labelled event wins.
    """
    from specfuse.orchestrator import status  # status imports the poller lazily, not at load

    if init.registry_path is None:
        return
    events = status.read_events(init.registry_path.parent.parent, init.correlation_id)
    for fid, feat in init.features.items():
        feat.event_state = None
        if feat.state_label is not None:
            continue
        cid = f"{init.correlation_id}/{fid}"
        if any(ev.get("correlation_id") == cid and status._event_label(ev) == "state:done"
               for ev in events):
            feat.event_state = "state:done"
        else:
            last = status.label_from_events(events, cid)
            feat.event_state = last["state"] if last else None


# --------------------------------------------------------------------------- #
# state helpers
# --------------------------------------------------------------------------- #

def state_of(feat: Feature) -> str | None:
    """The issue's label, else (#300) the event log's state."""
    return feat.state_label or feat.event_state


def is_done(feat: Feature) -> bool:
    """Done: the issue says so, or (no label, #300) the event log records its completion, or
    (a regen entry, #228) its pull request is merged with no failed or running check."""
    return (state_of(feat) == "state:done" or feat.gh_state == "CLOSED"
            or regen.done(feat.regen_status))


def is_drained(feat: Feature) -> bool:
    """Nothing left to run for the initiative's close (#297): done, or abandoned. Not used for
    dependencies: an abandoned feature delivered nothing a dependent could build on."""
    return is_done(feat) or state_of(feat) == "state:abandoned"


def evaluate_regens(init: Initiative, run: blockers.Gh | None = None) -> None:
    """Read the pull request of every regen entry that names one (#228) and print where each
    regeneration stands. A failure is reported against the regen entry, naming the features
    that wait for it, never against one of their work units."""
    entries = {fid: f for fid, f in sorted(init.features.items()) if f.regen is not None}
    if not entries:
        return
    print("  regen:")
    graph = [{"id": f.fid, "depends_on": f.depends_on, **({regen.FIELD: f.regen} if f.regen else {})}
             for f in init.features.values()]
    for fid, feat in entries.items():
        entry = {"id": fid, regen.FIELD: feat.regen}
        if regen.pr_ref(entry) and not (feat.state_label == "state:done" or feat.gh_state == "CLOSED"):
            feat.regen_status = regen.pr_status(regen.pr_ref(entry), run)
        view = regen.view(entry) | (feat.regen_status or {})
        if is_done(feat) and feat.regen_status is None:
            view["status"], view["detail"] = "done", "its issue is done"
        print(f"    {regen.describe(fid, view)}")
        if view["status"] == regen.FAILING:
            waiting = [g["id"] for g in graph if fid in regen.unmet(g["id"], graph, set())]
            print(f"      {regen.report_against(fid, waiting)}")


def feature_autonomy(init: Initiative, feat: Feature) -> str:
    """Effective autonomy level for a feature (label overrides feature default)."""
    if feat.autonomy_label:
        return feat.autonomy_label.split(":", 1)[1]
    return init.autonomy_default


def read_event_log(init: Initiative) -> list[dict]:
    log = paths.state_root() / "events" / f"{init.correlation_id}.jsonl"
    if not log.is_file():
        return []
    out = []
    for line in log.read_text().splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def current_initiative_state(init: Initiative) -> str:
    """Authoritative state: the last initiative-level feature_state_changed in the
    log, else the registry frontmatter value."""
    last = init.state
    for ev in read_event_log(init):
        if (ev.get("event_type") == "feature_state_changed"
                and ev.get("correlation_id") == init.correlation_id):
            to = ev.get("payload", {}).get("to_state")
            if to:
                last = to
    return last


FRONTMATTER_RE = re.compile(r"\A---\n(.*?\n)---\n", re.DOTALL)


def _today_iso() -> str:
    return dt.date.today().isoformat()


def _now_utc_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _default_next_step(to_state: str) -> dict:
    """State-default next_step block for the transitions this poller owns.

    `NEXT_STEP_DEFAULTS` is the source of record, shared with `specfuse pm
    transition`, so the runtime can satisfy the schema without caller input. Always stamps `updated` to today, and each
    `needs_human` item's `since` to now (UTC) — the moment the poller made the
    person's action owed.
    """
    base = NEXT_STEP_DEFAULTS.get(to_state)
    if not base:
        raise RuntimeError(f"no default next_step for to_state={to_state!r}")
    step = {**base, "updated": _today_iso()}
    if "needs_human" in base:
        since = _now_utc_iso()
        step["needs_human"] = [{**item, "since": since} for item in base["needs_human"]]
    return step


def _validate_frontmatter(path: Path) -> None:
    errors = validate_frontmatter_content(path)
    if errors:
        raise RuntimeError(
            f"frontmatter validation failed for {path.name}: " + "\n".join(errors)
        )


# Key order the poller writes a next_step block in. Keys it does not know (a field added
# by a later schema) follow in their own order, so a rewrite never drops one.
_NEXT_STEP_ORDER = ("summary", "owner", "owner_repo", "blocking_on", "blocked_by", "needs_human",
                    "updated", "blocked_by_cleared", "needs_human_answered")
_ITEM_ORDER = ("id", "what", "do", "level", "since", "ref", "kind", "until", "feature", "note",
               "cleared_at", "evidence", "answer", "text", "at", "via", "scope", "revoked_at",
               "revoked_text")


def _ordered(data: dict, order: tuple[str, ...]) -> list[str]:
    return [k for k in order if k in data] + [k for k in data if k not in order]


def _yaml_scalar(val: object) -> str:
    """*val* as a YAML scalar. Strings are always double-quoted, on one line, by PyYAML's own
    emitter, so any text (line breaks, quotes, backslashes, non-ASCII) reads back byte for
    byte, and a date or date-time stays a string rather than becoming a timestamp."""
    if isinstance(val, bool):
        return "true" if val else "false"
    if val is None:
        return "null"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, (dt.date, dt.datetime)):
        val = val.isoformat()  # an unquoted date YAML read as a date goes back as a string
    return yaml.safe_dump(str(val), default_style='"', allow_unicode=True,
                          width=1_000_000_000).rstrip("\n").removesuffix("\n...")


def _yaml_lines(key: str, val: object, indent: int) -> list[str]:
    pad = " " * indent
    if isinstance(val, dict):
        out = [f"{pad}{key}:"]
        for k in _ordered(val, _ITEM_ORDER):
            out += _yaml_lines(k, val[k], indent + 2)
        return out
    if isinstance(val, list):
        out = [f"{pad}{key}:"]
        for item in val:
            if isinstance(item, dict):
                lines: list[str] = []
                for k in _ordered(item, _ITEM_ORDER):
                    lines += _yaml_lines(k, item[k], indent + 4)
                if lines:
                    lines[0] = f"{pad}  - " + lines[0][indent + 4:]
                out += lines
            else:
                out.append(f"{pad}  - {_yaml_scalar(item)}")
        return out
    return [f"{pad}{key}: {_yaml_scalar(val)}"]


def _yaml_history_block(history: dict) -> str:
    out_lines = ["history:"]
    for key in NEXT_STEP_HISTORY:
        if history.get(key):
            out_lines += _yaml_lines(key, history[key], 2)
    return "\n".join(out_lines) + "\n"


def _yaml_dump_block(data: dict) -> str:
    """Dump a next_step block as YAML, every string double-quoted (else PyYAML would read an
    unquoted `updated` or `since` back as a date, which fails the JSON-schema string type).
    Nested lists (`needs_human`, `blocked_by`, their histories) keep every field."""
    out_lines = ["next_step:"]
    for key in _ordered(data, _NEXT_STEP_ORDER):
        out_lines += _yaml_lines(key, data[key], 2)
    return "\n".join(out_lines) + "\n"


def _rewrite_registry(path: Path, new_state: str, next_step: dict | None,
                      history_replace: dict | None = None) -> None:
    """Rewrite the registry frontmatter with the new state and next_step block.

    Preserves field ordering by editing in place: rewrites the `state:` line,
    then strips any existing `next_step:` block, then inserts the new block
    (or omits it for terminal/pre-planning transitions). *history_replace* maps a
    history key to the full list it becomes (an entry changed in place, such as a revoked
    standing authorization); every other history list is lifted as usual.
    """
    text = path.read_text(encoding="utf-8")
    m = FRONTMATTER_RE.match(text)
    if not m:
        raise RuntimeError(f"no YAML frontmatter found in {path.name}")
    fm = m.group(1)

    # 1. state line
    if not re.search(r"^state: .*$", fm, flags=re.MULTILINE):
        raise RuntimeError(f"registry state line not found in {path.name}")
    new_fm = re.sub(r"^state: .*$", f"state: {new_state}", fm, count=1, flags=re.MULTILINE)

    # 2. lift the history lists out of the old and the new next_step into the root `history`
    #    block, which nothing strips: next_step goes at done/abandoned, the history must not.
    current = yaml.safe_load(fm) or {}
    history = lift_history(current, next_step)
    for key, items in (history_replace or {}).items():
        if key not in NEXT_STEP_HISTORY:
            raise RuntimeError(f"{key!r} is not a history list")
        if items:
            history[key] = list(items)
        else:
            history.pop(key, None)
    history = {k: history[k] for k in NEXT_STEP_HISTORY if k in history}
    if next_step is not None:
        next_step = {k: v for k, v in next_step.items() if k not in NEXT_STEP_HISTORY}

    # 3. strip any existing next_step and history blocks (key: followed by indented lines)
    for key in ("next_step", "history"):
        new_fm = re.sub(
            rf"^{key}:\n(?:[ \t]+.*\n)*",
            "",
            new_fm,
            count=1,
            flags=re.MULTILINE,
        )

    # 4. insert the new blocks before feature_graph: (or task_graph:)
    block = _yaml_dump_block(next_step) if next_step is not None else ""
    if history:
        block += _yaml_history_block(history)
    if block:
        anchor = re.search(r"^(feature_graph|task_graph):", new_fm, flags=re.MULTILINE)
        if not anchor:
            # no graph field: append at end of frontmatter
            new_fm = new_fm.rstrip("\n") + "\n" + block
        else:
            new_fm = new_fm[:anchor.start()] + block + new_fm[anchor.start():]

    path.write_text("---\n" + new_fm + "---\n" + text[m.end():], encoding="utf-8")


def write_next_step(path: Path, next_step: dict) -> None:
    """Replace the registry's next_step block with *next_step*, keeping its state and every
    other field, then validate. On any failure the file is restored as it was and the error
    re-raised: a registry is never left half-written or invalid."""
    original = path.read_text(encoding="utf-8")
    try:
        _rewrite_registry(path, str(parse_frontmatter(path)["state"]), next_step)
        _validate_frontmatter(path)
    except Exception:
        path.write_text(original, encoding="utf-8")
        raise


def write_history(path: Path, history_replace: dict) -> None:
    """Replace whole lists of the registry's root `history` block (state and next_step kept
    as they are), then validate. Restores the file on any failure, like write_next_step."""
    original = path.read_text(encoding="utf-8")
    try:
        fm = parse_frontmatter(path)
        step = fm.get("next_step") if isinstance(fm.get("next_step"), dict) else None
        _rewrite_registry(path, str(fm["state"]), step, history_replace)
        _validate_frontmatter(path)
    except Exception:
        path.write_text(original, encoding="utf-8")
        raise


# Lists on next_step that record what already happened (#206, #212). They outlive the step
# they were written on: every rewrite of next_step carries them over.
NEXT_STEP_HISTORY = registry_history.KEYS
lift_history = registry_history.lift
history_view = registry_history.view


def carry_history(old_step: dict | None, new_step: dict) -> dict:
    """*new_step* with the history lists of *old_step* carried over (new entries win)."""
    out = dict(new_step)
    for key in NEXT_STEP_HISTORY:
        if (old_step or {}).get(key) and key not in out:
            out[key] = list(old_step[key])
    return out


def owed_of(step: dict | None, leaving: str | None = None) -> tuple[list[dict], list[dict]]:
    """(open `needs_human` items, `blocked_by` entries) of *step*: what a rewrite must not drop
    silently (#315). The default item of the state being left (*leaving*) is satisfied by
    leaving it (`plan-approval` when leaving plan_review, `resolve-blocker` when leaving
    blocked), so it is not kept."""
    step = step or {}
    done_by_leaving = NEXT_STEP_DEFAULTS.get(leaving or "", {}).get("needs_human") or []
    ids = {i.get("id") for i in done_by_leaving}
    whats = {i.get("what") for i in done_by_leaving}

    def satisfied(item: dict) -> bool:
        item_id = str(item.get("id") or "")
        return item.get("what") in whats or any(item_id == d or item_id.startswith(f"{d}-") for d in ids)

    needs = [i for i in step.get("needs_human") or []
             if isinstance(i, dict) and not i.get("answer") and not satisfied(i)]
    blockers_ = [b for b in step.get("blocked_by") or [] if isinstance(b, dict)]
    return needs, blockers_


def describe_owed(needs: list[dict], blockers_: list[dict]) -> str:
    parts = []
    if needs:
        ids = ", ".join(str(i.get("id") or i.get("what", "?")) for i in needs)
        parts.append(f"{len(needs)} needs_human item(s) ({ids})")
    if blockers_:
        parts.append(f"{len(blockers_)} blocked_by {'entry' if len(blockers_) == 1 else 'entries'}")
    return ", ".join(parts)


def keep_owed(new_step: dict, needs: list[dict], blockers_: list[dict]) -> dict:
    """*new_step* with the old step's open items and external blockers kept (#315). A default
    item that repeats a kept one (same id or same text) is not added twice."""
    out = dict(new_step)
    if needs:
        seen_ids = {i.get("id") for i in needs if i.get("id")}
        seen_what = {i.get("what") for i in needs}
        extra = [i for i in out.get("needs_human") or []
                 if i.get("id") not in seen_ids and i.get("what") not in seen_what]
        out["needs_human"] = list(needs) + extra
    if blockers_ and not out.get("blocked_by"):
        out["blocked_by"] = list(blockers_)
    return out


def with_free_ids(step: dict, frontmatter: dict | None) -> dict:
    """*step* with every owed `needs_human` item given an id no answered item holds (#305).

    A default id (`plan-approval`, `resolve-blocker`) already answered once, in `next_step` or in
    the root `history`, gets the next free suffix (`plan-approval-2`); an item with no id gets
    `nh-N`, so `specfuse pm answer --id` can always name it."""
    if not step.get("needs_human"):
        return step
    taken = {item.get("id") for item in (history_view(frontmatter or {}).get("needs_human_answered")
                                         or []) if isinstance(item, dict)}
    taken |= {item.get("id") for item in step.get("needs_human_answered") or [] if isinstance(item, dict)}
    items = []
    for item in step["needs_human"]:
        base = item.get("id") or "nh-1"
        new_id = _free_id({"needs_human_answered": [{"id": t} for t in taken if t]}, base)
        taken.add(new_id)  # also keeps two open items from sharing an id
        items.append({**item, "id": new_id})
    return {**step, "needs_human": items}


# Roadmap section markers.
def ROADMAP_HEADING_RE(cid):
    return re.compile(rf"^## {re.escape(cid)}\b.*$", re.MULTILINE)


def _project_next_step_to_roadmap(correlation_id: str, next_step: dict | None,
                                  state_root: Path | None = None) -> None:
    """Rewrite the `**Next step.** / **Owner.** / **Blocking on.** / **Updated.**`
    block in the matching roadmap section.

    Block lives immediately after the section's `**State: ...**` paragraph.
    A `## Notes` heading or the next `## ` heading bounds the section. When
    `next_step` is None (terminal/pre-planning), the existing block is stripped.
    Registry → roadmap projection; never the reverse.
    """
    roadmap_path = (state_root or paths.state_root()) / "roadmap.md"
    if not roadmap_path.is_file():
        return  # roadmap optional; skip silently
    text = roadmap_path.read_text()
    heading = ROADMAP_HEADING_RE(correlation_id).search(text)
    if not heading:
        print(f"    WARN roadmap: no `## {correlation_id}` section — skipping projection")
        return
    # find section bounds: from heading line to next `## ` (or EOF)
    sec_start = heading.start()
    next_h = re.search(r"^## ", text[heading.end():], flags=re.MULTILINE)
    sec_end = heading.end() + next_h.start() if next_h else len(text)
    section = text[sec_start:sec_end]

    # Bound stripping to just the four labelled paragraphs (don't eat unrelated trailing prose).
    stripped = re.sub(
        r"\n\n\*\*Next step\.\*\*[^\n]*"
        r"(?:\n\n\*\*Owner\.\*\*[^\n]*)?"
        r"(?:\n\n\*\*Blocking on\.\*\*[^\n]*)?"
        r"(?:\n\n\*\*Updated\.\*\*[^\n]*)?",
        "",
        section,
        count=1,
    )

    if next_step is None:
        new_section = stripped
    else:
        owner = next_step["owner"]
        owner_str = f"`{owner}`"
        if "owner_repo" in next_step:
            owner_str += f" — repo `{next_step['owner_repo']}`"
        parts = [
            "",
            f"**Next step.** {next_step['summary']}",
            "",
            f"**Owner.** {owner_str}",
        ]
        if "blocking_on" in next_step:
            parts += ["", f"**Blocking on.** {next_step['blocking_on']}"]
        parts += ["", f"**Updated.** {next_step['updated']}"]
        block = "\n".join(parts)
        # Insert after the section's `**State: ...**` paragraph (matches up to next blank line).
        state_para = re.search(r"\*\*State:[^\n]*(?:\n[^\n]+)*", stripped)
        if state_para:
            insert_at = state_para.end()
            new_section = stripped[:insert_at] + block + stripped[insert_at:]
        else:
            # no **State:** paragraph — append after heading line
            after_heading = stripped.find("\n") + 1
            new_section = stripped[:after_heading] + block.lstrip("\n") + "\n" + stripped[after_heading:]

    if new_section != section:
        roadmap_path.write_text(text[:sec_start] + new_section + text[sec_end:])
        print(f"    roadmap: projected next_step to `## {correlation_id}` section")


def update_registry_state(init: Initiative, old: str, new: str, dry_run: bool,
                          next_step: dict | None) -> None:
    if dry_run:
        print(f"    [dry-run] would set registry state: {old} -> {new}"
              + (f" + write next_step (owner={next_step['owner']})" if next_step else " + strip next_step"))
        return
    path = init.registry_path
    _rewrite_registry(path, new, next_step)
    _validate_frontmatter(path)
    init.state = new
    msg = f"    registry state: {old} -> {new}"
    if next_step:
        msg += f" + next_step (owner={next_step['owner']}, updated={next_step['updated']})"
    elif new in {"done", "abandoned", "drafting", "validating"}:
        msg += " + stripped next_step"
    print(msg)
    _project_next_step_to_roadmap(init.correlation_id, next_step)


def transition_initiative(init: Initiative, frm: str, to: str, trigger: str,
                          dry_run: bool, version: str) -> None:
    # Compute next_step for the target state: required mid-lifecycle, stripped at terminal.
    # The answered-needs and cleared-blocker histories survive the rewrite (#206, #212).
    next_step = _default_next_step(to) if to in STATES_REQUIRING_NEXT_STEP else None
    if next_step is not None and init.registry_path is not None and init.registry_path.is_file():
        fm = parse_frontmatter(init.registry_path)
        old = fm.get("next_step") if isinstance(fm.get("next_step"), dict) else None
        next_step = with_free_ids(keep_owed(carry_history(old, next_step), *owed_of(old, frm)), fm)
    update_registry_state(init, frm, to, dry_run, next_step)
    payload = {"from_state": frm, "to_state": to, "trigger": trigger}
    if next_step is not None:
        payload["next_step"] = next_step
    emit_event(init, event_skeleton(
        init.correlation_id, "feature_state_changed", "pm", version, payload,
    ), dry_run)


def event_skeleton(correlation_id: str, event_type: str, source: str,
                   source_version: str, payload: dict) -> dict:
    return {
        "timestamp": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "correlation_id": correlation_id,
        "event_type": event_type,
        "source": source,
        "source_version": source_version,
        "payload": payload,
    }


def pm_version() -> str:
    try:
        return resolve_agent_version("pm")
    except (KeyError, FileNotFoundError, ValueError):
        return "n/a"


def emit_event(init: Initiative, event: dict, dry_run: bool) -> None:
    """Validate via validate_event.validate(), then append to the event log."""
    if dry_run:
        print(f"    [dry-run] would emit {event['event_type']} {event['correlation_id']}")
        return
    line = json.dumps(event)
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
        tf.write(line + "\n")
        tmp = tf.name
    errors = validate_event(tmp)
    if errors:
        raise RuntimeError("event failed validation, not appended: " + "\n".join(errors))
    log = paths.state_root() / "events" / f"{init.correlation_id}.jsonl"
    with log.open("a") as fh:
        fh.write(line + "\n")
    print(f"    emitted {event['event_type']} {event['correlation_id']}")


def set_state_label(feat: Feature, new_state: str, dry_run: bool) -> None:
    assert feat.issue_repo and feat.issue_number
    if dry_run:
        print(f"    [dry-run] would set {feat.issue_repo}#{feat.issue_number} "
              f"{feat.state_label} -> {new_state}")
        return
    args = ["issue", "edit", str(feat.issue_number), "--repo", feat.issue_repo,
            "--add-label", new_state]
    if feat.state_label:
        args += ["--remove-label", feat.state_label]
    proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"label flip failed: {proc.stderr.strip()}")
    print(f"    {feat.issue_repo}#{feat.issue_number} {feat.state_label} -> {new_state}")
    feat.state_label = new_state


def close_issue(feat: Feature, dry_run: bool) -> None:
    """Close *feat*'s issue as completed (the `in_review -> done` of a task with no PR, #254)."""
    assert feat.issue_repo and feat.issue_number
    if dry_run:
        print(f"    [dry-run] would close {feat.issue_repo}#{feat.issue_number} as completed")
        return
    proc = subprocess.run(["gh", "issue", "close", str(feat.issue_number), "--repo",
                           feat.issue_repo, "--reason", "completed"], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"issue close failed: {proc.stderr.strip()}")
    feat.gh_state = "CLOSED"


# --------------------------------------------------------------------------- #
# feature label history (#155)
# --------------------------------------------------------------------------- #

FEATURE_LABEL_CHANGED = "feature_label_changed"
# A label the poller wrote shows up in the issue timeline a moment later, stamped by
# GitHub's clock; within this window it is the same change, not a second one.
_SAME_CHANGE_WINDOW = dt.timedelta(minutes=2)


def _parse_ts(ts: str) -> dt.datetime:
    return dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def label_change_event(init: Initiative, fid: str, frm: str | None, to: str, via: str,
                       version: str, at: str | None = None) -> dict:
    """A `feature_label_changed` event; *at* (GitHub's time) overrides the envelope timestamp."""
    cid = f"{init.correlation_id}/{fid}"
    ev = event_skeleton(cid, FEATURE_LABEL_CHANGED, "pm", version,
                        {"feature": cid, "from": frm, "to": to, "observed_via": via})
    if at:
        ev["timestamp"] = at
    return ev


def flip_state_label(init: Initiative, feat: Feature, new_state: str, dry_run: bool,
                     version: str) -> None:
    """Set *feat*'s `state:*` label and record the change (`observed_via: poller_write`)."""
    old = feat.state_label
    set_state_label(feat, new_state, dry_run)
    emit_event(init, label_change_event(init, feat.fid, old, new_state, "poller_write", version),
               dry_run)


def label_timeline(repo: str, number: int) -> list[dict]:
    """`[{"at", "label"}]`: every `state:*` label GitHub records being added to the issue,
    oldest first."""
    proc = subprocess.run(
        ["gh", "api", "--paginate", f"repos/{repo}/issues/{number}/timeline",
         "--jq", '.[] | select(.event == "labeled") | select(.label.name | startswith("state:"))'
                 ' | {at: .created_at, label: .label.name}'],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gh api timeline {repo}#{number} failed: {proc.stderr.strip()}")
    out = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    return sorted((x for x in out if x.get("label") in STATE_LABELS), key=lambda x: x["at"])


def unrecorded_label_changes(timeline: list[dict], recorded: list[dict]) -> list[dict]:
    """`[{"at", "from", "to"}]` for timeline label changes no `feature_label_changed` in
    *recorded* (one feature's) already covers: same `to`, within `_SAME_CHANGE_WINDOW`."""
    seen = [(_parse_ts(ev["timestamp"]), (ev.get("payload") or {}).get("to")) for ev in recorded]
    out = []
    prev: str | None = None
    for item in timeline:
        if item["label"] == prev:
            continue  # removed and put back, or listed twice: one change, not two (#306)
        at = _parse_ts(item["at"])
        if not any(to == item["label"] and abs(at - when) <= _SAME_CHANGE_WINDOW
                   for when, to in seen):
            out.append({"at": item["at"], "from": prev, "to": item["label"]})
        prev = item["label"]
    return out


def reconcile_label_history(init: Initiative, version: str, dry_run: bool,
                            timeline=label_timeline) -> int:
    """Record label changes made outside the poller, from each feature issue's timeline.

    Idempotent: a change already recorded (by this or by `flip_state_label`) is skipped.
    A feature whose timeline cannot be read is reported and skipped; the pass goes on.
    Returns how many events were emitted (or would be, in dry-run).
    """
    events = read_event_log(init)
    emitted = 0
    oldest: str | None = None
    for fid, feat in sorted(init.features.items()):
        if not (feat.issue_repo and feat.issue_number):
            continue
        cid = f"{init.correlation_id}/{fid}"
        recorded = [ev for ev in events
                    if ev.get("event_type") == FEATURE_LABEL_CHANGED and ev.get("correlation_id") == cid]
        try:
            items = timeline(feat.issue_repo, feat.issue_number)
        except RuntimeError as exc:
            print(f"    [warn] {cid}: label history not read: {exc}")
            continue
        for change in unrecorded_label_changes(items, recorded):
            emit_event(init, label_change_event(init, fid, change["from"], change["to"],
                                                "github_timeline", version, at=change["at"]), dry_run)
            emitted += 1
            oldest = change["at"] if oldest is None or change["at"] < oldest else oldest
    if emitted:
        # Each event carries the time GitHub recorded the change, not this pass's (#306).
        verb = "to record" if dry_run else "recorded"
        print(f"    {emitted} label change(s) {verb}, with GitHub's own times (oldest {oldest})")
    return emitted


# --------------------------------------------------------------------------- #
# dispatch backend (seam — real impl lands with loop GitHub feature-pick, Track B)
# --------------------------------------------------------------------------- #

def executor_for(feat: Feature) -> str:
    """Dispatch routing by feature type (docs/naming-convention.md §"Dispatch by feature type",
    resolved 2026-06-06): implementation features go to the component repo's LOOP (single-repo
    grind via the loop GitHub feature-pick); qa_* features go to the QA AGENT (a distinct
    cross-repo role — the loop is single-repo + edit-and-commit, QA is cross-repo and
    edit-free for execution). QA is the deliberate exception to uniform-loop dispatch."""
    return "qa-agent" if feat.ftype.startswith("qa_") else "component-loop"


class DispatchBackend:
    """Hands a ready feature to its execution surface, routed by `executor_for(feat)`:
    implementation features -> a component-repo loop (arrives with the loop GitHub feature-pick,
    Track B); qa_* features -> the QA agent (cross-repo; not a loop). Subclass and implement
    `dispatch`."""

    def dispatch(self, init: Initiative, feat: Feature, dry_run: bool) -> None:
        raise NotImplementedError


class StubDispatch(DispatchBackend):
    """Records intent only. No grind is started."""

    def dispatch(self, init: Initiative, feat: Feature, dry_run: bool) -> None:
        target = executor_for(feat)
        pending = ("loop adopt not invoked (stub)" if target == "component-loop"
                   else "handled by specfuse.orchestrator.qa_dispatcher")
        print(f"    [stub] ready to dispatch {init.correlation_id}/{feat.fid} ({feat.ftype}) "
              f"-> {target} @ {feat.assigned_repo} (#{feat.issue_number}); {pending}")


def _loop_module_available(module: str) -> bool:
    """True when `specfuse.loop.<module>` is importable from this interpreter."""
    import importlib.util
    try:
        return importlib.util.find_spec(f"specfuse.loop.{module}") is not None
    except ModuleNotFoundError:
        return False


def loop_command(repo: Path, module: str) -> list[str] | None:
    """Command prefix that runs the loop entry point `module` (`loop`, `adopt_feature`) for `repo`.

    Loop >= 0.35 ships its entry points in the specfuse-loop package rather than copying them into
    each repo's `.specfuse/scripts/` (#116), so the packaged module, run with this interpreter, comes
    first. A repo still carrying the legacy in-repo script is the fallback. Returns None when the
    repo has no Specfuse scaffold, or when neither form is reachable.
    """
    specfuse_dir = repo / ".specfuse"
    if not specfuse_dir.is_dir():
        return None
    if _loop_module_available(module):
        return [sys.executable, "-m", f"specfuse.loop.{module}"]
    legacy = specfuse_dir / "scripts" / f"{module}.py"
    if legacy.is_file():
        return [sys.executable, str(legacy)]
    return None


LOOP_MISSING_HINT = ("no `.specfuse/` scaffold, or specfuse-loop not importable from this "
                     "interpreter — run `specfuse init` in the repo / install the `specfuse` umbrella")


class LoopDispatch(DispatchBackend):
    """Real dispatch (Track B delivered the loop side). For an `implementation` feature it ADOPTS
    the feature into its component repo's loop (`specfuse.loop.adopt_feature <slug> <issue#>` → a runnable
    feature folder seeded from the issue body). QA features are not loop-dispatchable (→ QA agent;
    not wired). Idempotent: skips a feature whose loop feature-folder already exists.

    SCOPE (MVP): adopt only. The grind RUN (`loop.py`, which honors autonomy at gate-arm
    checkpoints) is the next increment and MUST take a per-repo driver lock first — the
    concurrent-driver scar (two drivers racing corrupted gate state) makes that lock mandatory
    before any auto-run is wired here.
    """

    def __init__(self, repos_root: Path):
        self.repos_root = repos_root

    def _checkout(self, slug: str) -> Path:
        return self.repos_root / slug.split("/")[-1]

    def dispatch(self, init: Initiative, feat: Feature, dry_run: bool) -> None:
        if executor_for(feat) != "component-loop":
            print(f"    [skip] {init.correlation_id}/{feat.fid} ({feat.ftype}) -> qa-agent: "
                  f"not loop-dispatchable; handled by specfuse.orchestrator.qa_dispatcher")
            return
        slug = feat.issue_repo or feat.assigned_repo
        path = self._checkout(slug)
        adopt = loop_command(path, "adopt_feature")
        if adopt is None:
            print(f"    [skip] {init.correlation_id}/{feat.fid}: loop not installed at {path} "
                  f"({LOOP_MISSING_HINT})")
            return
        feats_dir = path / ".specfuse" / "features"
        prefix = f"{init.correlation_id}-{feat.fid}"  # loop encodes INIT-…/FNN -> INIT-…-FNN-<slug>
        if feats_dir.is_dir() and any(d.name.startswith(prefix) for d in feats_dir.iterdir()):
            print(f"    [done] {init.correlation_id}/{feat.fid} already adopted in {path} — skip")
            return
        if dry_run:
            print(f"    [dry] would adopt {slug}#{feat.issue_number} into loop @ {path}")
            return
        r = subprocess.run([*adopt, slug, str(feat.issue_number)],
                           cwd=str(path), capture_output=True, text=True)
        if r.returncode == 0:
            print(f"    adopted {init.correlation_id}/{feat.fid} -> loop @ {path} "
                  f"(status: planned; arm to run)")
        else:
            print(f"    adopt FAILED {init.correlation_id}/{feat.fid}: {r.stderr.strip()}")


# --------------------------------------------------------------------------- #
# external blockers (#206)
# --------------------------------------------------------------------------- #

# Id of the needs_human item the watcher adds when it hands a step back to the PM (suffixed
# -2, -3, … when taken). The PM removes it when it picks the step up.
BLOCKERS_CLEARED_ID = "blockers-cleared"
_SUMMARY_MAX = 500
_WHAT_MAX = 300
_EVIDENCE_MAX = 300


def _free_id(step: dict, base: str) -> str:
    taken = {item.get("id") for key in ("needs_human", "needs_human_answered")
             for item in step.get(key) or [] if isinstance(item, dict)}
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"


def handed_back_step(correlation_id: str, step: dict, results: list[dict], *,
                     now: str, today: str) -> dict:
    """*step* once every `blocked_by` entry has cleared: owned by `pm-agent`, the entries
    moved to `blocked_by_cleared` (each stamped `cleared_at` and `evidence`), `blocking_on`
    (their prose summary) dropped, and a `needs_human` notice asking for a PM session, which
    is what Herdr and the Needs-you panel show."""
    refs = ", ".join(str(b.get("ref")) for b in step["blocked_by"])
    new = {k: v for k, v in step.items() if k not in ("blocked_by", "blocking_on", "owner_repo")}
    new["summary"] = _clip(f"Blockers cleared ({refs}); PM to pick up: {step['summary']}", _SUMMARY_MAX)
    new["owner"] = "pm-agent"
    new["updated"] = today
    cleared = []
    for blocker, result in zip(step["blocked_by"], results, strict=True):
        entry = {**blocker, "cleared_at": now}
        if result.get("detail"):
            entry["evidence"] = _clip(str(result["detail"]), _EVIDENCE_MAX)
        cleared.append(entry)
    new["blocked_by_cleared"] = list(step.get("blocked_by_cleared") or []) + cleared
    notice = {
        "id": _free_id(step, BLOCKERS_CLEARED_ID),
        "what": _clip(f"Open a PM session for {correlation_id}: what its next step waited for "
                      f"has cleared ({refs})", _WHAT_MAX),
        "level": "stops",
        "since": now,
    }
    new["needs_human"] = list(step.get("needs_human") or []) + [notice]
    return new


def watch_blockers(init: Initiative, dry_run: bool, run: blockers.Gh | None = None) -> bool:
    """Evaluate the registry's `next_step.blocked_by` and, once every entry has cleared, hand
    the step back to the PM (`handed_back_step`). Returns whether it did (or would, in
    dry-run).

    Safe by default: when any blocker cannot be evaluated (a `gh` failure, a bad ref), or the
    rewritten registry would not validate, the registry is left exactly as it was.
    """
    print("  external blockers:")
    path = init.registry_path
    if path is None or not path.is_file():
        print("    (no registry)")
        return False
    # next_step with the root history merged in, so a new id never repeats one already kept there
    step = history_view(parse_frontmatter(path))
    declared = step.get("blocked_by") or []
    if not declared:
        print("    (none declared)")
        return False
    results = blockers.evaluate(declared, run or blockers.gh)
    for r in results:
        detail = f" \u2014 {r['detail']}" if r["detail"] else ""
        print(f"    {blockers.describe(r)}: {r['status']}{detail}")
    if any(r["status"] == blockers.ERROR for r in results):
        print("    [warn] not every blocker could be evaluated; registry left unchanged")
        return False
    if any(r["status"] != blockers.CLEARED for r in results):
        return False
    new = handed_back_step(init.correlation_id, step, results, now=_now_utc_iso(), today=_today_iso())
    if dry_run:
        print("    [dry-run] would hand the next step to pm-agent and record the cleared blockers")
        return True
    try:
        write_next_step(path, new)
    except Exception as exc:  # noqa: BLE001 — restored by write_next_step; the pass goes on
        print(f"    [warn] next step not handed back, registry left unchanged: {exc}")
        return False
    _project_next_step_to_roadmap(init.correlation_id, new)
    print(f"    notice: every external blocker of {init.correlation_id} has cleared; next step "
          f"handed to pm-agent (needs_human `{new['needs_human'][-1]['id']}`)")
    return True


# --------------------------------------------------------------------------- #
# the pass
# --------------------------------------------------------------------------- #

def report_features(init: Initiative) -> None:
    """One line per feature: its state and where the state came from (#300)."""
    print(f"  {init.correlation_id}: {len(init.features)} features")
    for fid, f in sorted(init.features.items()):
        loc = f"{f.issue_repo}#{f.issue_number}" if f.issue_number else "(no issue)"
        deps = ",".join(f.depends_on) or "-"
        state = f.state_label or (f"{f.event_state} (event log)" if f.event_state else "?")
        print(f"    {fid} {state:16} deps={deps:12} {loc}")


ACTIVE_STATES = ("generating", "in_progress")
HOLD_DATE_ID = "hold-date"


def _registry_step(init: Initiative) -> dict:
    if init.registry_path is None or not init.registry_path.is_file():
        return {}
    step = parse_frontmatter(init.registry_path).get("next_step")
    return step if isinstance(step, dict) else {}


def check_hold_date(init: Initiative, dry_run: bool, today: str | None = None) -> bool:
    """A parked initiative whose `next_step.hold_until` has passed (#304): ask the person once
    whether to resume. Never unblocks: `blocked -> in_progress` is the human's transition."""
    path = init.registry_path
    if path is None or not path.is_file():
        return False
    fm = parse_frontmatter(path)
    raw = (fm.get("next_step") or {}).get("hold_until")
    if not raw:
        return False
    until = str(raw)
    if until > (today or _today_iso()):
        print(f"    hold until {until}")
        return False
    step = history_view(fm)
    if any(str(i.get("id", "")).startswith(HOLD_DATE_ID) for i in step.get("needs_human") or []
           if isinstance(i, dict)):
        print(f"    hold date {until} has passed; the person has been asked")
        return False
    new = dict(fm["next_step"])
    notice = {
        "id": _free_id(step, HOLD_DATE_ID),
        "what": _clip(f"The hold of {init.correlation_id} (until {until}) has passed: resume it "
                      f"(`specfuse pm transition --initiative {init.correlation_id} --to in_progress "
                      "--trigger hold_lifted`) or park it again with a new date", _WHAT_MAX),
        "level": "call",
        "since": _now_utc_iso(),
    }
    new["needs_human"] = list(new.get("needs_human") or []) + [notice]
    if dry_run:
        print(f"    [dry-run] hold date {until} has passed; would ask the person whether to resume")
        return True
    try:
        write_next_step(path, new)
    except Exception as exc:  # noqa: BLE001 — restored by write_next_step; the pass goes on
        print(f"    [warn] hold-date notice not written, registry left unchanged: {exc}")
        return False
    _project_next_step_to_roadmap(init.correlation_id, new)
    print(f"    notice: the hold date {until} has passed; asked the person whether to resume "
          f"(needs_human `{notice['id']}`)")
    return True


def recompute_and_dispatch(init: Initiative, backend: DispatchBackend, dry_run: bool,
                           version: str) -> None:
    # 1. Dependency recomputation (single-writer pending -> ready)
    print("  recompute:")
    for fid, feat in sorted(init.features.items()):
        if feat.state_label != "state:pending":
            continue
        # malformed-graph guard: every dep must exist
        missing = [d for d in feat.depends_on if d not in init.features]
        if missing:
            print(f"    ESCALATE {fid}: orphan depends_on {missing} (spec_level_blocker)")
            continue
        deps_done = all(is_done(init.features[d]) for d in feat.depends_on)
        if not deps_done:
            continue
        flip_state_label(init, feat, "state:ready", dry_run, version)
        trigger = "no_dep_creation" if not feat.depends_on else "deps_done"
        emit_event(init, event_skeleton(
            f"{init.correlation_id}/{fid}", "task_ready", "pm", version,
            {"issue": f"{feat.issue_repo}#{feat.issue_number}", "trigger": trigger},
        ), dry_run)

    # 2. Dispatch ready features, gated by autonomy.
    #    supervised -> hold for human "go" (architecture §3); auto/review -> dispatch.
    print("  dispatch:")
    any_ready = False
    for fid, feat in sorted(init.features.items()):
        if feat.state_label != "state:ready":
            continue
        any_ready = True
        level = feature_autonomy(init, feat)
        if level == "supervised":
            print(f"    [hold] {init.correlation_id}/{fid} is supervised — "
                  f"awaiting human go before dispatch (autonomy_requires_approval)")
            continue
        if feat.regen is not None:
            # A regeneration is done by whoever owns the generator hand-off, not by a loop.
            owner = feat.regen.get("owner") or "the PM"
            print(f"    [regen] {init.correlation_id}/{fid} is a regeneration, owned by the "
                  f"generator hand-off ({owner}); not handed to the component loop")
            continue
        backend.dispatch(init, feat, dry_run)
    if not any_ready:
        print("    (no features in state:ready)")


def run_pass(init: Initiative, backend: DispatchBackend, dry_run: bool) -> None:
    hydrate_from_github(init)
    hydrate_from_events(init)
    version = pm_version()

    # Report current state
    report_features(init)

    # 0. Label history: record state:* changes made elsewhere since the last pass (#155).
    print("  label history:")
    n = reconcile_label_history(init, version, dry_run)
    if not n:
        print("    (no unrecorded label changes)")

    # 0b. Regeneration entries (#228): is each regen branch green, is its pull request merged.
    evaluate_regens(init)

    # 0c. QA closure (#254): an all-pass qa_execution in review, when the operator opted in.
    if any(f.ftype == "qa_execution" and f.state_label == "state:in-review"
           for f in init.features.values()):
        print("  qa closure:")
        closed = qa_close.close_passed(init, read_event_log(init), paths.state_root(), dry_run,
                                       version, flip=flip_state_label, close_issue=close_issue,
                                       emit=emit_event, skeleton=event_skeleton)
        if not closed:
            print("    (none closed)")

    # 1-2. Recompute and dispatch, only while the initiative is moving (#304): a parked
    #      (`blocked`) or not yet approved initiative gets no pending -> ready and no dispatch.
    cur = current_initiative_state(init)
    if cur in ACTIVE_STATES:
        recompute_and_dispatch(init, backend, dry_run, version)
    else:
        step = _registry_step(init)
        why = f" — blocking on: {step['blocking_on']}" if step.get("blocking_on") else ""
        print(f"  held: initiative is {cur}; no dependency recomputation and no dispatch{why}")
        if cur == "blocked":
            check_hold_date(init, dry_run)

    # 3. Initiative-level state progression (PM-owned; architecture §6.3).
    progress_initiative(init, dry_run, version)

    # 4. External blockers (#206): hand the step back to the PM once every one has cleared.
    watch_blockers(init, dry_run)

    # 5. Generated feature-states table (#156): only in registries that carry the markers.
    refresh_feature_table(init, dry_run)


def decisions_under_review(init: Initiative) -> int:
    """Decisions of this initiative with an open review (#164); 0 when it keeps no log."""
    from specfuse.orchestrator import decisions

    summary = decisions.summary(paths.state_root(), init.correlation_id)
    return summary["under_review"] if summary else 0


def assurance_owed(init: Initiative) -> list[dict]:
    """Owed assurance items not met or waived, with this pass's view of which features are done."""
    from specfuse.orchestrator import assurance

    if init.registry_path is None or not init.registry_path.is_file():
        return []
    fm = parse_frontmatter(init.registry_path)
    if not fm.get("assurance"):
        return []
    policy, _ = assurance.load_policy(paths.state_root())
    done = {fid for fid, f in init.features.items() if is_done(f)}
    return assurance.unmet(fm, policy, done)


def needs_human_open(init: Initiative) -> list[dict]:
    """The `next_step.needs_human` items still owed by a person (#297); answered ones have moved
    out of the list. `next_step` is removed at `done`, so closing over one would drop it."""
    if init.registry_path is None or not init.registry_path.is_file():
        return []
    step = parse_frontmatter(init.registry_path).get("next_step")
    if not isinstance(step, dict):
        return []
    return [i for i in step.get("needs_human") or [] if isinstance(i, dict)]


def qa_inbox_open(init: Initiative) -> list[dict]:
    """The initiative's QA inbox artifacts with no disposition (#302)."""
    from specfuse.orchestrator import qa_inbox

    if init.registry_path is None:
        return []
    return qa_inbox.open_items(init.registry_path.parent.parent, init.correlation_id,
                               set(init.features))


def progress_initiative(init: Initiative, dry_run: bool, version: str) -> None:
    print("  initiative:")
    cur = current_initiative_state(init)
    if cur != init.state:
        print(f"    WARN registry/log drift: frontmatter state={init.state!r} but "
              f"event log last feature_state_changed.to_state={cur!r}; trusting the log. "
              f"Reconcile the registry frontmatter (not auto-rewritten — may be intentional).")
    has_issues = any(f.issue_number for f in init.features.values())
    all_done = bool(init.features) and all(is_drained(f) for f in init.features.values())
    none_delivered = all_done and not any(is_done(f) for f in init.features.values())
    if cur == "generating" and has_issues:
        # issues are open across component repos => first round dispatched
        transition_initiative(init, "generating", "in_progress",
                              "first_round_issues_opened", dry_run, version)
    elif cur == "in_progress" and none_delivered:
        print("    every feature is abandoned — nothing was delivered; abandoning the initiative "
              "is the human's call (`specfuse pm transition --to abandoned`), not a close")
    elif cur == "in_progress" and all_done and (owed_by_person := needs_human_open(init)):
        # A person still owes an answer; closing would remove next_step and drop it (#297).
        print(f"    every feature is drained, but {len(owed_by_person)} item(s) owed by a person "
              "are open — initiative stays in_progress until each is answered "
              "(`specfuse pm answer`): " + "; ".join(str(i.get("what", "")) for i in owed_by_person))
    elif cur == "in_progress" and all_done and (unrouted := qa_inbox_open(init)):
        # A regression or an authoring-time finding nobody routed: closing would lose it (#302).
        from specfuse.orchestrator import qa_inbox

        print(f"    every feature is drained, but {len(unrouted)} QA inbox artifact(s) have no "
              "disposition — initiative stays in_progress until each becomes a fix feature or "
              "the person defers or rejects it (`specfuse pm inbox`): " + qa_inbox.describe(unrouted))
    elif cur == "in_progress" and all_done and (held := decisions_under_review(init)):
        # The human questioned a decision and is owed an answer before the initiative closes.
        print(f"    every feature is done, but {held} decision(s) are under review — "
              f"initiative stays in_progress until each review is answered (#164)")
    elif cur == "in_progress" and all_done and (owed := assurance_owed(init)):
        # Every feature is done, but the initiative owes a deliverable nothing has met (#274).
        print("    every feature is done, but the initiative still owes "
              + ", ".join(f"{r['item']} ({r['status']})" for r in owed)
              + " — stays in_progress until each is delivered or waived (docs/assurance.md)")
    elif cur == "in_progress" and all_done:
        transition_initiative(init, "in_progress", "done",
                              "all_features_done", dry_run, version)
    else:
        drained = [f for f in init.features.values() if is_drained(f)]
        from_log = sum(1 for f in drained if f.state_label is None and f.event_state)
        print(f"    state={cur}; {len(drained)}/{len(init.features)} features done or abandoned"
              + (f" ({from_log} from the event log)" if from_log else "") + " — no transition")


def refresh_feature_table(init: Initiative, dry_run: bool) -> None:
    """Regenerate the registry's marked feature-states table from the event log and the
    labels this pass read from GitHub. Never kept by hand; a registry opts in with markers."""
    from specfuse.orchestrator import status  # status imports nothing from the poller at load

    if init.registry_path is None:
        return
    live = {fid: {"state": f.state_label,
                  "issue": f"{f.issue_repo}#{f.issue_number}" if f.issue_number else None}
            for fid, f in init.features.items()}
    if status.update_feature_table(init.registry_path, paths.state_root(), live=live, dry_run=dry_run):
        print(f"    {'[dry-run] would regenerate' if dry_run else 'regenerated'} "
              f"feature-states table in {init.registry_path.name}")


def report_to_herdr(registry: Path, init: Initiative | None, reporter: herdr.Reporter | None,
                    dry_run: bool) -> herdr.Reporter | None:
    """Show the initiative's state in Herdr after a pass of `--interval` (#175). Uses the
    labels the pass just read from GitHub when it completed. A view only: never raises."""
    try:
        if reporter is None:
            reporter = herdr.Reporter(parse_frontmatter(registry)["correlation_id"],
                                      active=not dry_run)
        labels = ({fid: f.state_label for fid, f in init.features.items() if f.state_label}
                  if init is not None else None)
        reporter.report(herdr.initiative_state(registry, paths.state_root(), labels=labels))
    except Exception:  # noqa: BLE001 — reporting never fails a pass
        return reporter
    return reporter


def find_default_registry() -> Path:
    candidates = ids.registry_paths(paths.state_root() / "features")
    if not candidates:
        sys.stderr.write("error: no features/INIT-*.md registry found; pass --feature\n")
        sys.exit(2)
    return candidates[-1]


def main() -> int:
    ap = argparse.ArgumentParser(description="Orchestrator poller (coordination MVP)")
    ap.add_argument("--feature", help="path to an initiative registry .md (default: newest INIT-*.md)")
    ap.add_argument("--dry-run", action="store_true", help="no label writes, no events, no dispatch")
    ap.add_argument("--interval", type=int, default=0, help="loop every N seconds (default: one pass)")
    ap.add_argument("--backend", choices=["loop", "stub"], default="loop",
                    help="dispatch backend: loop = adopt impl features into the component-loop (default); stub = log intent only")
    ap.add_argument("--repos-root", default=None,
                    help="dir holding component-repo checkouts (default: the orchestrator repo's parent)")
    args = ap.parse_args()
    self_provision_if_stale(paths.state_root())
    if args.repos_root is None:
        args.repos_root = str(paths.state_root().parent)

    registry = Path(args.feature) if args.feature else find_default_registry()
    if not registry.is_file():
        sys.stderr.write(f"error: registry not found: {registry}\n")
        return 2

    backend: DispatchBackend = (LoopDispatch(Path(args.repos_root)) if args.backend == "loop"
                                else StubDispatch())

    def one() -> Initiative:
        init = load_initiative(registry)
        print(f"poller pass @ {dt.datetime.now(dt.timezone.utc).isoformat()} "
              f"({registry.name}){' [dry-run]' if args.dry_run else ''}")
        run_pass(init, backend, args.dry_run)
        return init

    if args.interval > 0:
        print(f"polling {registry.name} every {args.interval}s — Ctrl-C to stop")
        reporter: herdr.Reporter | None = None
        while True:
            init = None
            try:
                init = one()
            except Exception as e:  # noqa: BLE001 — driver keeps polling on transient errors
                sys.stderr.write(f"pass error: {e}\n")
            reporter = report_to_herdr(registry, init, reporter, args.dry_run)
            time.sleep(args.interval)
    else:
        one()
    return 0


if __name__ == "__main__":
    sys.exit(main())
