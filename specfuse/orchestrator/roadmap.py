# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""`specfuse pm roadmap`: the initiative roadmap, generated from the registries (#273).

A roadmap kept by hand drifts from the registries in four ways: an initiative's state, a
missing row, a row in the wrong track's table, a stale next-step block. A project fixed those
with a sync skill of its own. Here the roadmap's index is generated, so none of the four can
happen: one table per track (`project/tracks.yml`, in its declared order, then "Unclassified"),
one row per initiative, and the next-step block of each open one, all read from
`features/INIT-*.md` and the event log.

The generated part sits between two markers in `roadmap.md`; everything around them (the
introduction, notes, the per-initiative `## INIT-…` sections the poller projects next steps
into) is yours and left byte for byte:

    <!-- specfuse:roadmap:begin -->
    ...generated...
    <!-- specfuse:roadmap:end -->

    specfuse pm roadmap                 # print the generated part
    specfuse pm roadmap --write         # write it into roadmap.md (markers added at the end when absent)
    specfuse pm roadmap --check         # exit 1 when roadmap.md's part differs from the registries

Exit codes: 0 done (or in step, with --check); 1 drift (--check); 2 usage error.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from specfuse.orchestrator import ids, paths, status, validate_frontmatter

BEGIN = "<!-- specfuse:roadmap:begin -->"
END = "<!-- specfuse:roadmap:end -->"
UNCLASSIFIED = "Unclassified"
OPEN_STATES = ("planning", "plan_review", "generating", "in_progress", "blocked")


def _tracks(root: Path) -> list[tuple[str, str]]:
    """[(id, title)] in declared order; empty when the project declares none."""
    import yaml

    path = root / validate_frontmatter.TRACKS_FILE
    if not path.is_file():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return []
    out = []
    for entry in data.get("tracks") or []:
        if isinstance(entry, dict) and entry.get("id"):
            out.append((str(entry["id"]), str(entry.get("title") or entry["id"])))
    return out


_ROW_ID = re.compile(r"\[?(INIT-\d{4}-\d{4})\]?(?:\([^)]*\))?")


def known_titles(text: str) -> dict[str, str]:
    """{initiative: title} from the table rows of *text* whose first cell names one (#294).

    A registry written before the roadmap was generated often has no `# ` heading: its title
    lived in a hand-kept roadmap row. Rows inside the generated part win over rows outside it,
    so once written, the generated table carries the title forward on its own.
    """
    part = current(text) or ""
    outside = text.replace(part.rstrip("\n"), "") if part else text
    out: dict[str, str] = {}
    for chunk in (outside, part):
        for line in chunk.splitlines():
            if not line.lstrip().startswith("|"):
                continue
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
            if len(cells) < 2:
                continue
            match = _ROW_ID.fullmatch(cells[0])
            title = cells[1].replace("\\|", "|")
            if match and title:
                out[match.group(1)] = title
    return out


