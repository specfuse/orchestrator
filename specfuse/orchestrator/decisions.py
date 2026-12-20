# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""Initiative decision log: `specfuse pm decisions check | next-id | render | init` (#164).

Each decision is one JSON file, `features/<INIT>-decisions/D-NNN.json`, validated by
`shared/schemas/decision.schema.json`. This module adds the rules one file cannot express:
the id matches the file name, option keys are unique and `recommended` / `chosen` name one,
supersede links resolve both ways, and a decision is `under-review` exactly when one of its
reviews is open. `render` writes the page (decisions_page.py) to a temp file or `--out`,
never into the state repo. `init` starts a log and ensures the `decision-review` label.
Format and process: docs/decision-log.md.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from specfuse.orchestrator import paths

SCHEMA_FILE = "decision.schema.json"
_DIR = re.compile(r"^(INIT-\d{4}-\d{4})-decisions$")
_FILE = re.compile(r"^D-(\d{3,})\.json$")


def decision_dir(state_root: Path, initiative: str) -> Path:
    return state_root / "features" / f"{initiative}-decisions"


def decision_dirs(state_root: Path) -> dict[str, Path]:
    """Initiative id -> its decisions folder, for every `features/<INIT>-decisions/`."""
    feats = state_root / "features"
    if not feats.is_dir():
        return {}
    found = {}
    for d in sorted(feats.iterdir()):
        m = _DIR.match(d.name)
        if m and d.is_dir():
            found[m.group(1)] = d
    return found


def _validator() -> Draft202012Validator:
    schema = json.loads(paths.substrate("schemas", SCHEMA_FILE).read_text())
    return Draft202012Validator(schema, format_checker=FormatChecker())


def load(folder: Path) -> tuple[dict[str, dict], set[str], list[dict]]:
    """Read every decision file in `folder`.

    Returns (id -> schema-valid decision, ids of every decision file present, findings).
    """
    findings: list[dict] = []
    decisions: dict[str, dict] = {}
    present: set[str] = set()
    validator = _validator()
    for path in sorted(folder.iterdir()):
        if path.name.startswith("."):
            continue
        m = _FILE.match(path.name)
        if not m or not path.is_file():
            findings.append(_finding(path, "not a decision file (expected D-NNN.json)"))
            continue
        present.add(path.stem)
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            findings.append(_finding(path, f"not valid JSON: {exc}"))
            continue
        errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
        for err in errors:
            where = "/".join(str(p) for p in err.absolute_path) or "(top level)"
            findings.append(_finding(path, f"{where}: {err.message}"))
        if not isinstance(data, dict):
            continue
        if data.get("id") != path.stem:
            findings.append(_finding(path, f"id {data.get('id')!r} does not match the file name"))
        if not errors:
            decisions[path.stem] = data
    return decisions, present, findings


def _finding(path: Path, message: str) -> dict:
    return {"file": path.as_posix(), "message": message}


def cross_check(decisions: dict[str, dict], folder: Path, present: set[str] | None = None) -> list[dict]:
    """The rules that span fields or files, on schema-valid decisions. A link to a file that is
    present but failed the schema is not reported again: its own findings say what is wrong."""
    findings: list[dict] = []
    present = set(decisions) if present is None else present
    for did, d in decisions.items():
        path = folder / f"{did}.json"
        keys = [o["key"] for o in d["options"]]
        dupes = sorted({k for k in keys if keys.count(k) > 1})
        if dupes:
            findings.append(_finding(path, f"option keys repeat: {', '.join(dupes)}"))
        for field in ("recommended", "chosen"):
            if d[field] not in keys:
                findings.append(_finding(path, f"{field} {d[field]!r} is not an option key ({', '.join(keys)})"))
        sup = d.get("supersedes")
        if sup:
            other = decisions.get(sup)
            if sup not in present:
                findings.append(_finding(path, f"supersedes {sup}, which is not in this log"))
            elif other is not None and other.get("superseded_by") != did:
                findings.append(_finding(path, f"supersedes {sup}, but {sup} is not superseded_by {did}"))
        by = d.get("superseded_by")
        if by:
            other = decisions.get(by)
            if by not in present:
                findings.append(_finding(path, f"superseded_by {by}, which is not in this log"))
            elif other is not None and other.get("supersedes") != did:
                findings.append(_finding(path, f"superseded_by {by}, but {by} does not supersede {did}"))
        open_reviews = [r for r in d.get("reviews", []) if r["outcome"] == "open"]
        if open_reviews and d["status"] != "under-review":
            findings.append(_finding(path, f"has an open review but status is {d['status']!r}, not 'under-review'"))
        if d["status"] == "under-review" and not open_reviews:
            findings.append(_finding(path, "status is 'under-review' but no review is open"))
    return findings


