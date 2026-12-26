# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""`specfuse pm handoff check`: the consumer's mechanical gates on a handoff manifest.

The specs handoff contract (`project/specs-handoff-contract.md`, seeded from
`shared/templates/specs-handoff-contract.md`) gives the orchestrator four consumer
guarantees. Two of them are checks that must run "every time, without judgment", so they
live here rather than in a skill's prose:

- **No silent re-derivation.** Every section the contract names is present, in order, and
  not blank (empty is explicit: the section's empty marker); §1 carries a correlation ID
  matching the filename and a Source commit. The ID is the authoring feature's `FEAT-` under
  spec-before-mint, or the initiative's `INIT-` when the specs side minted it first.
- **Mechanical gates.** The manifest is fresh (its Source commit is the specs repo's default
  branch head, or every commit since touches none of the contract's freshness inputs, or,
  when the contract names none, only paths it exempts), and §7 lists no open spec-level
  blocker.

`receive-handoff` runs it before minting an `INIT-`, and `task-decomposition` again when
planning starts. Read only: it never writes, in either repo. Exit 0 when the manifest
passes, 1 with findings, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from specfuse.orchestrator import ids, paths

CONTRACT = "specs-handoff-contract.md"

_HEADING_SPEC = re.compile(r"^Manifest heading: `(## [^`]+)`(.*)$")
_MARKER = re.compile(r"Empty marker:\s*`([^`]+)`")
_FRESHNESS = re.compile(r"^## Freshness contract\s*$")
_BRANCH_ROW = re.compile(r"^\|\s*Default branch of the specs repo\s*\|(.*)\|\s*$")
_SPECS_REPO_ROW = re.compile(r"^\|\s*Specs repo\s*\|(.*)\|\s*$")
_SLUG = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
# A manifest is keyed by the authoring feature (spec-before-mint) or, on the dossier-only
# intake path where the specs side mints first, by the initiative itself. A feature ID may
# carry the specs repo's project key (FEAT-<KEY>-YYYY-NNNN); see ids.py.
_MANIFEST_ID = re.compile(rf"^{ids.ROOT_ID}$")
_FIELD = re.compile(r"^\s*[-*]\s*\*\*([^*:]+):\*\*\s*(.*)$")
_TICKED = re.compile(r"`([^`]+)`")
_INPUTS = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?Freshness inputs:")


@dataclass
class Finding:
    kind: str
    message: str


@dataclass
class Section:
    heading: str
    empty_marker: str | None


@dataclass
class Contract:
    sections: list[Section]
    exempt_paths: list[str]
    default_branch: str | None
    source: Path
    notes: list[str] = field(default_factory=list)
    # The paths that can change a manifest. When the contract names them, only commits that
    # touch one make a manifest stale, and the exempt paths are not used.
    freshness_inputs: list[str] = field(default_factory=list)
    # The `<owner>/<name>` of the Specs repo row; None while it is TODO(project).
    specs_repo: str | None = None


# --------------------------------------------------------------------------- #
# the contract
# --------------------------------------------------------------------------- #


def contract_path(state_root: Path | None) -> Path:
    """The project's contract when it has one, else the packaged template."""
    if state_root is not None:
        project = state_root / "project" / CONTRACT
        if project.is_file():
            return project
    return paths.substrate("templates", CONTRACT)


def load_contract(state_root: Path | None) -> Contract:
    """The contract that applies, completed from the packaged template where a project's
    hand-written copy predates it (no `Manifest heading:` lines, no exempt paths)."""
    contract = parse_contract(contract_path(state_root))
    template_path = paths.substrate("templates", CONTRACT)
    if contract.source == template_path:
        return contract
    template = parse_contract(template_path)
    if not contract.sections:
        contract.sections = template.sections
        contract.notes.append(f"{contract.source} names no `Manifest heading:` lines; "
                              "checked the sections of the packaged template instead")
    if not contract.exempt_paths and not contract.freshness_inputs:
        contract.exempt_paths = template.exempt_paths
        contract.notes.append(f"{contract.source} lists no freshness-exempt paths; "
                              "used the packaged template's")
    return contract


def parse_contract(path: Path) -> Contract:
    lines = path.read_text(encoding="utf-8").splitlines()
    sections: list[Section] = []
    for i, line in enumerate(lines):
        m = _HEADING_SPEC.match(line.strip())
        if not m:
            continue
        # The empty marker sits on the same line, or wraps onto the next one.
        tail = m.group(2) + (" " + lines[i + 1] if i + 1 < len(lines) else "")
        mk = _MARKER.search(tail)
        sections.append(Section(m.group(1).strip(), mk.group(1) if mk else None))

    exempt: list[str] = []
    inputs = _freshness_inputs(lines)
    in_fresh = False
    for line in lines:
        if _FRESHNESS.match(line):
            in_fresh = True
            continue
        if in_fresh and line.startswith("## "):
            break
        if in_fresh and line.lstrip().startswith("2."):
            in_fresh = "item2"
        if in_fresh == "item2":
            if re.match(r"^\s*$", line):
                break
            exempt += [t for t in _TICKED.findall(line) if "/" in t and " " not in t]

    branch = None
    for line in lines:
        m = _BRANCH_ROW.match(line)
        if m and "TODO(project)" not in m.group(1):
            ticked = _TICKED.findall(m.group(1))
            value = ticked[0] if ticked else m.group(1).strip()
            branch = value or None
    specs_repo = None
    for line in lines:
        m = _SPECS_REPO_ROW.match(line)
        if m and "TODO(project)" not in m.group(1):
            ticked = _TICKED.findall(m.group(1))
            value = (ticked[0] if ticked else m.group(1)).strip()
            specs_repo = value if _SLUG.match(value) else specs_repo
    return Contract(sections, exempt, branch, path, freshness_inputs=inputs,
                    specs_repo=specs_repo)


def _freshness_inputs(lines: list[str]) -> list[str]:
    """The ticked paths of the `Freshness inputs:` paragraph in the Freshness contract
    section, up to the next blank line. A paragraph still marked `TODO(project)` names none."""
    in_fresh, para = False, None
    for line in lines:
        if _FRESHNESS.match(line):
            in_fresh = True
            continue
        if not in_fresh:
            continue
        if line.startswith("## "):
            break
        if para is None and _INPUTS.match(line):
            para = [line]
        elif para is not None:
            if not line.strip():
                break
            para.append(line)
    if not para or any("TODO(project)" in line for line in para):
        return []
    return [t for line in para for t in _TICKED.findall(line) if t.strip() and " " not in t]


def _matches(path: str, entry: str) -> bool:
    """A path is under an entry when it is the entry, sits in the entry's directory, or
    matches it as a glob (`api/docs/Handbook_*.md`)."""
    if any(c in entry for c in "*?["):
        return fnmatch.fnmatchcase(path, entry)
    entry = entry.rstrip("/")
    return path == entry or path.startswith(entry + "/")


# --------------------------------------------------------------------------- #
# the manifest
# --------------------------------------------------------------------------- #


def split_sections(text: str) -> dict[str, list[str]]:
    """`## ` heading -> its body lines, in document order."""
    out: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line.strip()
            out[current] = []
        elif current is not None:
            out[current].append(line)
    return out


def _meaningful(body: list[str]) -> list[str]:
    return [ln for ln in body if ln.strip() and not ln.strip().startswith("<!--")]


def header_fields(body: list[str]) -> dict[str, str]:
    fields = {}
    for line in body:
        m = _FIELD.match(line)
        if m:
            fields[m.group(1).strip().lower()] = m.group(2).strip().strip("`").strip()
    return fields


def check_structure(manifest: Path, contract: Contract) -> tuple[list[Finding], dict]:
    text = manifest.read_text(encoding="utf-8")
    found = split_sections(text)
    order = list(found)
    findings: list[Finding] = []
    last = -1
    for sec in contract.sections:
        if sec.heading not in found:
            findings.append(Finding("missing_section", f"missing section `{sec.heading}`"))
            continue
        pos = order.index(sec.heading)
        if pos < last:
            findings.append(Finding("section_order", f"`{sec.heading}` is out of order"))
        last = max(last, pos)
        if not _meaningful(found[sec.heading]):
            hint = f" (write `{sec.empty_marker}` when it is empty)" if sec.empty_marker else ""
            findings.append(Finding("empty_section", f"`{sec.heading}` is blank{hint}"))

    header = header_fields(found.get(contract.sections[0].heading, [])) if contract.sections else {}
    cid = header.get("correlation id", "")
    if not _MANIFEST_ID.match(cid):
        findings.append(Finding("header_field", f"§1 Correlation ID is `{cid or '(none)'}`, "
                                                "not FEAT-YYYY-NNNN, FEAT-<KEY>-YYYY-NNNN "
                                                "or INIT-YYYY-NNNN"))
    elif cid != manifest.stem:
        findings.append(Finding("header_field", f"§1 Correlation ID {cid} does not match the filename {manifest.name}"))
    if not header.get("source commit"):
        findings.append(Finding("header_field", "§1 has no Source commit"))
    return findings, header


def check_blockers(manifest: Path, contract: Contract) -> list[Finding]:
    """§7 lists open spec_level_blocker issues: planning waits for them."""
    seven = next((s for s in contract.sections if s.heading.startswith("## 7.")), None)
    if seven is None:
        return []
    body = split_sections(manifest.read_text(encoding="utf-8")).get(seven.heading)
    if not body:
        return []
    rows = [ln for ln in _meaningful(body) if ln.strip().startswith("|")
            and not re.match(r"^\|[\s|:-]+\|$", ln.strip())
            and not ln.strip().lower().startswith("| issue")]
    content = [ln.strip() for ln in _meaningful(body) if not ln.strip().startswith(">")]
    if not rows and (not content or (seven.empty_marker
                                     and content[0].startswith(seven.empty_marker))):
        return []
    issues = [r.split("|")[1].strip().strip("`") for r in rows] or ["(see §7)"]
    return [Finding("open_blockers",
                    "§7 lists open spec-level blockers; planning waits until they are resolved: "
                    + ", ".join(issues))]


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],  # noqa: S603,S607 — fixed argv
                          capture_output=True, text=True, check=False)


