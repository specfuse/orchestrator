# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""`project/role-notes.md`: the one supported place for project facts the agents read (#276).

A project that needed to tell its agents something particular (which repos have no merge
watcher, where its goal files live, who owns a hand-off) had nowhere `upgrade` would leave
alone, so it forked `agents/<role>/` and the fork drifted from canonical. Now each role file
tells the agent to read its section of `project/role-notes.md` (and "All roles") after the
role file; the file is a project seed, never overwritten.

The risk is the fork again under another name: procedures written into the notes. So the file
holds facts, and `specfuse pm notes check` refuses what reads like a procedure:

- a heading whose text starts with `Step` (any level);
- a numbered list longer than five items;
- a file over 200 lines;
- a `##` section that is not a known role or "All roles" (a typo means an agent never reads it).

    specfuse pm notes check [--state-root PATH]
    specfuse pm notes show --role ROLE [--state-root PATH]   # what an agent of ROLE reads

Exit codes: 0 clean (or no notes file: there is nothing to read); 1 findings; 2 usage error.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from specfuse.orchestrator import paths

REL = "project/role-notes.md"
ROLES = ("pm", "qa", "component", "onboarding")
ALL = "All roles"
MAX_LINES = 200
MAX_NUMBERED = 5
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+\S")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def sections(text: str) -> dict[str, str]:
    """{`##` heading: its body} — the body runs to the next `##` heading."""
    out: dict[str, list[str]] = {}
    current = None
    for line in _COMMENT.sub("", text).splitlines():
        m = _HEADING.match(line)
        if m and len(m.group(1)) == 2:
            current = m.group(2)
            out[current] = []
        elif current is not None:
            out[current].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def check(text: str) -> list[str]:
    """Findings, one line each; empty when the notes are facts only."""
    findings: list[str] = []
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        findings.append(f"{len(lines)} lines (at most {MAX_LINES}): notes are facts, one line each")
    run = 0
    for n, line in enumerate(_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text).splitlines(), 1):
        m = _HEADING.match(line)
        if m and re.match(r"step\b", m.group(2), re.IGNORECASE):
            findings.append(f"line {n}: a `Step` heading reads like a procedure; a procedure "
                            "belongs upstream, in the role's skill")
        if _NUMBERED.match(line):
            run += 1
            if run == MAX_NUMBERED + 1:
                findings.append(f"line {n}: a numbered list of more than {MAX_NUMBERED} items reads "
                                "like a procedure")
        elif line.strip():
            run = 0
    for name in sections(text):
        if name != ALL and name not in ROLES:
            findings.append(f"section `## {name}` is no role: agents read only "
                            f"`## {ALL}` and `## <role>` ({', '.join(ROLES)})")
    return findings


def for_role(text: str, role: str) -> str:
    """What an agent of *role* reads: the "All roles" section, then its own."""
    found = sections(text)
    parts = [f"## {name}\n\n{found[name]}" for name in (ALL, role) if found.get(name)]
    return "\n\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="specfuse pm notes",
                                 description="Check or show project/role-notes.md (#276).")
    sub = ap.add_subparsers(dest="action", required=True)
    for name in ("check", "show"):
        p = sub.add_parser(name)
        p.add_argument("--state-root", metavar="PATH")
        if name == "show":
            p.add_argument("--role", required=True, choices=ROLES)
    args = ap.parse_args(argv)
    try:
        root = paths.state_root(args.state_root)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    path = Path(root) / REL
    if not path.is_file():
        print(f"no {REL}: agents read their role file only")
        return 0
    text = path.read_text(encoding="utf-8")
    if args.action == "show":
        print(for_role(text, args.role) or f"nothing for {args.role} in {REL}")
        return 0
    findings = check(text)
    for f in findings:
        print(f"{REL}: {f}")
    if not findings:
        print(f"{REL}: facts only, {len(text.splitlines())} lines")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