def rows(root: Path) -> list[dict]:
    """One row per initiative registry: id, title, state, track, features done/total, repos, next_step.

    The title is the registry's first `# ` heading, else the one its row in `roadmap.md` shows.
    """
    target = root / "roadmap.md"
    fallback = known_titles(target.read_text(encoding="utf-8")) if target.is_file() else {}
    out = []
    for path in ids.registry_paths(root / "features"):
        fm, body = status.read_registry(path)
        init = path.stem
        events = status.read_events(root, init)
        graph = [e for e in (fm.get("feature_graph") or fm.get("task_graph") or []) if isinstance(e, dict)]
        done = 0
        for entry in graph:
            last = status.label_from_events(events, f"{init}/{entry.get('id')}")
            done += bool(last and last.get("state") == "state:done")
        out.append({
            "id": init,
            "title": status._title(body) or fallback.get(init, ""),
            "state": str(fm.get("state") or ""),
            "track": fm.get("track"),
            "done": done,
            "total": len(graph),
            "repos": list(fm.get("involved_repos") or []),
            "next_step": fm.get("next_step") if isinstance(fm.get("next_step"), dict) else None,
        })
    return out


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def render(root: Path) -> str:
    """The generated part, markers included."""
    all_rows = rows(root)
    tracks = _tracks(root)
    known = {t for t, _ in tracks}
    groups: list[tuple[str, list[dict]]] = [(title, [r for r in all_rows if r["track"] == tid]) for tid, title in tracks]
    rest = [r for r in all_rows if r["track"] not in known]
    if rest or not tracks:
        groups.append((UNCLASSIFIED if tracks else "Initiatives", rest))
    lines = [BEGIN, "",
             "_Generated by `specfuse pm roadmap --write` from `features/INIT-*.md` and the event log; "
             "do not edit between the markers. The registry wins on any disagreement._", ""]
    for title, members in groups:
        lines += [f"### {title}", ""]
        if not members:
            lines += ["No initiative.", ""]
            continue
        lines += ["| Initiative | Title | State | Features done | Repos |", "|---|---|---|---|---|"]
        for r in members:
            features = f"{r['done']}/{r['total']}" if r["total"] else "—"
            lines.append(f"| [{r['id']}](features/{r['id']}.md) | {_cell(r['title'])} | `{r['state']}` | "
                         f"{features} | {_cell(', '.join(r['repos']))} |")
        lines.append("")
    opened = [r for r in all_rows if r["state"] in OPEN_STATES and r["next_step"]]
    if opened:
        lines += ["### Next steps", ""]
        for r in opened:
            step = r["next_step"]
            owner = f"`{step.get('owner')}`" + (f" ({step['owner_repo']})" if step.get("owner_repo") else "")
            lines.append(f"- **{r['id']}** — {_cell(step.get('summary', ''))} Owner: {owner}."
                         + (f" Blocking on: {_cell(step['blocking_on'])}." if step.get("blocking_on") else "")
                         + (f" Owed by a person: {len(step['needs_human'])}." if step.get("needs_human") else "")
                         + f" Updated {step.get('updated')}.")
        lines.append("")
    lines.append(END)
    return "\n".join(lines) + "\n"


def current(text: str) -> str | None:
    """The generated part as it stands in *text*, markers included; None when absent."""
    start = text.find(BEGIN)
    end = text.find(END, start + 1) if start >= 0 else -1
    if start < 0 or end < 0:
        return None
    return text[start:end + len(END)] + "\n"


def write(text: str, part: str) -> str:
    """*text* with its generated part replaced by *part* (appended when absent)."""
    if current(text) is None:
        return text.rstrip("\n") + "\n\n" + part
    start = text.find(BEGIN)
    end = text.find(END, start + 1) + len(END)
    rest = text[end:]
    return text[:start] + part.rstrip("\n") + (rest if rest.startswith("\n") else "\n" + rest)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="specfuse pm roadmap",
                                 description="The initiative roadmap, generated from the registries (#273).")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="write the generated part into roadmap.md")
    mode.add_argument("--check", action="store_true", help="exit 1 when roadmap.md's part differs")
    ap.add_argument("--state-root", metavar="PATH")
    args = ap.parse_args(argv)
    try:
        root = paths.state_root(args.state_root)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    part = render(root)
    target = root / "roadmap.md"
    for row in rows(root):
        if not row["title"]:
            sys.stderr.write(f"warning: {row['id']} has no title: add a `# ` heading to features/{row['id']}.md\n")
    if not (args.write or args.check):
        sys.stdout.write(part)
        return 0
    text = target.read_text(encoding="utf-8") if target.is_file() else ""
    if args.check:
        now = current(text)
        if now == part:
            print("roadmap.md: in step with the registries")
            return 0
        print("roadmap.md: " + ("no generated part (run `specfuse pm roadmap --write`)" if now is None
                                else "the generated part differs from the registries "
                                     "(run `specfuse pm roadmap --write`)"))
        return 1
    new = write(text, part)
    if new != text:
        target.write_text(new, encoding="utf-8")
        print("wrote roadmap.md")
    else:
        print("roadmap.md: already in step")
    return 0


if __name__ == "__main__":
    sys.exit(main())