def specs_repo_of(manifest: Path) -> Path | None:
    r = _git(manifest.resolve().parent, "rev-parse", "--show-toplevel")
    return Path(r.stdout.strip()) if r.returncode == 0 else None


def _branch_ref(repo: Path, branch: str | None) -> str | None:
    """The ref to compare against: origin/<branch> when fetched, else <branch>."""
    if branch is None:
        r = _git(repo, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
        if r.returncode == 0:
            return r.stdout.strip()
        branch = "main"
    for ref in (f"origin/{branch}", branch):
        if _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode == 0:
            return ref
    return None


def check_freshness(repo: Path, source: str, contract: Contract,
                    branch: str | None) -> list[Finding]:
    if _git(repo, "rev-parse", "--verify", "--quiet", f"{source}^{{commit}}").returncode != 0:
        return [Finding("stale", f"Source commit {source} is not in {repo} (fetch it, or the "
                                 "manifest was produced against an unpublished commit)")]
    ref = _branch_ref(repo, branch or contract.default_branch)
    if ref is None:
        return [Finding("freshness_unchecked",
                        f"no default branch to compare against in {repo}; pass --branch")]
    r = _git(repo, "log", "--name-only", "--format=", f"{source}..{ref}")
    if r.returncode != 0:
        return [Finding("freshness_unchecked", r.stderr.strip() or "git log failed")]
    touched = sorted({p for p in r.stdout.splitlines() if p.strip()})
    if contract.freshness_inputs:
        offending = [p for p in touched
                     if any(_matches(p, e) for e in contract.freshness_inputs)]
        what = "freshness inputs"
    else:
        offending = [p for p in touched
                     if not any(_matches(p, e) for e in contract.exempt_paths)]
        what = "spec-affecting paths"
    if not offending:
        return []
    shown = ", ".join(offending[:8]) + (f" and {len(offending) - 8} more" if len(offending) > 8 else "")
    return [Finding("stale", f"{ref} changed {what} since {source}: {shown}. "
                             "Re-run /prepare-handoff in the specs repo.")]


def check(manifest: Path, *, state_root: Path | None = None, specs_repo: Path | None = None,
          branch: str | None = None) -> tuple[list[Finding], dict]:
    contract = load_contract(state_root)
    findings, header = check_structure(manifest, contract)
    findings += check_blockers(manifest, contract)
    source = header.get("source commit")
    repo = specs_repo or specs_repo_of(manifest)
    if source and repo is not None:
        findings += check_freshness(repo, source, contract, branch)
    elif source:
        findings.append(Finding("freshness_unchecked",
                                f"{manifest} is not in a git repo; pass --specs-repo"))
    info = {"manifest": str(manifest), "contract": str(contract.source),
            "correlation_id": header.get("correlation id"), "source_commit": source,
            "specs_repo": str(repo) if repo else None, "notes": contract.notes}
    return findings, info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm handoff",
        description="Mechanical checks on a published handoff manifest (read only).",
    )
    sub = ap.add_subparsers(dest="command", required=True)
    chk = sub.add_parser("check", help="sections, §1 header, §7 blockers and freshness")
    chk.add_argument("--manifest", required=True, metavar="PATH",
                     help="the manifest, in a checkout of the specs repo")
    chk.add_argument("--specs-repo", metavar="PATH",
                     help="the specs repo checkout (default: the git repo holding the manifest)")
    chk.add_argument("--branch", metavar="NAME",
                     help="the specs repo's default branch (default: the contract's, then origin/HEAD, then main)")
    chk.add_argument("--state-root", metavar="PATH",
                     help="orchestration repo whose project/ contract applies (default: discovered)")
    chk.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)

    manifest = Path(args.manifest)
    if not manifest.is_file():
        sys.stderr.write(f"error: no manifest at {manifest}\n")
        return 2
    try:
        state_root: Path | None = paths.state_root(args.state_root)
    except RuntimeError:
        state_root = None
    findings, info = check(manifest, state_root=state_root,
                           specs_repo=Path(args.specs_repo) if args.specs_repo else None,
                           branch=args.branch)
    if args.json:
        print(json.dumps({**info, "ok": not findings,
                          "findings": [asdict(f) for f in findings]}, indent=2))
    else:
        print(f"manifest: {manifest}  (contract: {info['contract']})")
        for note in info["notes"]:
            print(f"  note: {note}")
        for f in findings:
            print(f"  {f.kind}: {f.message}")
        print("ok: ready to register" if not findings else
              f"{len(findings)} finding(s): do not register or plan from this manifest")
    return 0 if not findings else 1
