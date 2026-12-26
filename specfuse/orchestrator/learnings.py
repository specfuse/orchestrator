# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""`specfuse pm learnings`: lessons that recur across component repos (#230).

Each component repo keeps its own loop `.specfuse/LEARNINGS.md`; the orchestration repo
keeps a cross-component one the PM maintains by hand. Nothing reads across the component
logs, so the same lesson is learned separately in each repo, months apart. This command
reads them together and reports:

1. **lessons present in `--min-repos` or more repos**, with the repos and dates;
2. **failures that recurred** in one repo after another repo had already recorded the
   matching lesson;
3. per lesson, a **proposed destination**: the orchestration `LEARNINGS.md`, a
   `shared/rules/` rule distributed to every component, or an upstream issue when the fix
   is a lint or driver change. A proposal only: the PM decides.

Inputs, per component repo. A local clone is read at `origin/<default branch>` through git
(`origin/HEAD`, else `origin/main`, else `origin/master`): committed content, whatever branch
is checked out, as `pm drift check` reads its stamps. Without such a ref the working tree is
read instead, with a warning.

- `.specfuse/LEARNINGS.md` entries: a `## YYYY-MM-DD — rule` heading with its blocks, a
  dated section whose sub-headings are the entries, a tagged bullet (`- [FEAT-…/G1] rule`),
  or any other leaf heading with a body. Fenced code and HTML comments are skipped.
- non-passing `attempt_outcome` events in `.specfuse/features/*/events.jsonl`. Missing
  fields and malformed lines are tolerated and counted.

Method (deterministic: no model call, no network):

- a lesson's *rule line* (heading text, or a bullet's first sentence) is lower-cased, split
  on non-alphanumerics, stripped of stop words, short tokens and numbers, and a plural `s`;
- two lessons match when the weighted Jaccard overlap of those token sets is at least
  `THRESHOLD` with `MIN_SHARED` shared tokens. A token weighs `ln((N + 1) / (n + 1)) + 1`,
  N being the lessons read and n those whose rule line holds the token, so a word every
  lesson uses counts for little and a rare one for much. When both lessons also name the
  same *failure signature* (a snake_case `outcome`, `failure_class` or `failure_signature`
  value seen in the scanned events) the bars drop to `THRESHOLD_SIGNATURE` and
  `MIN_SHARED_SIGNATURE`;
- lessons are taken oldest first and each joins the first cluster whose first lesson it
  matches best, else starts one (no chaining);
- a cluster whose rule lines are all identical was distributed (a scaffold seed, a copied
  rule), not relearned: it is counted apart, and reported only if its failure recurred.

An entry without a date in its heading takes the earlier of the day its first line was
committed (`git blame`) and the day of the last event of the feature its tag names.

Read only: it never writes, fetches or reaches the network, in any repo. Exit 0 when no
lesson is left to promote and nothing recurred, 1 otherwise, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from specfuse.orchestrator import paths

LEARNINGS_FILE = Path(".specfuse") / "LEARNINGS.md"
# Where the loop's curation retires entries: a retired lesson was still recorded.
ARCHIVE_FILE = Path(".specfuse") / "LEARNINGS-archive.md"
FEATURES_DIR = Path(".specfuse") / "features"
ORCHESTRATION_LEARNINGS = "LEARNINGS.md"
WORKING_TREE = "working tree"

THRESHOLD = 0.18           # weighted Jaccard overlap of two rule lines' tokens
THRESHOLD_SIGNATURE = 0.1  # the same, when both lessons name the same failure signature
MIN_SHARED = 4             # tokens two rule lines must share, whatever the ratio
MIN_SHARED_SIGNATURE = 2   # the same, when both lessons name the same failure signature
KEYWORDS = 8               # keywords kept per cluster
KEYWORD_HITS = 3           # cluster keywords a failure must carry to match without a signature
SHARED_RULE_REPOS = 3      # repos from which a lesson is proposed as a shared rule
SAMPLE = 5                 # correlation ids shown per recurrence

ORCHESTRATION, SHARED_RULE, UPSTREAM = "orchestration-learnings", "shared-rule", "upstream-issue"

# A rule line about one of these is about tooling: the fix is a lint or a driver change.
TOOLING = frozenset({"lint", "linter", "driver", "validator", "hook", "preflight", "schema",
                     "scaffold", "harness"})

