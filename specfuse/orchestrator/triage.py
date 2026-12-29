#
# Copyright 2026 Specfuse contributors.
#
"""`specfuse pm triage`: route each work unit its agent reported blocked (#252, #256).

A loop unit whose agent reports itself blocked carries only prose saying why
(`human_escalation`, `reason: agent_reported_blocked`). Triage runs the PM's
`blocked-unit-triage` skill on it in a fresh session, which classifies the block (`plan`,
`spec`, `generator`, `environment`, `code`, `other`) and, for some classes, proposes what to
do. This module then acts, and every action ends at a person's yes or no:

- **`plan`, with an amendment** (the unit contradicts the code, another unit or the deployed
  configuration): the diff is kept in `.specfuse-run/triage/<id>.patch` and a `needs_human`
  item asks the human to approve it. On an answer that starts with yes, the diff is applied
  to the unit's file, the unit is re-armed citing the answer (`<INIT>#needs_human/<id>`, its
  text as the re-arm reason, as the loop's lint requires) and the change is committed. Any
  other answer declines it; the unit stays blocked.
- **`spec` or `generator`**: a spec issue is filed on the specs repo
  (`raise_spec_issue`, the triggering unit named), which the specs agent triages
  (`spec_issue_dispatcher`, run by the supervisor). Once the issue is closed, a `needs_human`
  item asks whether to re-arm the unit (a regeneration may be needed first, #228); yes
  re-arms it.
- **anything else**: nothing is done; the block stays the human's, as the supervisor reports.

A unit is triaged once per escalation (the record under `.specfuse-run/triage/` names the
escalation's timestamp). The skill only classifies and proposes; it edits nothing.

Usage:
    specfuse pm triage [--initiative ID] [--dry-run] [--repos-root PATH] [--state-root PATH]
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

from specfuse.orchestrator import (
    answer,
    feature_commit,
    handoff,
    limits,
    paths,
    poller,
    rearm,
    regen,
    resources,
)

DIR = resources.RUN_DIR / "triage"
CLASSES = ("plan", "spec", "generator", "environment", "code", "other")
SKILL = ("skills", "pm", "blocked-unit-triage", "SKILL.md")
_YES = re.compile(r"^\s*(yes|y|approved?|go( ahead)?|ok(ay)?)\b", re.IGNORECASE)
SESSION_TIMEOUT = 1800


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_events(path: Path) -> list[dict]:
    out = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                out.append(event)
    return out


# --------------------------------------------------------------------------- #
# finding the blocked units
# --------------------------------------------------------------------------- #


def blocked_units(state_root: Path, repos_root: Path, initiative: str) -> list[dict]:
    """The units of *initiative* blocked on their agent's report:
    `[{feature, fid, wu_id, wu_file, feature_dir, worktree, escalation}]`."""
    out = []
    log = limits._events(state_root, initiative)
    for entry in limits._graph(state_root, initiative):
        if not isinstance(entry, dict) or not entry.get("id") or regen.is_regen(entry) \
                or str(entry.get("type", "")).startswith("qa_"):
            continue
        fdir = limits._loop_dir(log, repos_root, entry.get("assigned_repo", ""), initiative, entry["id"])
        if fdir is None:
            continue
        events = _read_events(fdir / "events.jsonl")
        for wu_file in sorted(fdir.glob("WU-*.md")):
            fm, _text = rearm._frontmatter(wu_file)
            wu_id = str(fm.get("id") or "")
            if fm.get("status") != "blocked_human" or not wu_id:
                continue
            escalation = None
            for event in events:
                if event.get("event_type") == "human_escalation" and event.get("correlation_id") == wu_id:
                    escalation = event
            if escalation is None or (escalation.get("payload") or {}).get("reason") != "agent_reported_blocked":
                continue
            out.append({"feature": f"{initiative}/{entry['id']}", "fid": entry["id"], "wu_id": wu_id,
                        "wu_file": wu_file, "feature_dir": fdir, "worktree": fdir.parents[2],
                        "escalation": escalation})
    return out


# --------------------------------------------------------------------------- #
# records
# --------------------------------------------------------------------------- #


def _record_path(state_root: Path, wu_id: str) -> Path:
    return state_root / DIR / (wu_id.replace("/", "-") + ".json")


def read_record(state_root: Path, wu_id: str) -> dict | None:
    try:
        return json.loads(_record_path(state_root, wu_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_record(state_root: Path, record: dict) -> None:
    resources.ensure_run_root(state_root)
    path = _record_path(state_root, record["wu_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def all_records(state_root: Path, initiative: str) -> list[dict]:
    folder = state_root / DIR
    out = []
    for path in sorted(folder.glob(f"{initiative}-*.json")) if folder.is_dir() else []:
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            continue
    return out


# --------------------------------------------------------------------------- #
# classifying: the skill, in a fresh session
# --------------------------------------------------------------------------- #


def _valid(result) -> dict | None:
    if not isinstance(result, dict) or result.get("class") not in CLASSES:
        return None
    out = {"class": result["class"], "why": str(result.get("why") or "").strip(),
           "evidence": [str(e) for e in result.get("evidence") or [] if e]}
    amendment = result.get("amendment")
    if result["class"] == "plan" and isinstance(amendment, dict) and str(amendment.get("patch") or "").strip():
        out["amendment"] = {"summary": str(amendment.get("summary") or "").strip(),
                            "patch": str(amendment["patch"])}
    issue = result.get("spec_issue")
    if result["class"] in ("spec", "generator") and isinstance(issue, dict) and issue.get("observation"):
        out["spec_issue"] = {"observation": str(issue["observation"]).strip(),
                             "locations": [str(x) for x in issue.get("locations") or []],
                             "suggested_resolution": str(issue.get("suggested_resolution") or "").strip()}
    return out


def classify(unit: dict, *, run=subprocess.run) -> dict:
    """Run the `blocked-unit-triage` skill on *unit*; its validated result, or `other`."""
    with tempfile.TemporaryDirectory() as tmp:
        result_path = Path(tmp) / "triage.json"
        message = (unit["escalation"].get("payload") or {}).get("message") or ""
        prompt = (
            f"You are the PM agent. Follow the skill at {paths.substrate(*SKILL)} exactly. "
            f"Triage the blocked work unit {unit['wu_id']}: its file is {unit['wu_file']}, its "
            f"feature folder {unit['feature_dir']}, the worktree it runs in {unit['worktree']} "
            f"(read the code there; edit nothing). The loop recorded this escalation:\n\n"
            f"{message[:6000]}\n\nWrite the result JSON to {result_path} and nothing else."
        )
        try:
            run(["claude", "-p", prompt], cwd=str(unit["worktree"]), timeout=SESSION_TIMEOUT)
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, subprocess.SubprocessError):
            result = None
    return _valid(result) or {"class": "other", "why": "the triage session gave no valid result",
                              "evidence": []}


# --------------------------------------------------------------------------- #
# acting
# --------------------------------------------------------------------------- #


def _registry(state_root: Path, initiative: str) -> Path:
    return state_root / "features" / f"{initiative}.md"


def ask(state_root: Path, initiative: str, base: str, what: str) -> str:
    """Add a `needs_human` item to the registry's next_step; returns its id."""
    path = _registry(state_root, initiative)
    fm = poller.parse_frontmatter(path)
    step = dict(fm.get("next_step") or {})
    item_id = poller._free_id(poller.history_view(fm), base)  # answered ids count too
    step["needs_human"] = list(step.get("needs_human") or []) + [{
        "id": item_id, "what": what[:600], "level": "stops", "since": _now(),
        "do": f"specfuse pm answer --initiative {initiative} --id {item_id} --via chat "
              f"--text 'yes' (or 'no: <why>')",
    }]
    poller.write_next_step(path, step)
    return item_id