def check(state_root: Path, initiative: str | None = None) -> tuple[int, list[dict]]:
    """Check one initiative's log, or every log. Returns (decisions checked, findings)."""
    dirs = decision_dirs(state_root)
    if initiative:
        dirs = {initiative: decision_dir(state_root, initiative)} if initiative in dirs else {}
    count, findings = 0, []
    for init, folder in dirs.items():
        if not (state_root / "features" / f"{init}.md").is_file():
            findings.append(_finding(folder, f"no registry features/{init}.md for this log"))
        decisions, present, found = load(folder)
        findings += found + cross_check(decisions, folder, present)
        count += len(decisions) + len({f["file"] for f in found})
    root = state_root.as_posix().rstrip("/") + "/"
    for f in findings:
        if f["file"].startswith(root):
            f["file"] = f["file"][len(root):]
    return count, findings


def summary(state_root: Path, initiative: str) -> dict | None:
    """Counts for `specfuse pm status --json`; None when the initiative has no log.

    *current* excludes superseded decisions; *agent_taken*, *low_confidence* and
    *under_review* count current ones; *invalid* counts files that fail the check.
    """
    folder = decision_dir(state_root, initiative)
    if not folder.is_dir():
        return None
    valid, present, findings = load(folder)
    findings += cross_check(valid, folder, present)
    invalid = {Path(f["file"]).stem for f in findings} & present
    current = [d for did, d in valid.items() if did not in invalid and d["status"] != "superseded"]
    return {
        "log": folder.relative_to(state_root).as_posix(),
        "total": len(present),
        "current": len(current),
        "agent_taken": sum(d["basis"] != "human-answer" for d in current),
        "low_confidence": sum(d.get("confidence") == "low" and d["basis"] != "human-answer" for d in current),
        "under_review": sum(d["status"] == "under-review" for d in current),
        "invalid": len(invalid),
    }