STOP = frozenset({
    "a", "about", "after", "again", "all", "also", "an", "and", "any", "are", "as", "at", "be",
    "because", "been", "before", "being", "but", "by", "can", "could", "did", "do", "does",
    "doing", "done", "each", "else", "every", "for", "from", "had", "has", "have", "how", "if",
    "in", "into", "is", "it", "its", "just", "may", "might", "more", "most", "must", "need",
    "never", "no", "nor", "not", "of", "off", "on", "once", "one", "only", "or", "other", "our",
    "out", "over", "own", "same", "shall", "should", "so", "some", "such", "than", "that",
    "the", "their", "them", "then", "there", "these", "they", "this", "those", "through", "to",
    "too", "under", "until", "up", "use", "used", "using", "very", "was", "were", "what",
    "when", "where", "which", "while", "who", "why", "will", "with", "without", "would", "you",
    "your",
})

_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^[-*]\s+\[([^\]\n]+)\]\s*(.*)$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_LEAD_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}\s*(?:[—–:-]+\s*)?")
_LEAD_LABEL = re.compile(r"^[A-Z]{1,3}-?\d+\s*[—–:-]+\s*")
_FEATURE = re.compile(r"(?:FEAT|INIT)(?:-[A-Z][A-Z0-9]*)*-\d{4}-\d{4}(?:/F\d+)?")
_SENTENCE = re.compile(r"(?<=[.!?])\s")
_SNAKE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")
_WORD = re.compile(r"[a-z0-9]+")


class UsageError(ValueError):
    pass


@dataclass
class Entry:
    rule: str
    text: str
    line: int
    date: str | None = None
    date_source: str | None = None
    tag: str | None = None
    feature: str | None = None
    repo: str = ""
    file: str = LEARNINGS_FILE.name
    tokens: frozenset = frozenset()
    signatures: frozenset = frozenset()


@dataclass
class Attempt:
    outcome: str
    date: str | None = None
    failure_class: str | None = None
    failure_signature: str | None = None
    correlation_id: str | None = None


@dataclass
class Scan:
    """What one repo's feature event logs hold."""
    feature_folders: int = 0
    event_files: int = 0
    attempts: int = 0
    malformed_lines: int = 0
    attempts_without_outcome: int = 0
    attempts_without_timestamp: int = 0
    failures: list[Attempt] = field(default_factory=list)
    feature_dates: dict[str, str] = field(default_factory=dict)


@dataclass
class Cluster:
    entries: list[Entry]
    id: str = ""
    keywords: list[str] = field(default_factory=list)
    signatures: list[str] = field(default_factory=list)
    in_orchestration: bool = False
    destination: str = ORCHESTRATION
    reason: str = ""

    @property
    def repos(self) -> list[str]:
        return sorted({e.repo for e in self.entries})

    @property
    def first_recorded(self) -> str | None:
        return min((e.date for e in self.entries if e.date), default=None)


# --------------------------------------------------------------------------- #
# text
# --------------------------------------------------------------------------- #


def tokens(text: str) -> frozenset:
    """The normalised token set of a rule line."""
    out = set()
    for w in _WORD.findall(text.lower()):
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        if len(w) < 3 or w.isdigit() or w in STOP:
            continue
        out.add(w)
    return frozenset(out)


def token_weights(entries: list[Entry]) -> dict[str, float]:
    """Inverse document frequency of each token over the rule lines of `entries`."""
    counts: dict[str, int] = {}
    for e in entries:
        for t in e.tokens:
            counts[t] = counts.get(t, 0) + 1
    return {t: math.log((len(entries) + 1) / (n + 1)) + 1 for t, n in counts.items()}


def similarity(a: frozenset, b: frozenset, weights: dict[str, float] | None = None) -> float:
    """Jaccard overlap of two token sets, each token weighted (1 without `weights`; a token
    `weights` does not know weighs as the rarest one could)."""
    if not a or not b:
        return 0.0
    if weights is None:
        return len(a & b) / len(a | b)
    top = max(weights.values(), default=1.0)
    return (sum(weights.get(t, top) for t in a & b) / sum(weights.get(t, top) for t in a | b))


def _score(a: Entry, b: Entry, weights: dict[str, float] | None = None) -> float:
    """How well two lessons match: their overlap when it clears the bars, else 0."""
    signature = bool(a.signatures & b.signatures)
    if len(a.tokens & b.tokens) < (MIN_SHARED_SIGNATURE if signature else MIN_SHARED):
        return 0.0
    sim = similarity(a.tokens, b.tokens, weights)
    return sim if sim >= (THRESHOLD_SIGNATURE if signature else THRESHOLD) else 0.0


