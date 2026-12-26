# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""`specfuse pm readiness`: can this initiative be delivered smoothly, before it is picked or
planned (#213).

Idea readiness (the dossier), template coverage and drift each answer a narrower question.
None of them says what an initiative will wait on once it starts: a breaking change the
generator has announced, open generator bugs in the area it needs, another feature rewriting
the same repo, issues already marked as blocking, human-only steps piled up at the end. Most of
that is knowable before the pick, and this command gathers it into one report.

Each dimension is rated `green`, `amber`, `red` or `not-assessed`, with evidence lines and
links:

- **toolchain**: open generator issues in each requested area (labels and keywords from
  `project/readiness.yml`), the generator CHANGELOG's unreleased Breaking entries and its
  newest release's Known issues and Breaking entries that mention the area, and the pinned
  generator version (the component repos' `specfuse-stamp.*.json`) against the latest release;
- **concurrent**: active features in each component repo's `.specfuse/roadmap.md`, open
  pull requests that regenerate code (they change a generator stamp), and other initiatives in
  `generating` or `in_progress` on the same repos;
- **blockers**: open issues in the target repos carrying the blocking label, and the
  initiative's own `next_step.blocked_by`;
- **resources** (plan stage only): the shared execution resources the features declare,
  features contending for one, and holders among running features (`resources.assess`);
- **human_load** (plan stage only): human-only steps in the plan and whether they cluster in
  the last features;
- **spec**: open `specfuse:spec-issue` issues in the specs repo the handoff contract names
  and, at plan stage, whether the initiative's handoff manifest exists.

Then one recommendation: `go`, `go-with-risks` (the risks to accept, recorded as a decision)
or `wait` (what to wait for). A dimension that could not check everything it needs is never
green: without `--github`, or when `gh` fails, the GitHub-backed checks are reported as not
assessed, and a not-assessed dimension counts as a risk to accept.

Read only. It never fetches and never writes. Only `--github` reaches the network, and only to
read. Exit 0 on `go`, 1 on `go-with-risks` or `wait`, 2 on a usage error. The `--json` output
is a contract: `docs/readiness.md`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from specfuse.orchestrator import drift, handoff, paths, status

SCHEMA_VERSION = 1
CONFIG = Path("project") / "readiness.yml"
STAGES = ("pick", "plan")

GREEN, AMBER, RED, NOT_ASSESSED = "green", "amber", "red", "not-assessed"
_RANK = {GREEN: 0, AMBER: 1, RED: 2}
GO, GO_WITH_RISKS, WAIT = "go", "go-with-risks", "wait"

SPEC_ISSUE_LABEL = "specfuse:spec-issue"
SEVERE_LABELS = ("severity:critical", "severity:high")
ACTIVE_INITIATIVE_STATES = ("generating", "in_progress")
_RESOLVED = {"resolved", "closed", "done", "cleared", "fixed", "merged"}
_TODO = "TODO(project)"
SAMPLE = 10  # evidence lines listed per check before "and N more"

# Human-only work in a plan: `type: human` units, and these words.
HUMAN_KEYWORDS = {
    "console": r"\bconsoles?\b",
    "iac": r"\biac\b",
    "secret": r"\bsecrets?\b",
    "live proof": r"\blive[- ]proofs?\b",
    "manual": r"\bmanual(?:ly)?\b",
}
_HUMAN_TYPE = re.compile(r"\btype:\s*[`\"']?human\b", re.IGNORECASE)
_FEATURE_HEADING = re.compile(r"^#{2,4}\s+(?:Feature|Task)\s+([FT]\d{2})\b", re.IGNORECASE)
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
_RELEASE_HEADING = re.compile(r"^##\s+\[?([^\]\s]+)\]?")


class UsageError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# the report
# --------------------------------------------------------------------------- #


@dataclass
class Evidence:
    text: str
    url: str | None = None


@dataclass
class Dimension:
    key: str
    title: str
    rating: str = NOT_ASSESSED
    summary: str = ""
    # False for a dimension that does not apply at this stage or is not wired yet: its
    # not-assessed rating is not a risk to accept.
    in_recommendation: bool = True
    evidence: list[Evidence] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    wait_for: list[str] = field(default_factory=list)
    # What it could not check. A dimension with a gap is never green.
    gaps: list[str] = field(default_factory=list)
    _levels: list[str] = field(default_factory=list, repr=False)

    def ok(self, text: str, url: str | None = None) -> None:
        """A check that ran and found nothing worrying (or found something worth listing)."""
        self.evidence.append(Evidence(text, url))
        self._levels.append(GREEN)

    def amber(self, text: str, url: str | None = None, *, risk: str | None = None) -> None:
        self.evidence.append(Evidence(text, url))
        self._levels.append(AMBER)
        if risk and risk not in self.risks:
            self.risks.append(risk)

    def red(self, text: str, url: str | None = None, *, wait: str | None = None) -> None:
        self.evidence.append(Evidence(text, url))
        self._levels.append(RED)
        if wait and wait not in self.wait_for:
            self.wait_for.append(wait)

    def gap(self, text: str) -> None:
        if text not in self.gaps:
            self.gaps.append(text)

    def finish(self, summary: str | None = None) -> Dimension:
        worst = max(self._levels, key=_RANK.__getitem__) if self._levels else None
        if worst in (AMBER, RED):
            self.rating = worst
        elif worst == GREEN and not self.gaps:
            self.rating = GREEN
        else:
            self.rating = NOT_ASSESSED
        if summary is not None:
            self.summary = summary
        elif not self.summary:
            self.summary = {GREEN: "nothing found", AMBER: "; ".join(self.risks) or "see evidence",
                            RED: "; ".join(self.wait_for) or "see evidence",
                            NOT_ASSESSED: (f"{len(self.gaps)} check(s) could not run"
                                           if self.gaps else "not assessed")}[self.rating]
        return self

    def to_json(self) -> dict:
        d = asdict(self)
        d.pop("_levels", None)
        return d


# --------------------------------------------------------------------------- #
# configuration: project/readiness.yml
# --------------------------------------------------------------------------- #


@dataclass
class Area:
    name: str
    labels: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)


@dataclass
class ComponentRepo:
    name: str
    path: Path | None = None
    github: str | None = None


@dataclass
class Config:
    source: Path | None = None
    generator_repo: str | None = None
    changelog: str = "CHANGELOG.md"
    generator_path: Path | None = None
    areas: dict[str, Area] = field(default_factory=dict)
    component_repos: list[ComponentRepo] = field(default_factory=list)
    blocking_label: str = "blocked"
    specs_repo_path: Path | None = None
    notes: list[str] = field(default_factory=list)


def _set(value) -> str | None:
    """A configured string, or None while it is empty or still marked TODO(project)."""
    if value is None:
        return None
    text = str(value).strip()
    return None if not text or _TODO in text else text


def _strings(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [s for s in (_set(v) for v in value) if s]


def load_config(state_root: Path) -> Config:
    """`project/readiness.yml`, as far as it is filled in. A missing file, a value still marked
    `TODO(project)`, or a malformed section leaves that part unset and adds a note."""
    path = state_root / CONFIG
    cfg = Config()
    if not path.is_file():
        cfg.notes.append(f"{CONFIG} is missing (run `specfuse pm upgrade` to seed it); "
                         "the checks that need it are not assessed")
        return cfg
    cfg.source = path
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        cfg.notes.append(f"{CONFIG} is not valid YAML ({exc}); treated as empty")
        return cfg
    if not isinstance(data, dict):
        cfg.notes.append(f"{CONFIG} is not a mapping; treated as empty")
        return cfg

    def local(value) -> Path | None:
        text = _set(value)
        if not text:
            return None
        p = Path(text).expanduser()
        return p if p.is_absolute() else (state_root / p)

    gen = data.get("generator") if isinstance(data.get("generator"), dict) else {}
    cfg.generator_repo = _set(gen.get("repo"))
    cfg.changelog = _set(gen.get("changelog")) or "CHANGELOG.md"
    cfg.generator_path = local(gen.get("path"))

    areas = data.get("areas")
    if isinstance(areas, dict):
        for name, spec in areas.items():
            if not _set(name):
                continue
            spec = spec if isinstance(spec, dict) else {}
            cfg.areas[str(name)] = Area(str(name), _strings(spec.get("labels")),
                                        _strings(spec.get("keywords")))
    elif areas is not None:
        cfg.notes.append(f"{CONFIG}: `areas` is not a mapping; ignored")

    repos = data.get("component_repos")
    if isinstance(repos, list):
        for entry in repos:
            entry = entry if isinstance(entry, dict) else {"github": entry}
            gh, p = _set(entry.get("github")), local(entry.get("path"))
            if gh or p:
                cfg.component_repos.append(ComponentRepo(gh or str(p), p, gh))
    elif repos is not None:
        cfg.notes.append(f"{CONFIG}: `component_repos` is not a list; ignored")

    cfg.blocking_label = _set(data.get("blocking_label")) or "blocked"
    specs = data.get("specs") if isinstance(data.get("specs"), dict) else {}
    cfg.specs_repo_path = local(specs.get("path"))
    return cfg


# --------------------------------------------------------------------------- #
# GitHub (read only, through gh)
# --------------------------------------------------------------------------- #


class GitHub:
    """The few reads the checks need. Every method raises `drift.GhError` when GitHub cannot
    be asked; tests substitute an object with the same methods."""

    def _gh(self, *args: str) -> str:
        try:
            r = subprocess.run(["gh", *args],  # noqa: S603,S607 — fixed argv
                               capture_output=True, text=True, check=False)
        except FileNotFoundError as exc:
            raise drift.GhError("gh is not installed") from exc
        if r.returncode != 0:
            raise drift.GhError(r.stderr.strip() or f"gh {' '.join(args[:2])} failed")
        return r.stdout

    def issues(self, slug: str, *, label: str | None = None,
               search: str | None = None) -> list[dict]:
        """Open issues of `slug` with the label, or matching the search."""
        args = ["issue", "list", "-R", slug, "--state", "open", "--limit", "200",
                "--json", "number,title,url,labels"]
        if label:
            args += ["--label", label]
        if search:
            args += ["--search", search]
        try:
            out = json.loads(self._gh(*args) or "[]")
        except json.JSONDecodeError as exc:
            raise drift.GhError(f"gh issue list -R {slug} returned invalid JSON") from exc
        return out if isinstance(out, list) else []

    def latest_release(self, slug: str) -> dict | None:
        """`{tag, url}` of the latest release, or None when there is none."""
        try:
            out = json.loads(self._gh("api", f"repos/{slug}/releases/latest") or "{}")
        except drift.GhError as exc:
            if "404" in str(exc) or "Not Found" in str(exc):
                return None
            raise
        except json.JSONDecodeError as exc:
            raise drift.GhError(f"releases/latest of {slug} returned invalid JSON") from exc
        if not isinstance(out, dict) or not out.get("tag_name"):
            return None
        return {"tag": out["tag_name"], "url": out.get("html_url")}

    def file(self, slug: str, path: str, ref: str | None = None) -> str:
        return drift.gh_read_file(slug, path, ref)

    def open_prs(self, slug: str) -> list[dict]:
        return drift.gh_list_open_prs(slug)


# --------------------------------------------------------------------------- #
# readers
# --------------------------------------------------------------------------- #


def version_tuple(text: str | None) -> tuple[int, int, int] | None:
    m = _VERSION.search(text or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


@dataclass
class Changelog:
    unreleased: dict[str, list[str]] = field(default_factory=dict)
    newest: str | None = None
    newest_sections: dict[str, list[str]] = field(default_factory=dict)


def parse_changelog(text: str) -> Changelog:
    """The `## [Unreleased]` section and the newest release's subsections, as bullet entries
    per `### ` subsection (lower-cased). Stops at the second release heading, so a large
    changelog is not walked past what is read."""
    out = Changelog()
    target: dict[str, list[str]] | None = None
    sub: str | None = None
    for line in text.splitlines():
        m = _RELEASE_HEADING.match(line)
        if m and not line.startswith("###"):
            name = m.group(1)
            if name.lower() == "unreleased":
                target = out.unreleased
            elif out.newest is None:
                out.newest = name
                target = out.newest_sections
            else:
                break
            sub = None
            continue
        if target is None:
            continue
        if line.startswith("### "):
            sub = line[4:].strip().lower()
            target.setdefault(sub, [])
            continue
        if sub is None:
            continue
        stripped = line.strip()
        if re.match(r"^[-*]\s+", stripped) and not line.startswith(("  ", "\t")):
            target[sub].append(re.sub(r"^[-*]\s+", "", stripped))
        elif stripped and target[sub] and line.startswith((" ", "\t")):
            target[sub][-1] += " " + stripped  # a wrapped or nested line
    return out


def _entries(sections: dict[str, list[str]], *names: str) -> list[str]:
    return [e for sub, items in sections.items() if any(n in sub for n in names) for e in items]


def mentions(text: str, area: Area) -> bool:
    words = area.keywords or [area.name]
    return any(re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text, re.IGNORECASE)
               for w in words)


def _short(text: str, n: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],  # noqa: S603,S607 — fixed argv
                          capture_output=True, text=True, check=False)


def _is_repo(path: Path | None) -> bool:
    return bool(path) and path.is_dir() and _git(path, "rev-parse", "--git-dir").returncode == 0


def read_committed(repo: Path, rel: str) -> str | None:
    """`rel` as committed at the repo's `origin/main` (else HEAD), else its working-tree copy
    when the directory is not a git repo."""
    if _is_repo(repo):
        r = _git(repo, "show", f"{drift.stamp_ref(repo)}:{rel}")
        return r.stdout if r.returncode == 0 else None
    p = repo / rel
    return p.read_text(encoding="utf-8") if p.is_file() else None


def parse_roadmap(text: str) -> list[dict]:
    """Rows of every markdown table in a loop roadmap that has a Status column, as
    `{id, title, status}`. Tolerant: columns are found by header name (`ID`, `Title`,
    `Status`), cells may carry backticks, bold or links, and rows that do not fit are skipped."""
    rows: list[dict] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        header = _cells(lines[i])
        if header and i + 1 < len(lines) and re.match(r"^\s*\|?[\s:|-]+\|?\s*$", lines[i + 1]) \
                and "-" in lines[i + 1]:
            names = [_plain(h).lower() for h in header]
            st = next((k for k, h in enumerate(names) if "status" in h), None)
            if st is None:
                i += 1
                continue
            idc = next((k for k, h in enumerate(names) if h == "id" or h.endswith(" id")
                        or h.startswith("id ")), 0)
            tc = next((k for k, h in enumerate(names) if "title" in h or "name" in h), None)
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = _cells(lines[i])
                if len(cells) > max(st, idc, tc if tc is not None else 0):
                    rows.append({"id": _plain(cells[idc]),
                                 "title": _plain(cells[tc]) if tc is not None else "",
                                 "status": _plain(cells[st]).lower()})
                i += 1
            continue
        i += 1
    return rows


def _cells(line: str) -> list[str]:
    s = line.strip()
    if not s.startswith("|"):
        return []
    return [c.strip() for c in s.strip("|").split("|")]


def _plain(cell: str) -> str:
    cell = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", cell)
    return cell.replace("`", "").replace("*", "").strip()


def _topo_order(graph: list[dict]) -> list[str]:
    """Feature ids in dependency order, keeping the registry's order among ready ones."""
    ids = [str(e.get("id")) for e in graph if isinstance(e, dict) and e.get("id")]
    deps = {str(e.get("id")): [str(d) for d in (e.get("depends_on") or []) if str(d) in ids]
            for e in graph if isinstance(e, dict) and e.get("id")}
    done: list[str] = []
    while len(done) < len(ids):
        ready = [i for i in ids if i not in done and all(d in done for d in deps[i])]
        if not ready:  # a cycle: keep the rest in registry order
            done += [i for i in ids if i not in done]
            break
        done.append(ready[0])
    return done


def _feature_sections(text: str) -> dict[str, str]:
    """`F03` -> the text under a `## Feature F03 …` (or `## Task T03 …`) heading."""
    out: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        m = _FEATURE_HEADING.match(line)
        if m:
            current = m.group(1).upper()
            out.setdefault(current, []).append(line)
        elif line.startswith("## "):
            current = None
        elif current is not None:
            out[current].append(line)
    return {k: "\n".join(v) for k, v in out.items()}


def human_signals(text: str) -> list[str]:
    found = ["type: human"] if _HUMAN_TYPE.search(text) else []
    return found + [k for k, rx in HUMAN_KEYWORDS.items() if re.search(rx, text, re.IGNORECASE)]


def _blocked_by_items(value) -> list[str]:
    """Unresolved entries of a `blocked_by` list, read defensively: strings, or objects naming
    the blocker in one of several keys; an object whose status says resolved is skipped."""
    if value is None:
        return []
    if not isinstance(value, list):
        value = [value]
    out = []
    for item in value:
        if isinstance(item, dict):
            state = str(item.get("status") or item.get("state") or "").lower()
            if state in _RESOLVED or item.get("resolved") is True:
                continue
            name = next((str(item[k]) for k in ("summary", "what", "title", "description",
                                                  "issue", "ref", "id", "url") if item.get(k)),
                        json.dumps(item, sort_keys=True, default=str))
            kind = item.get("kind") or item.get("type")
            out.append(f"{name} ({kind})" if kind else name)
        elif item is not None and str(item).strip():
            out.append(str(item).strip())
    return out


# --------------------------------------------------------------------------- #
# the context the dimensions read
# --------------------------------------------------------------------------- #


@dataclass
class Context:
    stage: str
    state_root: Path
    config: Config
    repos: list[ComponentRepo]
    areas: list[Area]
    initiative: str | None = None
    registry: dict | None = None
    registry_body: str = ""
    plan_text: str = ""
    github: GitHub | None = None
    specs_repo_path: Path | None = None
    notes: list[str] = field(default_factory=list)

    def target_slugs(self) -> list[str]:
        slugs = [r.github for r in self.repos if r.github]
        for s in (self.registry or {}).get("involved_repos") or []:
            if s not in slugs:
                slugs.append(s)
        return slugs


def _issue_ref(slug: str, issue: dict) -> str:
    return f"{slug}#{issue.get('number')}"


def _labels(issue: dict) -> list[str]:
    return [lb.get("name", "") if isinstance(lb, dict) else str(lb)
            for lb in issue.get("labels") or []]


def _sampled(items: list, n: int = SAMPLE) -> tuple[list, int]:
    return items[:n], max(0, len(items) - n)


# --------------------------------------------------------------------------- #
# a. toolchain
# --------------------------------------------------------------------------- #


def _changelog_text(ctx: Context, d: Dimension) -> str | None:
    cfg = ctx.config
    if cfg.generator_path is not None:
        p = cfg.generator_path / cfg.changelog
        if p.is_file():
            return p.read_text(encoding="utf-8")
        d.gap(f"no {cfg.changelog} in the generator clone {cfg.generator_path}")
        return None
    if cfg.generator_repo is None:
        return None
    if ctx.github is None:
        d.gap("generator CHANGELOG not read (pass --github, or set generator.path to a "
              "local clone)")
        return None
    try:
        return ctx.github.file(cfg.generator_repo, cfg.changelog)
    except drift.GhError as exc:
        d.gap(f"generator CHANGELOG not read ({exc})")
        return None


def _pins(ctx: Context) -> dict[str, list[str]]:
    """generatorVersion -> the repos whose stamps record it."""
    pins: dict[str, list[str]] = {}
    for repo in ctx.repos:
        if not _is_repo(repo.path):
            continue
        try:
            groups = drift.read_stamps(repo.path, drift.stamp_ref(repo.path))
        except drift.UsageError:
            continue
        for g in groups:
            if g.generator_version:
                names = pins.setdefault(str(g.generator_version), [])
                if repo.name not in names:
                    names.append(repo.name)
    return pins


def assess_toolchain(ctx: Context) -> Dimension:
    d = Dimension("toolchain", "Toolchain")
    cfg = ctx.config
    gen = cfg.generator_repo
    if gen is None and cfg.generator_path is None:
        d.gap(f"{CONFIG} names no generator repo (generator.repo)")
    if not ctx.areas:
        d.gap("no area requested (pass --area): generator issues and changelog entries "
              "were not matched to the initiative's needs")

    # pinned version
    pins = _pins(ctx)
    pinned = sorted(pins, key=lambda v: version_tuple(v) or (0, 0, 0))
    lowest = pinned[0] if pinned else None
    if pinned:
        d.ok("pinned generator version: " + ", ".join(
            f"{v} ({', '.join(pins[v])})" for v in pinned))
    else:
        d.gap("pinned generator version unknown (no specfuse-stamp.*.json in the component "
              "repos' local clones)")

    # changelog
    changelog = None
    text = _changelog_text(ctx, d)
    if text is not None:
        changelog = parse_changelog(text)
        d.ok(f"generator CHANGELOG read: newest release {changelog.newest or '(none)'}")

    # latest release
    latest, latest_url = None, None
    if gen and ctx.github is not None:
        try:
            rel = ctx.github.latest_release(gen)
            if rel:
                latest, latest_url = rel["tag"], rel.get("url")
        except drift.GhError as exc:
            d.gap(f"latest generator release not read ({exc})")
    if latest is None and changelog and changelog.newest:
        latest = changelog.newest
    if latest and lowest:
        lv, pv = version_tuple(latest), version_tuple(lowest)
        if lv and pv and lv[:2] > pv[:2]:
            d.amber(f"the latest generator release is {latest}; pinned {lowest}", latest_url,
                    risk=f"the generator pin {lowest} is behind the latest minor {latest}")
        elif lv and pv:
            d.ok(f"the latest generator release is {latest}; pinned {lowest}", latest_url)
    elif latest:
        d.ok(f"the latest generator release is {latest}", latest_url)

    pin_v = version_tuple(lowest)
    newest_v = version_tuple(changelog.newest) if changelog else None
    for area in ctx.areas:
        # changelog entries that mention the area
        if changelog is not None:
            for e in _entries(changelog.unreleased, "breaking"):
                if mentions(e, area):
                    d.red(f"[{area.name}] unreleased breaking change: {_short(e)}",
                          wait=f"the generator's announced breaking change in {area.name} "
                               f"(unreleased: {_short(e, 80)})")
            for e in _entries(changelog.newest_sections, "known issue"):
                if not mentions(e, area):
                    continue
                if re.search(r"\bbreak(?:ing|s)?\b", e, re.IGNORECASE):
                    d.red(f"[{area.name}] {changelog.newest} known issue announces a breaking "
                          f"change: {_short(e)}",
                          wait=f"the breaking change in {area.name} the generator announced in "
                               f"{changelog.newest} (or plan to absorb it)")
                else:
                    d.amber(f"[{area.name}] {changelog.newest} known issue: {_short(e)}",
                            risk=f"a known generator issue in {area.name}")
            for e in _entries(changelog.newest_sections, "breaking"):
                if not mentions(e, area):
                    continue
                if pin_v is None or newest_v is None:
                    d.amber(f"[{area.name}] {changelog.newest} breaking change (the pin is "
                            f"unknown): {_short(e)}",
                            risk=f"{changelog.newest} breaks {area.name}; the pin is unknown")
                elif pin_v < newest_v:
                    d.red(f"[{area.name}] {changelog.newest} breaks it and the pin {lowest} is "
                          f"behind: {_short(e)}",
                          wait=f"the move of the generator pin to {changelog.newest}, which "
                               f"breaks {area.name}")
                else:
                    d.ok(f"[{area.name}] {changelog.newest} breaking change, already absorbed "
                         f"by the pin {lowest}: {_short(e)}")
        # open generator issues
        if gen is None:
            continue
        if ctx.github is None:
            d.gap("open generator issues not checked (pass --github)")
            continue
        found: dict[int, dict] = {}
        try:
            for label in area.labels:
                for issue in ctx.github.issues(gen, label=label):
                    found.setdefault(issue.get("number"), issue)
            for word in area.keywords:
                for issue in ctx.github.issues(gen, search=f"{word} in:title"):
                    found.setdefault(issue.get("number"), issue)
        except drift.GhError as exc:
            d.gap(f"open generator issues in {area.name} not checked ({exc})")
            continue
        issues = sorted(found.values(), key=lambda i: i.get("number") or 0)
        if not issues:
            d.ok(f"[{area.name}] no open generator issue")
        shown, more = _sampled(issues)
        for issue in issues:
            severe = [lb for lb in _labels(issue) if lb in SEVERE_LABELS]
            if severe:
                d.red(f"[{area.name}] {_issue_ref(gen, issue)} ({severe[0]}): "
                      f"{_short(issue.get('title') or '')}", issue.get("url"),
                      wait=f"{_issue_ref(gen, issue)}, a {severe[0]} generator bug in "
                           f"{area.name}")
            elif issue in shown:
                d.amber(f"[{area.name}] {_issue_ref(gen, issue)}: "
                        f"{_short(issue.get('title') or '')}", issue.get("url"),
                        risk=f"open generator issues in {area.name}")
        if more:
            d.amber(f"[{area.name}] and {more} more open generator issue(s)",
                    risk=f"open generator issues in {area.name}")
    return d.finish()


# --------------------------------------------------------------------------- #
# b. concurrent work
# --------------------------------------------------------------------------- #


def assess_concurrent(ctx: Context) -> Dimension:
    d = Dimension("concurrent", "Concurrent work")
    if not ctx.repos:
        d.gap(f"no component repo (pass --repo, or list component_repos in {CONFIG})")

    for repo in ctx.repos:
        if repo.path is None:
            d.gap(f"{repo.name}: no local clone, its loop roadmap was not read")
            continue
        text = read_committed(repo.path, ".specfuse/roadmap.md")
        if text is None:
            d.ok(f"{repo.name}: no .specfuse/roadmap.md")
            continue
        active = [r for r in parse_roadmap(text) if r["status"] == "active"]
        if not active:
            d.ok(f"{repo.name}: no active roadmap feature")
        for row in active:
            d.amber(f"{repo.name}: {row['id']} {row['title']} is active".rstrip(),
                    risk=f"active work in {repo.name} ({row['id']}) may rewrite code the "
                         "initiative needs")

    for repo in ctx.repos:
        if not repo.github:
            continue
        if ctx.github is None:
            d.gap("open regeneration PRs not checked (pass --github)")
            break
        try:
            prs = drift.regeneration_prs(ctx.github.open_prs(repo.github))
        except drift.GhError as exc:
            d.gap(f"{repo.github}: open PRs not checked ({exc})")
            continue
        if not prs:
            d.ok(f"{repo.github}: no open regeneration PR")
        for pr in prs:
            stamps = drift.stamp_paths(pr)
            what = ""
            try:
                data = drift.parse_stamp(ctx.github.file(repo.github, stamps[0],
                                                         drift.pr_head(pr)))
                if data:
                    what = (f" at specsCommit {str(data.get('specsCommit') or '?')[:12]} "
                            f"by {data.get('generatorVersion') or '?'}")
            except drift.GhError:
                pass
            branch = f" (branch {pr['headRefName']})" if pr.get("headRefName") else ""
            d.amber(f"{repo.github}#{pr.get('number')}{branch} regenerates {len(stamps)} "
                    f"group(s){what}: {_short(pr.get('title') or '')}", pr.get("url"),
                    risk=f"an open regeneration in {repo.github} (#{pr.get('number')}): "
                         "consume it rather than regenerate (`specfuse pm drift check "
                         "--covered-by-open-prs`)")

    slugs = set(ctx.target_slugs())
    if not slugs:
        d.gap("no target repo is known, so other initiatives were not compared")
    else:
        hits = 0
        for path in status.registries(ctx.state_root):
            if path.stem == ctx.initiative:
                continue
            try:
                fm, _ = status.read_registry(path)
            except (ValueError, yaml.YAMLError):
                continue
            if fm.get("state") not in ACTIVE_INITIATIVE_STATES:
                continue
            shared = sorted(slugs & set(fm.get("involved_repos") or []))
            if shared:
                hits += 1
                d.amber(f"{path.stem} is {fm.get('state')} on {', '.join(shared)}",
                        risk=f"{path.stem} is delivering on the same repos ({', '.join(shared)})")
        if not hits:
            d.ok("no other initiative is generating or in progress on the same repos")
    return d.finish()


# --------------------------------------------------------------------------- #
# c. upstream blockers
# --------------------------------------------------------------------------- #


def assess_blockers(ctx: Context) -> Dimension:
    d = Dimension("blockers", "Upstream blockers")
    label = ctx.config.blocking_label
    slugs = ctx.target_slugs()
    if not slugs:
        d.gap("no target repo is known, so blocking issues were not looked for")
    elif ctx.github is None:
        d.gap(f"open `{label}` issues not checked (pass --github)")
    else:
        for slug in slugs:
            try:
                issues = ctx.github.issues(slug, label=label)
            except drift.GhError as exc:
                d.gap(f"{slug}: `{label}` issues not checked ({exc})")
                continue
            if not issues:
                d.ok(f"{slug}: no open `{label}` issue")
            shown, more = _sampled(issues)
            for issue in shown:
                d.amber(f"{_issue_ref(slug, issue)} ({label}): {_short(issue.get('title') or '')}",
                        issue.get("url"), risk=f"open `{label}` issues in {slug}")
            if more:
                d.amber(f"{slug}: and {more} more open `{label}` issue(s)",
                        risk=f"open `{label}` issues in {slug}")
    if ctx.registry is not None:
        step = ctx.registry.get("next_step")
        items = _blocked_by_items(step.get("blocked_by")) if isinstance(step, dict) else []
        for item in items:
            d.red(f"{ctx.initiative} next_step is blocked by: {_short(item)}", wait=item)
        if isinstance(step, dict) and "blocked_by" in step and not items:
            d.ok(f"{ctx.initiative} next_step lists no open blocker")
    return d.finish()


# --------------------------------------------------------------------------- #
# d. resources
# --------------------------------------------------------------------------- #


def assess_resources(ctx: Context) -> Dimension:
    """Shared execution resources the features declare (`resources:` on their registry
    entries, #209) and who holds them now (`resources.assess`).

    Plan stage only, with an initiative. Not assessed (and not counted) at pick stage, when no
    feature declares a resource, or when the project has no `project/resources.yml`. Amber
    when two features of the plan contend for a resource with no `depends_on` path between
    them (one side exclusive: the runner will make one wait), or when another running feature
    already holds one the plan needs. Green when every declared resource is free.

    Check commands are not run: readiness never runs project commands, and no readiness flag
    asks for it (`--github` is about the network). Holders outside the orchestrator are the
    runner's to see, before each start."""
    from specfuse.orchestrator import resources

    d = Dimension("resources", "Resources", in_recommendation=False)
    if ctx.stage != "plan":
        return d.finish("not assessed at pick stage: the features are not planned yet")
    if not ctx.initiative or ctx.registry is None:
        return d.finish("not assessed: no initiative registry to read")
    if not (ctx.state_root / resources.RESOURCES_FILE).is_file():
        return d.finish(f"not assessed: no {resources.RESOURCES_FILE.as_posix()}")
    try:
        verdicts = resources.assess(ctx.state_root, ctx.initiative)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        d.gap(f"resource declarations not read ({exc})")
        return d.finish()
    if not verdicts:
        return d.finish("not assessed: no feature declares a resource")

    d.in_recommendation = True
    seen_pairs: set[tuple[str, str, str]] = set()
    for v in verdicts:
        needs = ", ".join(f"{n['name']} ({n['mode']})" for n in v["needs"])
        held = [c for c in v["conflicts"] if c["kind"] == "internal"]
        for c in held:
            d.amber(f"{v['feature']} needs {c['resource']} ({c['mode']}), held now by {c['holder']} "
                    f"({c.get('holder_mode')})",
                    risk=f"{c['resource']} is held by {c['holder']}: {v['feature']} will wait for it")
        for c in v["contenders"]:
            pair = tuple(sorted((v["feature"], c["feature"]))) + (c["resource"],)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            d.amber(f"{pair[0]} and {pair[1]} both need {c['resource']}, one exclusively, with no "
                    "depends_on path between them",
                    risk=f"{pair[0]} and {pair[1]} contend for {c['resource']}: the runner runs them "
                         "one after the other (add a depends_on edge to make the order explicit)")
        if v["undeclared"]:
            d.ok(f"{v['feature']}: {', '.join(v['undeclared'])} not described in "
                 f"{resources.RESOURCES_FILE.as_posix()} (guarded by claims only)")
        if not held:
            d.ok(f"{v['feature']}: {needs} free now")
    config, _problems = resources.load_config(ctx.state_root)
    probed = sorted({n["name"] for v in verdicts for n in v["needs"]
                     if (config.get(n["name"]) or {}).get("check")})
    if probed:
        d.ok(f"check commands of {', '.join(probed)} not run here: the runner runs them before "
             "each start")
    return d.finish()


# --------------------------------------------------------------------------- #
# e. human load
# --------------------------------------------------------------------------- #


def assess_human_load(ctx: Context) -> Dimension:
    d = Dimension("human_load", "Human load")
    if ctx.stage != "plan":
        d.in_recommendation = False
        return d.finish("assessed at plan stage")
    graph = [e for e in (ctx.registry or {}).get("feature_graph")
             or (ctx.registry or {}).get("task_graph") or [] if isinstance(e, dict)]
    sections = _feature_sections(ctx.plan_text)
    for fid, text in _feature_sections(ctx.registry_body).items():
        sections.setdefault(fid, text)
    if not graph:
        signals = human_signals(ctx.plan_text + "\n" + ctx.registry_body)
        if signals:
            d.amber("the plan mentions human-only work (" + ", ".join(signals) + ") but has no "
                    "feature graph to place it in", risk="human-only steps not yet placed")
        d.gap("no feature graph yet, so where the human steps fall was not assessed")
        return d.finish()

    order = _topo_order(graph)
    by_id = {str(e.get("id")): e for e in graph}
    human: dict[str, list[str]] = {}
    for fid in order:
        signals = human_signals(sections.get(fid, ""))
        if str(by_id[fid].get("type", "")).lower() == "human" and "type: human" not in signals:
            signals.insert(0, "type: human")
        if signals:
            human[fid] = signals
    n = len(order)
    if not human:
        d.ok(f"no human-only step found in the {n} feature(s) of the plan")
        return d.finish()
    for fid, signals in human.items():
        d.ok(f"{fid} (position {order.index(fid) + 1} of {n}): {', '.join(signals)}")
    tail = order[n - math.ceil(n / 3):] if n >= 3 else []
    in_tail = [f for f in human if f in tail]
    if tail and len(in_tail) * 2 > len(human):
        d.amber(f"{len(in_tail)} of {len(human)} feature(s) with human-only steps are in the "
                f"last third of the plan: {', '.join(in_tail)}",
                risk="human-only steps cluster at the end of the plan (" + ", ".join(in_tail)
                     + "): line the person up now or move the steps earlier")
    else:
        d.ok("the human-only steps do not cluster at the end")
    return d.finish()


# --------------------------------------------------------------------------- #
# f. spec readiness
# --------------------------------------------------------------------------- #


def assess_spec(ctx: Context) -> Dimension:
    d = Dimension("spec", "Spec readiness")
    contract = handoff.load_contract(ctx.state_root)
    slug = contract.specs_repo
    if slug is None:
        d.gap("project/specs-handoff-contract.md names no Specs repo, so open spec issues "
              "were not looked for")
    elif ctx.github is None:
        d.gap(f"open `{SPEC_ISSUE_LABEL}` issues not checked (pass --github)")
    else:
        try:
            issues = ctx.github.issues(slug, label=SPEC_ISSUE_LABEL)
        except drift.GhError as exc:
            d.gap(f"open `{SPEC_ISSUE_LABEL}` issues not checked ({exc})")
            issues = None
        if issues is not None:
            mine = [i for i in issues if ctx.initiative
                    and f"initiative:{ctx.initiative}" in _labels(i)]
            relevant = mine if ctx.initiative else issues
            if not relevant:
                d.ok(f"{slug}: no open `{SPEC_ISSUE_LABEL}` issue"
                     + (f" for {ctx.initiative} ({len(issues)} open in all)"
                        if ctx.initiative and issues else ""))
            shown, more = _sampled(relevant)
            for issue in shown:
                d.amber(f"{_issue_ref(slug, issue)}: {_short(issue.get('title') or '')}",
                        issue.get("url"), risk="open questions on the specs side")
            if more:
                d.amber(f"and {more} more open spec issue(s)",
                        risk="open questions on the specs side")
    if ctx.stage == "plan" and ctx.registry is not None:
        source = ctx.registry.get("specs_source")
        if not source:
            d.amber(f"{ctx.initiative} records no handoff manifest (specs_source)",
                    risk="no handoff manifest recorded for the initiative")
        elif ctx.specs_repo_path is None:
            d.gap(f"the handoff manifest {source} was not looked for (pass --specs-repo, or "
                  f"set specs.path in {CONFIG})")
        else:
            text = _manifest(ctx.specs_repo_path, str(source), contract.default_branch)
            if text is None:
                d.red(f"the handoff manifest {source} does not exist in {ctx.specs_repo_path}",
                      wait=f"the handoff manifest {source} to be published")
            else:
                d.ok(f"the handoff manifest {source} exists")
    return d.finish()


def _manifest(specs: Path, rel: str, branch: str | None) -> str | None:
    if _is_repo(specs):
        for ref in ([f"origin/{branch}", branch] if branch else []) + ["origin/main", "HEAD"]:
            r = _git(specs, "show", f"{ref}:{rel}")
            if r.returncode == 0:
                return r.stdout
        return None
    p = specs / rel
    return p.read_text(encoding="utf-8") if p.is_file() else None


# --------------------------------------------------------------------------- #
# the recommendation
# --------------------------------------------------------------------------- #

DIMENSIONS = (assess_toolchain, assess_concurrent, assess_blockers, assess_resources,
              assess_human_load, assess_spec)


def recommend(dims: list[Dimension]) -> dict:
    counted = [d for d in dims if d.in_recommendation]
    risks = [r for d in counted if d.rating in (AMBER, RED) for r in d.risks]
    risks += [f"{d.title} not assessed: {'; '.join(d.gaps) or d.summary}"
              for d in counted if d.rating == NOT_ASSESSED]
    wait_for = [w for d in counted if d.rating == RED for w in (d.wait_for or [d.summary])]
    if wait_for:
        decision = WAIT
    elif risks:
        decision = GO_WITH_RISKS
    else:
        decision = GO
    return {"decision": decision, "risks": list(dict.fromkeys(risks)),
            "wait_for": list(dict.fromkeys(wait_for))}


def build(ctx: Context) -> dict:
    dims = [fn(ctx) for fn in DIMENSIONS]
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stage": ctx.stage,
        "initiative": ctx.initiative,
        "state_root": str(ctx.state_root),
        "config": str(ctx.config.source) if ctx.config.source else None,
        "github": ctx.github is not None,
        "repos": [{"name": r.name, "path": str(r.path) if r.path else None, "github": r.github}
                  for r in ctx.repos],
        "areas": [a.name for a in ctx.areas],
        "dimensions": [d.to_json() for d in dims],
        "recommendation": recommend(dims),
        "notes": ctx.config.notes + ctx.notes,
    }


