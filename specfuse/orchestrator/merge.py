#
# Copyright 2026 Specfuse contributors.
#
"""Merge-ready notices and GitHub's native auto-merge, gated on measured trust (#255).

Every merge is the human's today. This module does two things, both from the supervisor's
pass, both on the same check:

- **C, the merge-ready notice.** For each open, non-draft pull request of an implementation
  feature whose checks are all green, whose loop close is `met` and whose terminal judge
  agreed (`judged`: verdict `met`, neither disagreed nor lowered), the human is told once that
  it is ready to merge, with the repo's trust numbers (`trust.py`) and whether they are under
  the repo's thresholds. Nothing is merged.
- **A, auto-merge.** Off unless `project/merge.yml` lists the repo with `auto_merge: true`
  and **every** threshold. For such a repo, while its trust numbers are under the thresholds,
  a merge-ready pull request of a feature whose autonomy is `auto` gets GitHub's own
  auto-merge (`gh pr merge --auto`): GitHub merges it once branch protection is satisfied
  (required checks, and required reviews if the repo requires them). No workflow or token
  with merge rights is added. Each pass re-checks: a breach of a threshold, or a
  `specfuse pm stop`, cancels auto-merge on the pull requests this module enabled it on
  (`gh pr merge --disable-auto`) and tells the human.

`project/merge.yml` (seeded by `specfuse pm init` / `upgrade` with no repo listed; yours once
written):

    repos:
      acme/api:
        auto_merge: true
        merge_method: squash          # squash | merge | rebase, default squash
        thresholds:                   # every one required: no defaults
          since: 2027-01-15           # count events from this date (trust --since)
          min_closes_judged: 20
          max_disagreement_rate: 0.05
          max_human_overrides: 0
          max_regressions: 0

A listed repo with a missing or malformed threshold is reported and never auto-merged; its
notices still come, marked "thresholds not set".
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import yaml

from specfuse.orchestrator import limits, locate, regen, resources, trust

MERGE_FILE = Path("project") / "merge.yml"
STATE_FILE = resources.RUN_DIR / "merge" / "auto-merge.json"
THRESHOLDS = ("since", "min_closes_judged", "max_disagreement_rate", "max_human_overrides",
              "max_regressions")
METHODS = ("squash", "merge", "rebase")
_GREEN = {"SUCCESS", "NEUTRAL", "SKIPPED"}


@dataclass
class Notice:
    key: str
    title: str
    message: str


# --------------------------------------------------------------------------- #
# configuration
# --------------------------------------------------------------------------- #


def load_config(state_root: Path) -> tuple[dict[str, dict], list[str]]:
    """`({repo: {auto_merge, merge_method, thresholds | None}}, problems)`; no file: `{}`."""
    path = state_root / MERGE_FILE
    if not path.is_file():
        return {}, []
    where = MERGE_FILE.as_posix()
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        return {}, [f"{where} cannot be read ({exc}); nothing is auto-merged"]
    repos = doc.get("repos") if isinstance(doc, dict) else None
    if not repos:
        return {}, []
    if not isinstance(repos, dict):
        return {}, [f"{where}: `repos` must be a mapping; nothing is auto-merged"]
    out, problems = {}, []
    for repo, spec in repos.items():
        spec = spec if isinstance(spec, dict) else {}
        method = spec.get("merge_method", "squash")
        if method not in METHODS:
            problems.append(f"{where}: {repo}.merge_method must be one of {', '.join(METHODS)}")
            method = "squash"
        thresholds, missing = _thresholds(spec.get("thresholds"))
        if missing:
            problems.append(f"{where}: {repo}.thresholds needs {', '.join(missing)}; "
                            f"{repo} is not auto-merged")
        out[str(repo)] = {"auto_merge": spec.get("auto_merge") is True and not missing,
                          "merge_method": method, "thresholds": None if missing else thresholds}
    return out, problems


def _thresholds(raw) -> tuple[dict, list[str]]:
    raw = raw if isinstance(raw, dict) else {}
    out, missing = {}, []
    for key in THRESHOLDS:
        value = raw.get(key)
        if key == "since":
            value = str(value) if value is not None else None
            ok = bool(value) and len(value) >= 10 and value[4] == "-" and value[7] == "-"
        elif key == "max_disagreement_rate":
            ok = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1
        else:
            ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
        if ok:
            out[key] = value[:10] if key == "since" else value
        else:
            missing.append(key)
    return out, missing


def under(row: dict, thresholds: dict) -> list[str]:
    """The thresholds *row* (a `trust.measure` row) breaks; empty when under every one."""
    out = []
    if row["closes_judged"] < thresholds["min_closes_judged"]:
        out.append(f"{row['closes_judged']} closes judged, fewer than {thresholds['min_closes_judged']}")
    rate = row["disagreement_rate"]
    if rate is None or rate > thresholds["max_disagreement_rate"]:
        out.append(f"disagreement rate {rate if rate is not None else 'n/a'} above "
                   f"{thresholds['max_disagreement_rate']}")
    if row["human_overrides"] > thresholds["max_human_overrides"]:
        out.append(f"{row['human_overrides']} human overrides, above {thresholds['max_human_overrides']}")
    if row["regressions"] > thresholds["max_regressions"]:
        out.append(f"{row['regressions']} regressions, above {thresholds['max_regressions']}")
    return out


# --------------------------------------------------------------------------- #
# GitHub
# --------------------------------------------------------------------------- #


def gh(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True)


def open_pr(repo: str, branch: str) -> dict | None:
    proc = gh(["pr", "list", "--repo", repo, "--head", branch, "--state", "open", "--json",
               "number,url,isDraft,headRefOid,statusCheckRollup,autoMergeRequest"])
    try:
        prs = json.loads(proc.stdout or "[]") if proc.returncode == 0 else []
    except ValueError:
        prs = []
    return prs[0] if prs else None


def checks_green(pr: dict) -> bool:
    rollup = pr.get("statusCheckRollup") or []
    if not rollup:
        return False
    for check in rollup:
        state = (check.get("conclusion") or check.get("state") or "").upper()
        status = (check.get("status") or "COMPLETED").upper()
        if status != "COMPLETED" or state not in _GREEN:
            return False
    return True


# --------------------------------------------------------------------------- #
# the check
# --------------------------------------------------------------------------- #


def close_agreed(loop_dir: Path | None) -> bool:
    """The loop's latest terminal-judge record says `met`, with the judge agreeing."""
    last = None
    for event in trust._events(loop_dir / "events.jsonl") if loop_dir else []:
        if event.get("event_type") == "judged" and isinstance(event.get("payload"), dict):
            last = event["payload"]
    return bool(last) and last.get("verdict") == "met" and not last.get("disagreed") \
        and not last.get("lowered")