def _blank_non_prose(lines: list[str]) -> list[str]:
    """`lines` with fenced code and HTML comments blanked, line numbers kept."""
    out, fence, comment = [], None, False
    for line in lines:
        if comment:
            end = line.find("-->")
            if end < 0:
                out.append("")
                continue
            comment, line = False, line[end + 3:]
        m = _FENCE.match(line)
        if fence:
            if m and m.group(1) == fence:
                fence = None
            out.append("")
            continue
        if m:
            fence = m.group(1)
            out.append("")
            continue
        while "<!--" in line:
            start = line.index("<!--")
            end = line.find("-->", start)
            if end < 0:
                comment, line = True, line[:start]
                break
            line = line[:start] + line[end + 3:]
        out.append(line)
    return out


def _feature(*texts: str | None) -> str | None:
    for text in texts:
        m = _FEATURE.search(text or "")
        if m:
            return m.group(0)
    return None


def parse_learnings(text: str) -> list[Entry]:
    """The lessons of one `LEARNINGS.md`, in file order."""
    lines = _blank_non_prose(text.splitlines())
    # (level, title, line index); a virtual root holds what precedes the first heading
    heads = [(0, "", -1)] + [(len(m.group(1)), m.group(2), i)
                             for i, line in enumerate(lines) if (m := _HEADING.match(line))]
    entries: list[Entry] = []
    ancestors: list[tuple[int, str]] = []  # (level, title) of the enclosing headings
    for n, (level, title, at) in enumerate(heads):
        nxt = heads[n + 1] if n + 1 < len(heads) else None
        end = nxt[2] if nxt else len(lines)
        body = lines[at + 1:end]
        while ancestors and ancestors[-1][0] >= level:
            ancestors.pop()
        above = [t for _, t in reversed(ancestors)]  # nearest first
        ancestors.append((level, title))
        inherited = next((m.group(1) for t in above if (m := _DATE.search(t))), None)
        own = _DATE.search(title)
        date = own.group(1) if own else inherited

        bullets = _bullets(body, at + 1)
        has_child = bool(nxt and nxt[0] > level)
        first = bullets[0][2] - (at + 1) if bullets else len(body)
        prose = "\n".join(body[:first]).strip()
        # A dated heading with prose of its own is a lesson; bullets after it are other
        # lessons and do not take its date. With bullets straight under it, it is a section.
        is_entry = level >= 2 and not has_child and bool(
            (own and prose) if bullets else (own or prose))
        for tag, btext, line in bullets:
            found = _DATE.search(tag)
            bdate = found.group(1) if found else (inherited if is_entry else date)
            entries.append(Entry(rule=_SENTENCE.split(btext, maxsplit=1)[0].strip(), text=btext,
                                 line=line + 1, date=bdate,
                                 date_source="heading" if bdate else None, tag=tag,
                                 feature=_feature(tag, btext) if is_entry
                                 else _feature(tag, title, *above, btext)))
        rule = _LEAD_LABEL.sub("", _LEAD_DATE.sub("", title)).strip()
        if not is_entry or not rule:
            continue
        entries.append(Entry(rule=rule, text=f"{rule}\n{prose}".strip(), line=at + 1, date=date,
                             date_source="heading" if date else None,
                             feature=_feature(title, *above, prose)))
    entries.sort(key=lambda e: e.line)
    return entries


def _bullets(body: list[str], offset: int) -> list[tuple[str, str, int]]:
    """Tagged top-level bullets in a heading's body: (tag, text, line index)."""
    found: list[tuple[str, list[str], int]] = []
    for i, line in enumerate(body):
        m = _BULLET.match(line)
        if m:
            found.append((m.group(1).strip(), [m.group(2)], offset + i))
        elif found:
            found[-1][1].append(line.strip())
    return [(tag, " ".join(" ".join(parts).split()), line) for tag, parts, line in found]


# --------------------------------------------------------------------------- #
# events
# --------------------------------------------------------------------------- #


def _day(value: object) -> str | None:
    m = _DAY.match(value) if isinstance(value, str) else None
    return m.group(0) if m else None


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["git", "-C", str(repo), *args],  # noqa: S603,S607 — fixed argv
                              capture_output=True, text=True, check=False, errors="replace")
    except OSError:
        return None