# --------------------------------------------------------------------------- #
# the command
# --------------------------------------------------------------------------- #


def make_context(state_root: Path, *, stage: str, initiative: str | None = None,
                 repo_paths: list[Path] | None = None, area_names: list[str] | None = None,
                 specs_repo: Path | None = None, github: GitHub | None = None) -> Context:
    """Everything the dimensions read. Raises UsageError on a bad argument."""
    if stage not in STAGES:
        raise UsageError(f"--stage must be one of {', '.join(STAGES)}")
    if stage == "plan" and not initiative:
        raise UsageError("--stage plan needs --initiative")
    cfg = load_config(state_root)
    ctx = Context(stage, state_root, cfg, [], [], initiative=initiative, github=github)
    if initiative:
        reg = state_root / "features" / f"{initiative}.md"
        if not reg.is_file():
            raise UsageError(f"no registry features/{initiative}.md")
        try:
            ctx.registry, ctx.registry_body = status.read_registry(reg)
        except (ValueError, yaml.YAMLError) as exc:
            raise UsageError(f"features/{initiative}.md: {exc}") from exc
        plan = state_root / "features" / f"{initiative}-plan.md"
        ctx.plan_text = plan.read_text(encoding="utf-8") if plan.is_file() else ""

    for name in area_names or []:
        if name not in cfg.areas:
            ctx.notes.append(f"area {name} is not in {CONFIG}; matched by its name only")
        ctx.areas.append(cfg.areas.get(name) or Area(name, [], [name]))

    if repo_paths:
        for p in repo_paths:
            if not _is_repo(p):
                raise UsageError(f"{p} is not a git repo")
            slug = drift.github_slug(p)
            known = next((r for r in cfg.component_repos
                          if r.path and r.path.resolve() == p.resolve()), None)
            gh = slug or (known.github if known else None)
            ctx.repos.append(ComponentRepo(gh or str(p), p, gh))
    else:
        involved = list((ctx.registry or {}).get("involved_repos") or [])
        pool = cfg.component_repos
        if involved:
            pool = [r for r in pool if r.github in involved]
            pool += [ComponentRepo(s, None, s) for s in involved
                     if s not in {r.github for r in pool}]
        for r in pool:
            path = r.path
            if path is not None and not _is_repo(path):
                ctx.notes.append(f"{r.name}: {path} is not a git repo; read from GitHub only")
                path = None
            ctx.repos.append(ComponentRepo(r.name, path, r.github or
                                           (drift.github_slug(path) if path else None)))
    ctx.specs_repo_path = specs_repo or cfg.specs_repo_path
    return ctx