def patch_targets(patch: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(r"^\+\+\+ (?:b/)?(.+)$", patch, re.MULTILINE)
            if m.group(1).strip() != "/dev/null"]


def check_patch(unit: dict, patch: str) -> str | None:
    """Why the amendment cannot be proposed, or None: it must change only the unit's file and
    apply cleanly."""
    rel = unit["wu_file"].resolve().relative_to(unit["worktree"].resolve()).as_posix()
    targets = patch_targets(patch)
    if targets != [rel]:
        return f"the diff must change only {rel} (it changes {', '.join(targets) or 'nothing'})"
    with tempfile.NamedTemporaryFile("w", suffix=".patch", delete=False) as fh:
        fh.write(patch if patch.endswith("\n") else patch + "\n")
    proc = subprocess.run(["git", "-C", str(unit["worktree"]), "apply", "--check", fh.name],
                          capture_output=True, text=True)
    Path(fh.name).unlink(missing_ok=True)
    return None if proc.returncode == 0 else f"the diff does not apply: {proc.stderr.strip()[:200]}"


def file_spec_issue(state_root: Path, unit: dict, issue: dict, cls: str, dry_run: bool) -> str | None:
    """File the spec issue; its URL, or None (the reason printed)."""
    specs = handoff.load_contract(state_root).specs_repo
    if not specs:
        print(f"    [yours] {unit['wu_id']}: a {cls} gap, but project/specs-handoff-contract.md "
              f"names no specs repo to file it on")
        return None
    body = "\n".join([
        "## Observation", "", issue["observation"], "", "## Location", "",
        *[f"- {loc}" for loc in issue["locations"] or ["(not given)"]], "",
        "## Triggering task", "", f"- Correlation ID: {unit['wu_id']}", "",
        "## Suggested resolution", "", issue["suggested_resolution"] or "(none given)", "",
        f"Filed by `specfuse pm triage` ({cls} gap).", ""])
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as fh:
        fh.write(body)
    cmd = [sys.executable, "-m", "specfuse.orchestrator.raise_spec_issue", "--file", fh.name,
           "--specs-repo", specs, "--source", "pm"]
    if dry_run:
        cmd.append("--dry-run")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    Path(fh.name).unlink(missing_ok=True)
    found = re.search(r"https://github\.com/\S+/issues/\d+", proc.stdout or "")
    if proc.returncode != 0 or not found:
        print(f"    [yours] {unit['wu_id']}: the spec issue could not be filed: "
              f"{(proc.stderr or proc.stdout).strip()[:200]}")
        return None
    return found.group(0)