def default_ref(repo: Path) -> str | None:
    """`origin/<default branch>` of the clone at `repo`: what `origin/HEAD` points at, else
    `origin/main`, else `origin/master`. None when `repo` is not the root of a clone or has
    none of them."""
    top = _git(repo, "rev-parse", "--show-toplevel")
    if not top or top.returncode != 0 or Path(top.stdout.strip()).resolve() != repo.resolve():
        return None
    head = _git(repo, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    named = [head.stdout.strip()] if head and head.returncode == 0 and head.stdout.strip() else []
    for ref in [*named, "origin/main", "origin/master"]:
        found = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        if found and found.returncode == 0:
            return ref
    return None


@dataclass
class Tree:
    """A component repo's files: at `ref` through git (committed content, whatever is checked
    out), or the working tree when `ref` is None."""
    repo: Path
    ref: str | None = None

    def read(self, rel: Path) -> str | None:
        """The text of `rel`, or None when it is not there."""
        if self.ref is None:
            try:
                return (self.repo / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                return None
        shown = _git(self.repo, "show", f"{self.ref}:{rel.as_posix()}")
        return shown.stdout if shown and shown.returncode == 0 else None

    def event_logs(self) -> tuple[int, list[tuple[str, Path]]]:
        """How many feature folders there are, and (folder name, events.jsonl path) of each
        that has a log, by folder name."""
        if self.ref is None:
            root = self.repo / FEATURES_DIR
            folders = sorted(p.name for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
            logs = [f for f in folders if (root / f / "events.jsonl").is_file()]
        else:
            listed = _git(self.repo, "ls-tree", "-r", "--name-only", "-z", self.ref, "--",
                          FEATURES_DIR.as_posix() + "/")
            names = listed.stdout.split("\0") if listed and listed.returncode == 0 else []
            depth = len(FEATURES_DIR.parts)
            parts = [Path(n).parts[depth:] for n in names if n]
            folders = sorted({p[0] for p in parts if len(p) > 1})
            logs = sorted(p[0] for p in parts if len(p) == 2 and p[1] == "events.jsonl")
        return len(folders), [(f, FEATURES_DIR / f / "events.jsonl") for f in logs]


def read_events(source: Path | Tree) -> Scan:
    """The non-passing attempts of every feature folder of a repo, and what could not be read."""
    tree = source if isinstance(source, Tree) else Tree(source)
    scan = Scan()
    scan.feature_folders, logs = tree.event_logs()
    for folder, log in logs:
        scan.event_files += 1
        folder_feature = _FEATURE.match(folder)
        raw = tree.read(log)
        if raw is None:
            scan.malformed_lines += 1
            continue
        for line in raw.splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                event = None
            if not isinstance(event, dict):
                scan.malformed_lines += 1
                continue
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}

            def get(key: str, event=event, payload=payload) -> object:
                return payload[key] if key in payload else event.get(key)

            date = next((d for k in ("timestamp", "ts", "at", "time") if (d := _day(get(k)))), None)
            corr = _text(event.get("correlation_id"))
            if date:
                keys = {folder_feature.group(0)} if folder_feature else set()
                m = _FEATURE.match(corr or "")
                if m:
                    keys |= {m.group(0), m.group(0).split("/")[0]}
                for key in keys:
                    if date > scan.feature_dates.get(key, ""):
                        scan.feature_dates[key] = date
            kind = event.get("event_type") or event.get("event") or event.get("type")
            if kind != "attempt_outcome":
                continue
            scan.attempts += 1
            outcome = _text(get("outcome"))
            if not outcome:
                scan.attempts_without_outcome += 1
                continue
            if not date:
                scan.attempts_without_timestamp += 1
            if outcome == "passed":
                continue
            scan.failures.append(Attempt(outcome=outcome, date=date,
                                         failure_class=_text(get("failure_class")),
                                         failure_signature=_text(get("failure_signature")),
                                         correlation_id=corr))
    return scan


def signature_keys(a: Attempt) -> set[str]:
    """The failure signatures an attempt carries: snake_case names among its outcome,
    failure class and failure signature (`failed`, `tests` and free text are not)."""
    return {v for v in (a.outcome, a.failure_class, a.failure_signature) if v and _SNAKE.match(v)}


# --------------------------------------------------------------------------- #
# dates
# --------------------------------------------------------------------------- #


def blame_dates(repo: Path, rel: Path, ref: str | None = None) -> dict[int, str]:
    """Line number -> the day that line was committed (at `ref`, else in the working tree),
    or {} when git cannot say."""
    r = _git(repo, "blame", "--line-porcelain", *([ref] if ref else []), "--", rel.as_posix())
    if r is None:
        return {}
    if r.returncode != 0:
        return {}
    dates: dict[int, str] = {}
    line_no, when, uncommitted = 0, None, False
    for line in r.stdout.splitlines():
        if line.startswith("\t"):
            if when and not uncommitted:
                dates[line_no] = when
            continue
        head, _, rest = line.partition(" ")
        if len(head) == 40 and all(c in "0123456789abcdef" for c in head):
            parts = rest.split()
            line_no = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
            uncommitted, when = set(head) == {"0"}, None
        elif head == "author-time" and rest.strip().isdigit():
            when = datetime.fromtimestamp(int(rest), tz=timezone.utc).strftime("%Y-%m-%d")
    return dates


def date_entries(entries: list[Entry], repo: Path, scan: Scan,
                 rel: Path = LEARNINGS_FILE, ref: str | None = None) -> None:
    """Give each entry without a date the earlier of the day its first line was committed and
    the day of the last event of the feature it names. A reformatting commit makes the first
    late and a lesson added after its feature closed makes the second early; lessons are
    written at a gate's close, so the earlier one is the closer."""
    blame: dict[int, str] | None = None
    for e in entries:
        if e.date:
            continue
        if blame is None:
            blame = blame_dates(repo, rel, ref)
        found = [(d, source) for d, source in (
            (blame.get(e.line), "git-blame"),
            (scan.feature_dates.get(e.feature or ""), "feature-events")) if d]
        if found:
            e.date, e.date_source = min(found)


# --------------------------------------------------------------------------- #
# the analysis
# --------------------------------------------------------------------------- #


def _order(e: Entry) -> tuple:
    return (e.date or "9999-99-99", e.repo, e.line)


def _distributed(c: Cluster) -> bool:
    """Every entry has the same rule line, in two or more repos: the lesson was distributed
    (a scaffold seed, a copied rule), not learned again."""
    return len(c.repos) > 1 and len({" ".join(e.rule.lower().split()) for e in c.entries}) == 1


def cluster(entries: list[Entry], weights: dict[str, float] | None = None) -> list[Cluster]:
    """Greedy, oldest first: an entry joins the cluster whose first entry it matches best."""
    clusters: list[Cluster] = []
    for e in sorted(entries, key=_order):
        best, best_score = None, 0.0
        for c in clusters:
            s = _score(c.entries[0], e, weights)
            if s > best_score:
                best, best_score = c, s
        if best:
            best.entries.append(e)
        else:
            clusters.append(Cluster(entries=[e]))
    return clusters


def _keywords(c: Cluster, weights: dict[str, float] | None = None) -> list[str]:
    counts: dict[str, int] = {}
    for e in c.entries:
        for t in e.tokens:
            counts[t] = counts.get(t, 0) + 1
    shared = [t for t, n in counts.items() if n >= 2]
    rarity = weights or {}
    return sorted(sorted(shared, key=lambda t: (-counts[t], -rarity.get(t, 0.0), t))[:KEYWORDS])


def recurrences(c: Cluster, failures: dict[str, list[Attempt]],
                owners: dict[tuple[str, str], str] | None = None) -> list[dict]:
    """Per repo, the failures matching `c` dated after another repo recorded its lesson.
    With `owners`, a signature counts for `c` only where `c` owns it (`signature_owners`)."""
    out = []
    keywords, signatures = set(c.keywords), set(c.signatures)
    for repo in sorted(failures):
        prior = min(((e.date, e.repo) for e in c.entries if e.date and e.repo != repo),
                    default=None)
        if not prior:
            continue
        hits: list[Attempt] = []
        matched_signatures: set[str] = set()
        by_signature = False
        for a in failures[repo]:
            if not a.date or a.date <= prior[0]:
                continue
            keys = {k for k in signature_keys(a) & signatures
                    if owners is None or owners.get((repo, k)) == c.id}
            if keys:
                matched_signatures |= keys
                by_signature = True
                hits.append(a)
            elif len(tokens(f"{a.failure_class or ''} {a.failure_signature or ''}")
                     & keywords) >= KEYWORD_HITS:
                hits.append(a)
        if not hits:
            continue
        own = min((e.date for e in c.entries if e.date and e.repo == repo), default=None)
        sample = list(dict.fromkeys(a.correlation_id for a in hits if a.correlation_id))[:SAMPLE]
        out.append({"cluster": c.id, "repo": repo, "lesson_repo": prior[1],
                    "lesson_date": prior[0], "own_lesson_date": own, "attempts": len(hits),
                    "first": min(a.date for a in hits), "last": max(a.date for a in hits),
                    "matched_by": "signature" if by_signature else "keywords",
                    "signatures": sorted(matched_signatures), "sample": sample})
    return out


def propose(c: Cluster, recurred: bool) -> tuple[str, str]:
    """Where a recurring lesson belongs, and why. A proposal: the PM decides."""
    if c.signatures:
        return UPSTREAM, ("names a failure the loop already records ("
                          + ", ".join(c.signatures) + "): a lint or driver change can refuse it "
                          "before the attempt")
    tooling = sorted({t for e in c.entries for t in e.tokens & TOOLING})
    about = sum(1 for e in c.entries if e.tokens & TOOLING)
    if about * 2 >= len(c.entries):
        return UPSTREAM, ("the rule is about tooling (" + ", ".join(tooling) + "): the fix is "
                          "a lint or driver change")
    if recurred:
        return SHARED_RULE, ("the failure recurred in a repo after another had recorded the "
                             "lesson: distribute it to every component as a shared rule")
    if len(c.repos) >= SHARED_RULE_REPOS:
        return SHARED_RULE, (f"recorded in {len(c.repos)} repos: distribute it to every "
                             "component as a shared rule")
    return ORCHESTRATION, (f"recorded in {len(c.repos)} repos, no recurrence found: record it "
                           "once in the orchestration LEARNINGS.md")


def signature_owners(clusters: list[Cluster], repos: list[str]) -> dict[tuple[str, str], str]:
    """(failing repo, signature) -> the cluster whose lesson, in another repo, named that
    signature first. Several lessons can name one signature; its failures recurred after the
    first of them, and are reported once, against that one."""
    best: dict[tuple[str, str], tuple] = {}
    for n, c in enumerate(clusters):
        for repo in repos:
            prior = min((e.date for e in c.entries if e.date and e.repo != repo), default=None)
            if not prior:
                continue
            for key in c.signatures:
                rank = (prior, -len(c.repos), n)
                if (repo, key) not in best or rank < best[(repo, key)][0]:
                    best[(repo, key)] = (rank, c.id)
    return {k: v[1] for k, v in best.items()}


def _names(repos: list[Path]) -> list[str]:
    """A short distinct name per repo: its directory name, longer when two share one."""
    resolved = [r.resolve() for r in repos]
    for depth in range(1, max(len(r.parts) for r in resolved) + 1):
        names = ["/".join(r.parts[-depth:]) for r in resolved]
        if len(set(names)) == len(names):
            return names
    raise UsageError("the same repo was given twice")


def analyse(repos: list[Path], *, state_root: Path | None = None, min_repos: int = 2) -> dict:
    """The report `specfuse pm learnings` prints."""
    if min_repos < 1:
        raise UsageError("--min-repos must be 1 or more")
    for r in repos:
        if not r.is_dir():
            raise UsageError(f"{r} is not a directory")
    if state_root is not None and not state_root.is_dir():
        raise UsageError(f"{state_root} is not a directory")

    entries: list[Entry] = []
    failures: dict[str, list[Attempt]] = {}
    summaries = []
    warnings: list[str] = []
    for name, repo in zip(_names(repos), repos, strict=True):
        notes = []
        tree = Tree(repo, default_ref(repo))
        if tree.ref is None:
            warnings.append(f"{name}: no origin/<default branch> to read; read the working "
                            "tree instead, which may be on a feature branch")
        scan = read_events(tree)
        own: list[Entry] = []
        has_log = False
        for rel in (LEARNINGS_FILE, ARCHIVE_FILE):
            text = tree.read(rel)
            if text is None:
                continue
            has_log = has_log or rel == LEARNINGS_FILE
            read = parse_learnings(text)
            date_entries(read, repo, scan, rel, tree.ref)
            for e in read:
                e.file, e.repo, e.tokens = rel.name, name, tokens(e.rule)
            own += read
        if not has_log:
            notes.append(f"no {LEARNINGS_FILE.as_posix()}")
        if not scan.feature_folders:
            notes.append(f"no feature folder under {FEATURES_DIR.as_posix()}/")
        entries += own
        failures[name] = scan.failures
        summaries.append({
            "repo": name, "path": str(repo), "ref": tree.ref or WORKING_TREE,
            "learnings_file": has_log,
            "entries": len(own), "undated_entries": sum(1 for e in own if not e.date),
            "feature_folders": scan.feature_folders, "event_files": scan.event_files,
            "attempts": scan.attempts, "non_passing_attempts": len(scan.failures),
            "malformed_lines": scan.malformed_lines,
            "attempts_without_outcome": scan.attempts_without_outcome,
            "attempts_without_timestamp": scan.attempts_without_timestamp, "notes": notes})

    vocabulary = {k for attempts in failures.values() for a in attempts for k in signature_keys(a)}
    for e in entries:
        low = e.text.lower()
        e.signatures = frozenset(k for k in vocabulary
                                 if re.search(rf"(?<![a-z0-9_]){re.escape(k)}(?![a-z0-9_])", low))

    orchestration: list[Entry] = []
    if state_root is not None and (state_root / ORCHESTRATION_LEARNINGS).is_file():
        orchestration = parse_learnings((state_root / ORCHESTRATION_LEARNINGS)
                                        .read_text(encoding="utf-8", errors="replace"))
        for e in orchestration:
            e.tokens = tokens(e.rule)

    weights = token_weights(entries)
    every = cluster(entries, weights)
    every.sort(key=lambda c: (c.first_recorded or "9999-99-99", _order(c.entries[0])))
    for n, c in enumerate(every):
        c.id = str(n)  # provisional: recurrences() names its cluster
        c.entries.sort(key=_order)
        c.keywords = _keywords(c, weights)
        c.signatures = sorted({k for e in c.entries for k in e.signatures})
    owners = signature_owners(every, sorted(failures))
    all_recurrences = [r for c in every for r in recurrences(c, failures, owners)]
    recurred = {r["cluster"] for r in all_recurrences}
    # reported: recorded in enough repos, or recorded anywhere and the failure recurred elsewhere
    same = [c for c in every if _distributed(c) and c.id not in recurred]
    found = [c for c in every
             if c.id in recurred or (len(c.repos) >= min_repos and not _distributed(c))]
    renamed = {}
    for n, c in enumerate(found, start=1):
        renamed[c.id], c.id = f"C{n:02d}", f"C{n:02d}"
        c.in_orchestration = any(_score(o, e, weights) for o in orchestration for e in c.entries)
    for r in all_recurrences:
        r["cluster"] = renamed[r["cluster"]]
    all_recurrences.sort(key=lambda r: (r["cluster"], r["repo"]))
    for c in found:
        c.destination, c.reason = propose(c, any(r["cluster"] == c.id for r in all_recurrences))
    cross = [c for c in found if len(c.repos) >= min_repos and not _distributed(c)]

    pending = [c for c in found if not c.in_orchestration]
    return {
        "ok": not pending and not all_recurrences,
        "min_repos": min_repos,
        "state_root": str(state_root) if state_root is not None else None,
        "method": {"similarity": "weighted-jaccard", "threshold": THRESHOLD,
                   "threshold_with_shared_signature": THRESHOLD_SIGNATURE,
                   "min_shared_tokens": MIN_SHARED,
                   "min_shared_tokens_with_shared_signature": MIN_SHARED_SIGNATURE,
                   "token_weight": "ln((N+1)/(n+1))+1", "keyword_hits": KEYWORD_HITS},
        "summary": {"entries": len(entries), "clusters": len(cross),
                    "recurrences": len(all_recurrences), "identical": len(same)},
        "repos": summaries,
        "warnings": warnings,
        "clusters": [{
            "id": c.id, "rule": c.entries[0].rule, "repos": c.repos,
            "first_recorded": c.first_recorded, "keywords": c.keywords,
            "signatures": c.signatures, "identical": _distributed(c),
            "in_orchestration_learnings": c.in_orchestration,
            "destination": c.destination, "reason": c.reason,
            "entries": [_entry_json(e) for e in c.entries]} for c in found],
        "recurrences": all_recurrences,
        "identical": [{"rule": c.entries[0].rule, "repos": c.repos} for c in same],
    }


def _entry_json(e: Entry) -> dict:
    d = asdict(e)
    return {k: d[k] for k in ("repo", "date", "date_source", "tag", "file", "line", "rule")}


# --------------------------------------------------------------------------- #
# the command
# --------------------------------------------------------------------------- #


def _render(report: dict) -> str:
    lines = []
    for r in report["repos"]:
        parts = [f"{r['entries']} lesson(s)"
                 + (f", {r['undated_entries']} undated" if r["undated_entries"] else ""),
                 f"{r['non_passing_attempts']} non-passing of {r['attempts']} attempt(s)"]
        skipped = [f"{r[k]} {label}" for k, label in (
            ("malformed_lines", "malformed line(s)"),
            ("attempts_without_outcome", "attempt(s) without an outcome"),
            ("attempts_without_timestamp", "attempt(s) without a timestamp")) if r[k]]
        lines.append(f"{r['repo']} ({r['ref']}): " + "; ".join(parts + skipped + r["notes"]))
    lines += [f"warning: {w}" for w in report["warnings"]]
    m = report["method"]
    lines.append(f"method: token overlap of the rule lines >= {m['threshold']} "
                 f"(>= {m['threshold_with_shared_signature']} with a shared failure signature), "
                 f"{m['min_shared_tokens']} shared tokens at least")
    for c in report["clusters"]:
        lines.append("")
        held = "  (already in the orchestration LEARNINGS.md)" if c["in_orchestration_learnings"] else ""
        lines.append(f"{c['id']}  {len(c['repos'])} repo(s)  -> {c['destination']}{held}")
        lines.append(f"  {c['rule']}")
        lines.append(f"  why: {c['reason']}")
        if c["keywords"]:
            lines.append("  keywords: " + ", ".join(c["keywords"]))
        for e in c["entries"]:
            tag = f"  [{e['tag']}]" if e["tag"] else ""
            lines.append(f"  - {e['repo']}  {e['date'] or 'undated'}{tag}  {e['file']}:{e['line']}  {e['rule']}")
    if report["recurrences"]:
        lines += ["", "recurred after another repo had recorded the lesson:"]
    for r in report["recurrences"]:
        via = ", ".join(r["signatures"]) if r["signatures"] else "keywords"
        span = r["first"] if r["first"] == r["last"] else f"{r['first']}..{r['last']}"
        lines.append(f"  {r['cluster']}  {r['repo']}: {r['attempts']} attempt(s) {span}, after "
                     f"{r['lesson_repo']} recorded it {r['lesson_date']} ({via}; e.g. "
                     + (", ".join(r["sample"]) or "no correlation id") + ")")
    s = report["summary"]
    lines.append("")
    if s["identical"]:
        lines.append(f"{s['identical']} lesson(s) identical across repos (distributed, not relearned) "
                     "left out")
    if s["clusters"] or s["recurrences"]:
        lines.append(f"{s['clusters']} lesson(s) in {report['min_repos']} or more repos, "
                     f"{s['recurrences']} recurrence(s)"
                     + ("" if not report["ok"] else ": all already in the orchestration LEARNINGS.md"))
    else:
        lines.append(f"ok: no lesson recurs in {report['min_repos']} or more repos")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="specfuse pm learnings",
        description="Lessons that recur across component repos, the failures that recurred "
                    "after another repo had recorded the lesson, and where each belongs: the "
                    "orchestration LEARNINGS.md, a shared rule, or an upstream issue. Reads "
                    ".specfuse/LEARNINGS.md and the non-passing attempt_outcome events of "
                    ".specfuse/features/*/events.jsonl of each clone at origin/<default branch> (the "
                    "working tree, with a warning, when that ref is missing). Read only; "
                    "never fetches. Exit 0 when nothing is left to promote and nothing recurred, "
                    "1 otherwise, 2 on a usage error.",
    )
    ap.add_argument("--repo", action="append", required=True, metavar="PATH", dest="repos",
                    help="a local clone of a component repo; repeat for each")
    ap.add_argument("--state-root", metavar="PATH",
                    help="the orchestration repo, whose LEARNINGS.md says which lessons are "
                         "already promoted (default: $SPECFUSE_ORCH_STATE, else the nearest "
                         "ancestor of the working directory holding project/ and features/; "
                         "none found: nothing is marked as promoted)")
    ap.add_argument("--min-repos", type=int, default=2, metavar="N",
                    help="report lessons present in at least N repos (default: 2)")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)

    if args.state_root:
        state_root: Path | None = Path(args.state_root)
    else:
        try:
            state_root = paths.state_root(None)
        except RuntimeError:
            state_root = None
    try:
        report = analyse([Path(r) for r in args.repos], state_root=state_root,
                         min_repos=args.min_repos)
    except UsageError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    print(json.dumps(report, indent=2) if args.json else _render(report))
    return 0 if report["ok"] else 1