def _auto_state(state_root: Path) -> dict:
    try:
        return json.loads((state_root / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_auto_state(state_root: Path, data: dict) -> None:
    resources.ensure_run_root(state_root)
    path = state_root / STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def review(state_root: Path, repos_root: Path, initiative: str, *, dry_run: bool = False) -> list[Notice]:
    """One pass for *initiative*: the merge-ready notices, auto-merge enabled where allowed, and
    auto-merge cancelled where trust broke or a stop is in place."""
    config, problems = load_config(state_root)
    for problem in problems:
        print(f"  [warn] {problem}")
    notices: list[Notice] = []
    rows = {repo: trust.measure(state_root, repos_root, since=(spec["thresholds"] or {}).get("since"))
            .get(repo) for repo, spec in config.items() if spec["thresholds"]}
    held = limits.stopped(state_root, initiative)
    graph = limits._graph(state_root, initiative)
    registry_default = _autonomy_default(state_root, initiative)
    log = limits._events(state_root, initiative)
    auto = _auto_state(state_root)

    # Cancel first: a breach or a stop since auto-merge was enabled.
    for url, rec in list(auto.items()):
        if rec.get("initiative") != initiative:
            continue
        spec = config.get(rec["repo"]) or {}
        row = rows.get(rec["repo"])
        why = None
        if held is not None:
            why = limits.describe_stop(held)
        elif not spec.get("auto_merge"):
            why = f"{rec['repo']} is no longer set to auto-merge in {MERGE_FILE.as_posix()}"
        elif row is None or under(row, spec["thresholds"]):
            why = "; ".join(under(row, spec["thresholds"])) if row else "no trust record"
        if why is None:
            continue
        if not dry_run:
            gh(["pr", "merge", url, "--disable-auto"])
            del auto[url]
        notices.append(Notice(f"auto-merge-cancelled:{url}", f"auto-merge cancelled: {url}",
                              f"Auto-merge cancelled on {url}: {why}. It is yours to merge."))

    for entry in graph:
        if not isinstance(entry, dict) or not entry.get("id") or regen.is_regen(entry) \
                or str(entry.get("type", "")).startswith("qa_"):
            continue
        repo, fid = entry.get("assigned_repo", ""), entry["id"]
        location = locate.feature_location(log, repos_root, repo, initiative, fid)
        if not location or not location.get("branch"):
            continue
        pr = open_pr(repo, location["branch"])
        if not pr or pr.get("isDraft") or not checks_green(pr):
            continue
        loop_dir = limits._loop_dir(log, repos_root, repo, initiative, fid)
        if not close_agreed(loop_dir):
            continue
        spec = config.get(repo) or {}
        row = rows.get(repo)
        breaks = under(row, spec["thresholds"]) if row and spec.get("thresholds") else None
        if spec.get("thresholds") is None:
            standing = "thresholds not set in project/merge.yml"
        elif breaks:
            standing = "over its thresholds: " + "; ".join(breaks)
        else:
            standing = "under its thresholds"
        cid = f"{initiative}/{fid}"
        notices.append(Notice(f"merge-ready:{pr['url']}:{pr.get('headRefOid', '')}",
                              f"ready to merge: {cid}",
                              f"{cid} is ready to merge: {pr['url']} — checks green, loop close met, "
                              f"judge agreed; {repo} is {standing}."))
        autonomy = entry.get("autonomy") or registry_default
        if spec.get("auto_merge") and breaks == [] and autonomy == "auto" and held is None \
                and not pr.get("autoMergeRequest") and pr["url"] not in auto:
            if dry_run:
                print(f"    [dry] would enable auto-merge on {pr['url']}")
                continue
            proc = gh(["pr", "merge", pr["url"], "--auto", f"--{spec['merge_method']}"])
            if proc.returncode == 0:
                auto[pr["url"]] = {"repo": repo, "initiative": initiative, "feature": cid}
                notices.append(Notice(f"auto-merge:{pr['url']}", f"auto-merge enabled: {cid}",
                                      f"Auto-merge enabled on {pr['url']} ({cid}): GitHub merges it "
                                      f"once branch protection is satisfied."))
            else:
                print(f"    [warn] could not enable auto-merge on {pr['url']}: "
                      f"{(proc.stderr or '').strip()[:200]}")
    if not dry_run:
        _save_auto_state(state_root, auto)
    return notices


def _autonomy_default(state_root: Path, initiative: str) -> str:
    path = state_root / "features" / f"{initiative}.md"
    try:
        text = path.read_text(encoding="utf-8")
        fm = yaml.safe_load(text[3:text.index("\n---", 3)]) or {}
    except (OSError, ValueError, yaml.YAMLError):
        return "review"
    return str(fm.get("autonomy_default") or "review") if isinstance(fm, dict) else "review"