def render_text(report: dict) -> str:
    head = f"readiness: stage {report['stage']}"
    if report["initiative"]:
        head += f", {report['initiative']}"
    head += f"  (config: {report['config'] or 'none'}"
    head += ", github" if report["github"] else ", offline: pass --github for the GitHub checks"
    lines = [head + ")"]
    for note in report["notes"]:
        lines.append(f"note: {note}")
    for d in report["dimensions"]:
        lines.append(f"{d['title']:<18} {d['rating']:<13} {d['summary']}")
        for e in d["evidence"]:
            lines.append(f"  - {e['text']}" + (f"  {e['url']}" if e["url"] else ""))
        for g in d["gaps"]:
            lines.append(f"  not assessed: {g}")
    rec = report["recommendation"]
    lines.append(f"recommendation: {rec['decision']}")
    for w in rec["wait_for"]:
        lines.append(f"  wait for: {w}")
    for r in rec["risks"]:
        lines.append(f"  risk: {r}")
    if rec["decision"] == GO_WITH_RISKS:
        lines.append("  to go ahead, record these risks as accepted in the decision log")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None, *, github: GitHub | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm readiness",
        description="Delivery readiness of an initiative, before it is picked (--stage pick) "
                    "or when its plan is approved (--stage plan): toolchain, concurrent work, "
                    "upstream blockers, resources, human load and spec readiness, each green, "
                    "amber, red or not-assessed, and a recommendation (go, go-with-risks, "
                    "wait). Read only; offline unless --github. Exit 0 on go, 1 on "
                    "go-with-risks or wait, 2 on a usage error.",
    )
    ap.add_argument("--stage", required=True, choices=STAGES,
                    help="pick: before the initiative is chosen; plan: at intake and plan "
                         "approval (needs --initiative)")
    ap.add_argument("--initiative", metavar="INIT", help="the initiative (INIT-YYYY-NNNN)")
    ap.add_argument("--repo", action="append", default=[], metavar="PATH", dest="repos",
                    help="a local clone of a target component repo; repeat for each (default: "
                         "component_repos in project/readiness.yml, narrowed to the "
                         "initiative's involved_repos)")
    ap.add_argument("--area", action="append", default=[], metavar="NAME", dest="areas",
                    help="an area the initiative needs, as named in project/readiness.yml "
                         "(e.g. mcp); repeat for each")
    ap.add_argument("--specs-repo", metavar="PATH",
                    help="a local clone of the specs repo, to find the handoff manifest "
                         "(default: specs.path in project/readiness.yml)")
    ap.add_argument("--state-root", metavar="PATH",
                    help="the orchestration repo (default: discovered)")
    ap.add_argument("--github", action="store_true",
                    help="also read GitHub (gh): generator issues and releases, open PRs, "
                         "blocking and spec issues. Without it those checks are not assessed")
    ap.add_argument("--json", action="store_true", help="print the documented JSON contract")
    args = ap.parse_args(argv)
    try:
        state_root = paths.state_root(args.state_root)
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    gh = (github or GitHub()) if args.github else None
    try:
        ctx = make_context(state_root, stage=args.stage, initiative=args.initiative,
                           repo_paths=[Path(p) for p in args.repos], area_names=args.areas,
                           specs_repo=Path(args.specs_repo) if args.specs_repo else None,
                           github=gh)
    except UsageError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    report = build(ctx)
    if args.json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        sys.stdout.write(render_text(report))
    return 0 if report["recommendation"]["decision"] == GO else 1


if __name__ == "__main__":
    sys.exit(main())
