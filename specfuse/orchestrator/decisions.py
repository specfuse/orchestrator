# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""Initiative decision log: `specfuse pm decisions check | next-id | render | amending | init`
(#164, #208, #210).

Each decision is one JSON file, `features/<INIT>-decisions/D-NNN.json`, validated by
`shared/schemas/decision.schema.json`. This module adds the rules one file cannot express:
the id matches the file name, option keys are unique and `recommended` / `chosen` name one,
supersede links resolve both ways, every feature a decision `amends` is in the registry's
feature_graph, and a decision is `under-review` exactly when one of its reviews is open.
A decision cites the human's words it rests on in `answer_ref`: a `human-answer` decision the
recorded answer `<INIT>#needs_human/<id>`, a `standing-authorization` decision the standing
authorization `<INIT>#standing/<id>` (answer.py); `check` resolves it against the registry and
warns (only) when such a decision has none (#212).
`render` writes the page (decisions_page.py) next to the log, `features/<INIT>-decisions.html`,
which is committed; `render --check` fails when that page differs from a fresh render (the
render is deterministic: no clock, no machine-specific path). `amending` lists the current
decisions that change a feature's brief, for a drafting or dispatch prompt. `init` starts a
log and ensures the `decision-review` label. Format and process: docs/decision-log.md.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker

from specfuse.orchestrator import paths

SCHEMA_FILE = "decision.schema.json"
_DIR = re.compile(r"^(INIT-\d{4}-\d{4})-decisions$")
_FILE = re.compile(r"^D-(\d{3,})\.json$")


def decision_dir(state_root: Path, initiative: str) -> Path:
    return state_root / "features" / f"{initiative}-decisions"


def page_path(state_root: Path, initiative: str) -> Path:
    """The rendered page, committed next to the log: `features/<INIT>-decisions.html`."""
    return state_root / "features" / f"{initiative}-decisions.html"


def has_decisions(folder: Path) -> bool:
    """Whether `folder` holds at least one decision file (valid or not)."""
    return folder.is_dir() and any(_FILE.match(p.name) for p in folder.iterdir())


def registry_features(state_root: Path, initiative: str) -> set[str] | None:
    """The feature ids in the registry's feature_graph; None when the registry is missing,
    unreadable or has no feature_graph (the `amends` rule is then skipped)."""
    from specfuse.orchestrator import status

    try:
        fm, _ = status.read_registry(state_root / "features" / f"{initiative}.md")
    except (OSError, ValueError, yaml.YAMLError):
        return None
    graph = fm.get("feature_graph") if isinstance(fm, dict) else None
    if not isinstance(graph, list):
        return None
    return {e["id"] for e in graph if isinstance(e, dict) and isinstance(e.get("id"), str)}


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


def cross_check(decisions: dict[str, dict], folder: Path, present: set[str] | None = None,
                features: set[str] | None = None) -> list[dict]:
    """The rules that span fields or files, on schema-valid decisions. A link to a file that is
    present but failed the schema is not reported again: its own findings say what is wrong.
    `features` are the registry's feature ids; None skips the `amends` rule."""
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
        if features is not None:
            for fid in d.get("amends", []):
                if fid not in features:
                    findings.append(_finding(path, f"amends {fid}, which is not in the registry's feature_graph"))
        open_reviews = [r for r in d.get("reviews", []) if r["outcome"] == "open"]
        if open_reviews and d["status"] != "under-review":
            findings.append(_finding(path, f"has an open review but status is {d['status']!r}, not 'under-review'"))
        if d["status"] == "under-review" and not open_reviews:
            findings.append(_finding(path, "status is 'under-review' but no review is open"))
    return findings


# The kind of record each basis cites in `answer_ref` (#212). agent-own-call cites none.
ANSWER_KIND = {"human-answer": "needs_human", "standing-authorization": "standing"}
_KIND_NAME = {"needs_human": "a recorded needs_human answer `<INIT>#needs_human/<id>`",
              "standing": "a standing authorization `<INIT>#standing/<id>`"}


def _registry_readable(state_root: Path, initiative: str) -> bool:
    from specfuse.orchestrator import status

    try:
        fm, _ = status.read_registry(state_root / "features" / f"{initiative}.md")
    except (OSError, ValueError, UnicodeDecodeError, yaml.YAMLError):
        return False
    return isinstance(fm, dict)


def answer_ref_check(decisions: dict[str, dict], folder: Path, state_root: Path,
                     initiative: str) -> tuple[list[dict], list[dict]]:
    """(errors, warnings) for the decisions' `answer_ref` (#212).

    Errors: a `human-answer` decision citing a standing authorization, or a
    `standing-authorization` decision citing a needs_human answer; a ref naming another
    initiative; and, when the registry can be read, a ref that does not resolve, or a standing
    authorization given after the decision's date or revoked on or before it. A warning, not an
    error, when a `human-answer` or `standing-authorization` decision has no `answer_ref`, so
    logs written before the field existed keep passing."""
    from specfuse.orchestrator import answer

    errors: list[dict] = []
    warnings: list[dict] = []
    readable = _registry_readable(state_root, initiative)
    for did, d in decisions.items():
        path = folder / f"{did}.json"
        want = ANSWER_KIND.get(d["basis"])
        ref = d.get("answer_ref")
        if ref is None:
            if want:
                warnings.append(_finding(path, f"basis {d['basis']} without answer_ref: cite "
                                               f"{_KIND_NAME[want]} it rests on"))
            continue
        parsed = answer.parse_ref(ref)
        if parsed is None:  # the schema reports the pattern
            continue
        kind, ref_init, _ = parsed
        if want and kind != want:
            errors.append(_finding(path, f"basis {d['basis']} cites {ref}, but must cite "
                                         f"{_KIND_NAME[want]}"))
            continue
        if ref_init != initiative:
            errors.append(_finding(path, f"answer_ref {ref} names another initiative; cite one "
                                         f"recorded in features/{initiative}.md"))
            continue
        if not readable:
            continue
        view = answer.resolve(state_root, ref)
        if view is None:
            what = "recorded answer" if kind == "needs_human" else "standing authorization"
            errors.append(_finding(path, f"answer_ref {ref} does not resolve: no {what} with that "
                                         f"id in features/{initiative}.md"))
            continue
        if kind == "standing":
            if str(view.get("at") or "")[:10] > d["date"]:
                errors.append(_finding(path, f"answer_ref {ref} was given at {view['at']}, after "
                                             f"the decision's date {d['date']}"))
            if view["revoked"] and str(view["revoked_at"])[:10] <= d["date"]:
                errors.append(_finding(path, f"answer_ref {ref} was revoked at {view['revoked_at']}, "
                                             f"on or before the decision's date {d['date']}"))
    return errors, warnings


def check_all(state_root: Path, initiative: str | None = None) -> tuple[int, list[dict], list[dict]]:
    """Check one initiative's log, or every log. Returns (decisions checked, findings,
    warnings): a finding fails the check, a warning does not."""
    dirs = decision_dirs(state_root)
    if initiative:
        dirs = {initiative: decision_dir(state_root, initiative)} if initiative in dirs else {}
    count, findings, warnings = 0, [], []
    for init, folder in dirs.items():
        if not (state_root / "features" / f"{init}.md").is_file():
            findings.append(_finding(folder, f"no registry features/{init}.md for this log"))
        decisions, present, found = load(folder)
        findings += found + cross_check(decisions, folder, present, registry_features(state_root, init))
        ref_errors, ref_warnings = answer_ref_check(decisions, folder, state_root, init)
        findings += ref_errors
        warnings += ref_warnings
        count += len(decisions) + len({f["file"] for f in found})
    root = state_root.as_posix().rstrip("/") + "/"
    for f in findings + warnings:
        if f["file"].startswith(root):
            f["file"] = f["file"][len(root):]
    return count, findings, warnings


def check(state_root: Path, initiative: str | None = None) -> tuple[int, list[dict]]:
    """Check one initiative's log, or every log. Returns (decisions checked, findings); the
    warnings are left out (`check_all` returns them)."""
    count, findings, _warnings = check_all(state_root, initiative)
    return count, findings


def summary(state_root: Path, initiative: str) -> dict | None:
    """Counts for `specfuse pm status --json`; None when the initiative has no log.

    *current* excludes superseded decisions; *agent_taken*, *low_confidence* and
    *under_review* count current ones; *invalid* counts files that fail the check.
    """
    folder = decision_dir(state_root, initiative)
    if not folder.is_dir():
        return None
    valid, present, invalid = _checked(state_root, initiative)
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


def _checked(state_root: Path, initiative: str) -> tuple[dict[str, dict], set[str], set[str]]:
    """(schema-valid decisions, ids present, ids failing the check) of one initiative's log."""
    folder = decision_dir(state_root, initiative)
    if not folder.is_dir():
        return {}, set(), set()
    valid, present, findings = load(folder)
    findings += cross_check(valid, folder, present, registry_features(state_root, initiative))
    findings += answer_ref_check(valid, folder, state_root, initiative)[0]
    return valid, present, {Path(f["file"]).stem for f in findings} & present


def amending(state_root: Path, initiative: str, feature: str) -> list[dict]:
    """The current decisions (valid, not superseded) that amend `feature`'s brief, oldest first."""
    valid, _, bad = _checked(state_root, initiative)
    found = [d for did, d in valid.items()
             if did not in bad and d["status"] != "superseded" and feature in d.get("amends", [])]
    return sorted(found, key=lambda d: (d["date"], _order(d["id"])))


def amendments(state_root: Path, initiative: str) -> dict[str, list[str]]:
    """Feature id -> ids of the current decisions that amend its brief, oldest first."""
    valid, _, bad = _checked(state_root, initiative)
    out: dict[str, list[str]] = {}
    for d in sorted(valid.values(), key=lambda d: (d["date"], _order(d["id"]))):
        if d["id"] in bad or d["status"] == "superseded":
            continue
        for fid in d.get("amends", []):
            out.setdefault(fid, []).append(d["id"])
    return out


def format_amending(initiative: str, feature: str, found: list[dict]) -> str:
    """The `amending` text: meant to be pasted verbatim into a drafting or dispatch prompt."""
    if not found:
        return f"No current decision amends {feature}'s brief ({initiative}).\n"
    lines = [f"Decisions that amend {feature}'s brief ({initiative}), oldest first. Where the brief "
             f"and a decision disagree, the decision holds.", ""]
    for d in found:
        chosen = next((o["summary"] for o in d["options"] if o["key"] == d["chosen"]), "")
        review = ", under review" if d["status"] == "under-review" else ""
        lines.append(f"{d['id']} ({d['date']}{review}): {d['topic']}")
        lines.append(f"  Question: {d['question']}")
        lines.append(f"  Chosen: {chosen} ({d['chosen']})")
        lines.append(f"  Rationale: {d['rationale']}")
        if d.get("supersedes"):
            lines.append(f"  Replaces: {d['supersedes']}")
        lines.append("")
    return "\n".join(lines)


def amending_json(initiative: str, feature: str, found: list[dict]) -> dict:
    return {"initiative": initiative, "feature": feature, "decisions": [
        {"id": d["id"], "date": d["date"], "status": d["status"], "topic": d["topic"],
         "question": d["question"], "chosen": d["chosen"],
         "chosen_summary": next((o["summary"] for o in d["options"] if o["key"] == d["chosen"]), ""),
         "rationale": d["rationale"], "supersedes": d.get("supersedes"),
         "file": f"features/{initiative}-decisions/{d['id']}.json"} for d in found]}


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


def render(state_root: Path, initiative: str, review: str | None = None, *,
           origin_from: Path | None = None) -> str:
    """The decision page for one initiative. Decisions that fail the check are left out and
    counted in a banner, so one bad file never hides the rest.

    Deterministic: the same files give the same bytes (no clock, no absolute path), so the
    committed page can be compared with a fresh render. `review` defaults to the GitHub slug
    of the `origin` remote of `origin_from` (default: the state root)."""
    from specfuse.orchestrator import decisions_page, status

    valid, _, bad = _checked(state_root, initiative)
    shown = [valid[k] for k in sorted(valid, key=_order) if k not in bad]
    registry = state_root / "features" / f"{initiative}.md"
    title = None
    if registry.is_file():
        try:
            _, body = status.read_registry(registry)
            title = status._title(body)
        except (OSError, ValueError, yaml.YAMLError):
            title = None
    return decisions_page.render_page(initiative, title, shown,
                                      review_repo=review or review_repo(origin_from or state_root),
                                      invalid=len(bad))


def check_page(state_root: Path, initiative: str, review: str | None = None, *,
               page: Path | None = None, origin_from: Path | None = None) -> str | None:
    """None when the committed page matches a fresh render, else what is wrong with it.

    The page is required once the log holds a decision file; a log without one needs no page,
    but a page that exists must still match. A page with no `features/<INIT>-decisions/` folder
    beside it belongs to the single-file log that predates this format (a
    `features/<INIT>-decisions.json` and its own renderer): it is not checked."""
    page = page or page_path(state_root, initiative)
    try:
        rel = page.relative_to(state_root).as_posix()
    except ValueError:
        rel = str(page)
    folder = decision_dir(state_root, initiative)
    fix = f"run `specfuse pm decisions render --initiative {initiative}` and commit it"
    if not page.is_file():
        return f"{rel} is missing: the log has decisions; {fix}" if has_decisions(folder) else None
    if not folder.is_dir():
        return None
    fresh = render(state_root, initiative, review, origin_from=origin_from)
    if page.read_text(encoding="utf-8") != fresh:
        return f"{rel} is stale: it differs from a fresh render of the log; {fix}"
    return None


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


def _amending_main(state_root: Path, args: argparse.Namespace) -> int:
    if not re.fullmatch(r"F\d{2}", args.feature):
        sys.stderr.write(f"error: {args.feature!r} is not a feature id (FNN)\n")
        return 2
    if not (state_root / "features" / f"{args.initiative}.md").is_file():
        sys.stderr.write(f"error: no registry features/{args.initiative}.md\n")
        return 2
    features = registry_features(state_root, args.initiative)
    if features is not None and args.feature not in features:
        sys.stderr.write(f"error: {args.feature} is not in the feature_graph of features/{args.initiative}.md\n")
        return 2
    found = amending(state_root, args.initiative, args.feature)
    if args.json:
        sys.stdout.write(json.dumps(amending_json(args.initiative, args.feature, found), indent=2,
                                    ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(format_amending(args.initiative, args.feature, found))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm decisions",
        description="Initiative decision logs (features/<INIT>-decisions/D-NNN.json). Only init and "
                    "render write to the state repo.",
    )
    sub = ap.add_subparsers(dest="command", required=True)
    chk = sub.add_parser("check", help="validate every decision against the schema and the cross-file rules")
    chk.add_argument("--initiative", metavar="ID", help="only this initiative (INIT-YYYY-NNNN)")
    chk.add_argument("--json", action="store_true",
                     help="print {decisions, findings, warnings} as JSON; warnings do not fail the check")
    nxt = sub.add_parser("next-id", help="print the next unused decision id for an initiative")
    nxt.add_argument("--initiative", metavar="ID", required=True)
    ren = sub.add_parser("render", help="write the initiative's decision page (self-contained HTML) "
                                        "next to the log, or check it is current")
    ren.add_argument("--initiative", metavar="ID", required=True)
    ren.add_argument("--out", metavar="PATH",
                     help="where to write it; '-' for stdout (default: features/<INIT>-decisions.html, "
                          "next to the log, to be committed with it)")
    ren.add_argument("--check", action="store_true",
                     help="write nothing; exit 1 when the page is missing while the log has decisions, "
                          "or differs from a fresh render")
    ren.add_argument("--review-repo", metavar="OWNER/REPO",
                     help="where decision-review issues go (default: the state root's origin remote)")
    amd = sub.add_parser("amending", help="list the current decisions that amend a feature's brief, "
                                          "to include verbatim in a drafting or dispatch prompt")
    amd.add_argument("--initiative", metavar="ID", required=True)
    amd.add_argument("--feature", metavar="FNN", required=True, help="the feature (F03)")
    amd.add_argument("--json", action="store_true", help="print them as JSON")
    ini = sub.add_parser("init", help="start an initiative's log and ensure the decision-review label")
    ini.add_argument("--initiative", metavar="ID", required=True)
    ini.add_argument("--no-label", action="store_true", help="only create the folder (no GitHub call)")
    ini.add_argument("--review-repo", metavar="OWNER/REPO",
                     help="where the label goes (default: the state root's origin remote)")
    for p in (chk, nxt, ren, amd, ini):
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
    if args.command == "amending":
        return _amending_main(state_root, args)
    if args.initiative and args.initiative not in decision_dirs(state_root):
        sys.stderr.write(f"error: no decision log features/{args.initiative}-decisions/\n")
        return 2
    if args.command == "render":
        if args.check:
            if args.out == "-":
                sys.stderr.write("error: --check compares a file; it cannot read '-'\n")
                return 2
            target = Path(args.out) if args.out else page_path(state_root, args.initiative)
            problem = check_page(state_root, args.initiative, args.review_repo, page=target)
            if problem:
                sys.stderr.write(f"{problem}\n")
                return 1
            print(f"{target}: current")
            return 0
        page = render(state_root, args.initiative, args.review_repo)
        if args.out == "-":
            sys.stdout.write(page)
            return 0
        out = Path(args.out) if args.out else page_path(state_root, args.initiative)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        print(out)
        return 0
    count, findings, warnings = check_all(state_root, args.initiative)
    if args.json:
        sys.stdout.write(json.dumps({"decisions": count, "findings": findings, "warnings": warnings},
                                    indent=2) + "\n")
    else:
        for f in findings:
            sys.stdout.write(f"{f['file']}: {f['message']}\n")
        for w in warnings:
            sys.stdout.write(f"warning: {w['file']}: {w['message']}\n")
        verdict = "OK" if not findings else f"{len(findings)} finding(s)"
        if warnings:
            verdict += f", {len(warnings)} warning(s)"
        sys.stdout.write(f"{count} decision(s) checked: {verdict}\n")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