def route(state_root: Path, unit: dict, result: dict, dry_run: bool) -> dict:
    """Act on one classified unit; returns its record."""
    initiative = unit["feature"].split("/")[0]
    tnn = unit["wu_id"].rsplit("/", 1)[-1]
    record = {"wu_id": unit["wu_id"], "feature": unit["feature"], "class": result["class"],
              "why": result["why"], "evidence": result["evidence"],
              "escalation_ts": unit["escalation"].get("timestamp"), "at": _now(), "status": "left"}
    if result["class"] == "plan" and "amendment" in result:
        problem = check_patch(unit, result["amendment"]["patch"])
        if problem:
            print(f"    [yours] {unit['wu_id']}: the proposed amendment was set aside: {problem}")
            record["status"] = "left"
            record["set_aside"] = problem
        elif not dry_run:
            item = ask(state_root, initiative, f"amend-{unit['fid']}-{tnn}".lower(),
                       f"{unit['wu_id']} is blocked: {result['why']} Proposed amendment: "
                       f"{result['amendment']['summary']} Approve it?")
            patch_file = state_root / DIR / f"{item}.patch"
            patch_file.parent.mkdir(parents=True, exist_ok=True)
            patch_file.write_text(result["amendment"]["patch"], encoding="utf-8")
            record |= {"status": "proposed", "route": "amendment", "needs_human": item,
                       "patch": str(patch_file.relative_to(state_root))}
            print(f"    [asked] {unit['wu_id']}: amendment proposed ({item}); the diff is in "
                  f"{record['patch']}")
    elif result["class"] in ("spec", "generator") and "spec_issue" in result:
        url = file_spec_issue(state_root, unit, result["spec_issue"], result["class"], dry_run)
        if url:
            record |= {"status": "filed", "route": "spec_issue", "spec_issue": url}
            print(f"    [filed] {unit['wu_id']}: {result['class']} gap filed as {url}")
    else:
        print(f"    [yours] {unit['wu_id']}: {result['class']} — {result['why'][:200]}")
    return record


def _answer(state_root: Path, initiative: str, item: str) -> str | None:
    view = answer.resolve(state_root, answer.reference(initiative, item))
    return (view.get("answer") or {}).get("text") if view else None


def _rearm_with(state_root: Path, initiative: str, unit_file: Path, item: str, text: str,
                message: str) -> bool:
    ref = answer.reference(initiative, item)
    rearm.rearm_unit(unit_file, ref, None, dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                     reason=text)
    return feature_commit.commit_folder(unit_file.parent, message)