_REMOTE = re.compile(r"github\.com[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


def review_repo(state_root: Path) -> str | None:
    """The orchestration repo's GitHub slug, from its `origin` remote (local git, no network)."""
    try:
        url = subprocess.run(["git", "-C", str(state_root), "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    m = _REMOTE.search(url)
    return f"{m.group(1)}/{m.group(2)}" if m else None


def render(state_root: Path, initiative: str, review: str | None = None) -> str:
    """The decision page for one initiative. Decisions that fail the check are left out and
    counted in a banner, so one bad file never hides the rest."""
    from specfuse.orchestrator import decisions_page, status

    folder = decision_dir(state_root, initiative)
    valid, present, findings = load(folder)
    findings += cross_check(valid, folder, present)
    bad = {Path(f["file"]).stem for f in findings} & present
    shown = [valid[k] for k in sorted(valid, key=_order) if k not in bad]
    registry = state_root / "features" / f"{initiative}.md"
    title = None
    if registry.is_file():
        _, body = status.read_registry(registry)
        title = status._title(body)
    return decisions_page.render_page(initiative, title, shown,
                                      review_repo=review or review_repo(state_root),
                                      invalid=len(bad))


REVIEW_LABEL = {
    "name": "decision-review",
    "color": "C5DEF5",
    "description": "A question or change request about a logged decision (docs/decision-log.md)",
}


def init_log(state_root: Path, initiative: str, *, label: bool = True,
             review: str | None = None) -> int:
    """Start an initiative's log: the folder (kept by a .gitkeep while empty) and, unless
    `label` is False, the `decision-review` label on the orchestration repo. Idempotent."""
    folder = decision_dir(state_root, initiative)
    folder.mkdir(parents=True, exist_ok=True)
    if not any(_FILE.match(f.name) for f in folder.iterdir()):
        (folder / ".gitkeep").touch()
    print(f"decision log: {folder.relative_to(state_root).as_posix()}/")
    if not label:
        return 0
    slug = review or review_repo(state_root)
    if not slug:
        print(f"label {REVIEW_LABEL['name']} skipped: no GitHub origin remote; "
              f"pass --review-repo OWNER/REPO or create it by hand")
        return 0
    try:
        r = subprocess.run(["gh", "label", "create", REVIEW_LABEL["name"], "--repo", slug,
                            "--color", REVIEW_LABEL["color"],
                            "--description", REVIEW_LABEL["description"], "--force"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"error: label {REVIEW_LABEL['name']} not ensured on {slug}: {exc}\n")
        return 1
    if r.returncode != 0:
        sys.stderr.write(f"error: label {REVIEW_LABEL['name']} not ensured on {slug}: {r.stderr.strip()}\n")
        return 1
    print(f"label {REVIEW_LABEL['name']} ensured on {slug}")
    return 0


def _order(did: str) -> int:
    return int(did.split("-", 1)[1])


def next_id(folder: Path) -> str:
    """The next unused id: one past the highest D-NNN.json in the folder."""
    numbers = [int(m.group(1)) for p in (folder.iterdir() if folder.is_dir() else [])
               if (m := _FILE.match(p.name))]
    return f"D-{(max(numbers, default=0) + 1):03d}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm decisions",
        description="Initiative decision logs (features/<INIT>-decisions/D-NNN.json). Only init writes to the state repo.",
    )
    sub = ap.add_subparsers(dest="command", required=True)
    chk = sub.add_parser("check", help="validate every decision against the schema and the cross-file rules")
    chk.add_argument("--initiative", metavar="ID", help="only this initiative (INIT-YYYY-NNNN)")
    chk.add_argument("--json", action="store_true", help="print the findings as JSON")
    nxt = sub.add_parser("next-id", help="print the next unused decision id for an initiative")
    nxt.add_argument("--initiative", metavar="ID", required=True)
    ren = sub.add_parser("render", help="write the initiative's decision page (self-contained HTML)")
    ren.add_argument("--initiative", metavar="ID", required=True)
    ren.add_argument("--out", metavar="PATH",
                     help="where to write it; '-' for stdout (default: a file in the temp directory)")
    ren.add_argument("--review-repo", metavar="OWNER/REPO",
                     help="where decision-review issues go (default: the state root's origin remote)")
    ini = sub.add_parser("init", help="start an initiative's log and ensure the decision-review label")
    ini.add_argument("--initiative", metavar="ID", required=True)
    ini.add_argument("--no-label", action="store_true", help="only create the folder (no GitHub call)")
    ini.add_argument("--review-repo", metavar="OWNER/REPO",
                     help="where the label goes (default: the state root's origin remote)")
    for p in (chk, nxt, ren, ini):
        p.add_argument("--state-root", metavar="PATH", help="orchestration repo (default: discovered)")
    args = ap.parse_args(argv)
    try:
        state_root = paths.state_root(args.state_root)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if args.initiative and not re.fullmatch(r"INIT-\d{4}-\d{4}", args.initiative):
        sys.stderr.write(f"error: {args.initiative!r} is not an initiative id (INIT-YYYY-NNNN)\n")
        return 2
    if args.command == "init":
        if not (state_root / "features" / f"{args.initiative}.md").is_file():
            sys.stderr.write(f"error: no registry features/{args.initiative}.md\n")
            return 2
        return init_log(state_root, args.initiative, label=not args.no_label, review=args.review_repo)
    if args.command == "next-id":
        print(next_id(decision_dir(state_root, args.initiative)))
        return 0
    if args.initiative and args.initiative not in decision_dirs(state_root):
        sys.stderr.write(f"error: no decision log features/{args.initiative}-decisions/\n")
        return 2
    if args.command == "render":
        page = render(state_root, args.initiative, args.review_repo)
        if args.out == "-":
            sys.stdout.write(page)
            return 0
        out = Path(args.out) if args.out else Path(tempfile.gettempdir()) / "specfuse-decisions" / f"{args.initiative}.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        print(out)
        return 0
    count, findings = check(state_root, args.initiative)
    if args.json:
        sys.stdout.write(json.dumps({"decisions": count, "findings": findings}, indent=2) + "\n")
    else:
        for f in findings:
            sys.stdout.write(f"{f['file']}: {f['message']}\n")
        verdict = "OK" if not findings else f"{len(findings)} finding(s)"
        sys.stdout.write(f"{count} decision(s) checked: {verdict}\n")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