def follow_up(state_root: Path, repos_root: Path, initiative: str, dry_run: bool) -> None:
    """Act on what the human answered and on spec issues that closed."""
    units = {u["wu_id"]: u for u in _all_units(state_root, repos_root, initiative)}
    for record in all_records(state_root, initiative):
        unit = units.get(record["wu_id"])
        if record.get("status") == "proposed" and record.get("route") in ("amendment", "rearm"):
            text = _answer(state_root, initiative, record["needs_human"])
            if text is None or unit is None:
                continue
            if not _YES.match(text):
                record["status"] = "declined"
                print(f"    [declined] {record['wu_id']}: {text[:120]}")
            elif not dry_run:
                if record["route"] == "amendment":
                    patch = state_root / record["patch"]
                    proc = subprocess.run(["git", "-C", str(unit["worktree"]), "apply", str(patch)],
                                          capture_output=True, text=True)
                    if proc.returncode != 0:
                        print(f"    [yours] {record['wu_id']}: the approved diff no longer applies: "
                              f"{proc.stderr.strip()[:200]}")
                        continue
                what = "amend and re-arm" if record["route"] == "amendment" else "re-arm"
                if _rearm_with(state_root, initiative, unit["wu_file"], record["needs_human"], text,
                               f"chore({record['wu_id']}): {what} ({record['needs_human']})"):
                    record["status"] = "applied"
                    print(f"    [applied] {record['wu_id']}: {what}, citing "
                          f"{answer.reference(initiative, record['needs_human'])}")
            write_record(state_root, record)
        elif record.get("status") == "filed" and record.get("spec_issue") and not dry_run:
            proc = subprocess.run(["gh", "issue", "view", record["spec_issue"], "--json", "state",
                                   "-q", ".state"], capture_output=True, text=True)
            if proc.stdout.strip() != "CLOSED":
                continue
            item = ask(state_root, initiative, f"rearm-{record['feature'].split('/')[1]}-"
                                               f"{record['wu_id'].rsplit('/', 1)[-1]}".lower(),
                       f"The spec issue for {record['wu_id']} is closed ({record['spec_issue']}). "
                       f"Re-arm the unit? If generated code changed, its regeneration (#228) "
                       f"must be merged first.")
            record |= {"status": "proposed", "route": "rearm", "needs_human": item}
            write_record(state_root, record)
            print(f"    [asked] {record['wu_id']}: spec issue closed; re-arm asked ({item})")


def _all_units(state_root: Path, repos_root: Path, initiative: str) -> list[dict]:
    """Every unit with a triage record, blocked or not, located like `blocked_units`."""
    log = limits._events(state_root, initiative)
    out = []
    for entry in limits._graph(state_root, initiative):
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        fdir = limits._loop_dir(log, repos_root, entry.get("assigned_repo", ""), initiative, entry["id"])
        for wu_file in sorted(fdir.glob("WU-*.md")) if fdir else []:
            fm, _text = rearm._frontmatter(wu_file)
            if fm.get("id"):
                out.append({"wu_id": str(fm["id"]), "wu_file": wu_file, "feature_dir": fdir,
                            "worktree": fdir.parents[2]})
    return out


def run_initiative(state_root: Path, repos_root: Path, initiative: str, *, dry_run: bool = False,
                   classify_fn=classify) -> list[dict]:
    """Triage the initiative's newly blocked units and follow up on earlier ones."""
    follow_up(state_root, repos_root, initiative, dry_run)
    routed = []
    for unit in blocked_units(state_root, repos_root, initiative):
        seen = read_record(state_root, unit["wu_id"])
        if seen and seen.get("escalation_ts") == unit["escalation"].get("timestamp"):
            continue
        if dry_run:
            print(f"    [dry] would triage {unit['wu_id']}")
            continue
        record = route(state_root, unit, classify_fn(unit), dry_run)
        write_record(state_root, record)
        routed.append(record)
    return routed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="specfuse pm triage",
                                 description="Classify and route each work unit its agent reported "
                                             "blocked; act on approved amendments (#252, #256).")
    ap.add_argument("--initiative")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--repos-root", default=None)
    ap.add_argument("--state-root", default=None)
    args = ap.parse_args(argv)
    state_root = paths.state_root(args.state_root) if args.state_root else paths.state_root()
    repos_root = Path(args.repos_root) if args.repos_root else state_root.parent
    folder = state_root / "features"
    inits = [args.initiative] if args.initiative else \
        sorted(p.stem for p in folder.glob("INIT-*.md")) if folder.is_dir() else []
    for initiative in inits:
        print(f"triage: {initiative}")
        run_initiative(state_root, repos_root, initiative, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
