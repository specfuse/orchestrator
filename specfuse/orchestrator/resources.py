#
# Copyright 2026 Specfuse contributors.
#
"""Shared execution resources: who holds what, and whether a feature may start (#209).

Features from different initiatives can share things the orchestrator cannot see: a local
test bench, a pool of functional databases, standing end-to-end users. Each registry entry
may name what it needs while its loop runs:

    feature_graph:
      - id: F07
        ...
        resources:
          - {name: bench, mode: exclusive}
          - {name: e2e-users, mode: shared}

and the orchestration repo describes each name in `project/resources.yml` (seeded by
`specfuse pm init` / `upgrade` from `shared/templates/resources.yml`): a description, an
optional `check` shell command that prints who holds the resource (nothing when it is free),
and optional `exclusive_with` notes.

**Who holds a resource.** Two sources, and only two:

1. *Claims.* A driver that starts a feature (`specfuse runner` before it runs a loop, the QA
   dispatcher before it starts a QA session) writes a claim file under
   `<state root>/.specfuse-run/claims/` naming the feature, its resources, its pid and host,
   and removes it when the run ends. A claim whose process is gone (same host, pid not
   alive) is stale and ignored. These are the holders from **any initiative of this
   orchestration repo**.
2. *Check commands.* The orchestrator cannot see sessions it did not start: a loop run by
   hand, another machine, a nightly job. A resource's `check` command is how the project
   tells it about them. It runs with `sh -c` in the state root, with a short timeout;
   exit 0 with output = held by whatever it printed, exit 0 with no output = free.
   A command that exits non-zero, cannot start or times out is **unknown**: the driver warns
   and does not block (see `check_holder`). Use `|| true` for "free" when a probe such
   as `cat` fails on a missing lock file.

**The rule.** A feature may start unless, for one of the resources it needs, another running
feature holds it and either side is `exclusive`, or the check command reports a holder (an
external holder's mode is unknown, so it blocks `shared` needs too). A blocked feature is
not failed: the driver leaves it waiting, says who holds what, and retries on its next pass.

The check-and-claim step runs under a lock file, so two drivers on one machine cannot both
decide a resource is free and take it.

`assess(state_root, initiative)` returns the same verdicts per feature for callers that
want them without starting anything (a readiness check, `specfuse pm status`).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import socket
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import yaml

RESOURCES_FILE = Path("project") / "resources.yml"
RUN_DIR = Path(".specfuse-run")
CLAIMS_DIR = RUN_DIR / "claims"
LOCK_FILE = "claims.lock"
EXCLUSIVE = "exclusive"
SHARED = "shared"
MODES = (EXCLUSIVE, SHARED)
# Seconds a check command may take. Short on purpose: it runs before every start.
CHECK_TIMEOUT = 10.0
MAX_CHECK_TIMEOUT = 60.0


# --------------------------------------------------------------------------- #
# configuration
# --------------------------------------------------------------------------- #


def load_config(state_root: Path) -> tuple[dict[str, dict], list[str]]:
    """(`{name: {description, check, exclusive_with, timeout}}`, problems) from
    `project/resources.yml`. No file, or no `resources` key, declares nothing."""
    path = state_root / RESOURCES_FILE
    if not path.is_file():
        return {}, []
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return {}, [f"{RESOURCES_FILE}: not valid YAML: {exc}"]
    entries = doc.get("resources") if isinstance(doc, dict) else None
    if not entries:
        return {}, []
    if not isinstance(entries, dict):
        return {}, [f"{RESOURCES_FILE}: `resources` must be a map of name -> "
                    "{description, check?, exclusive_with?}"]
    out: dict[str, dict] = {}
    problems: list[str] = []
    for name, spec in entries.items():
        spec = spec if isinstance(spec, dict) else {}
        check = spec.get("check")
        notes = spec.get("exclusive_with") or []
        if isinstance(notes, str):
            notes = [notes]
        timeout = spec.get("check_timeout_seconds", CHECK_TIMEOUT)
        if not isinstance(timeout, (int, float)) or timeout <= 0:
            problems.append(f"{RESOURCES_FILE}: {name}.check_timeout_seconds must be a positive number")
            timeout = CHECK_TIMEOUT
        out[str(name)] = {
            "description": spec.get("description"),
            "check": check if isinstance(check, str) and check.strip() else None,
            "exclusive_with": [str(n) for n in notes],
            "timeout": min(float(timeout), MAX_CHECK_TIMEOUT),
        }
    return out, problems


def feature_needs(entry: dict) -> list[dict]:
    """`[{name, mode}]` a registry graph entry declares, one per name (`exclusive` wins when a
    name appears twice), in declared order."""
    needs: dict[str, str] = {}
    for item in entry.get("resources") or []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        name, mode = str(item["name"]), item.get("mode", EXCLUSIVE)
        mode = mode if mode in MODES else EXCLUSIVE
        if needs.get(name) != EXCLUSIVE:
            needs[name] = mode
    return [{"name": n, "mode": m} for n, m in needs.items()]


# --------------------------------------------------------------------------- #
# check commands
# --------------------------------------------------------------------------- #


def check_holder(command: str, state_root: Path, timeout: float = CHECK_TIMEOUT) -> tuple[str | None, str | None]:
    """Run a resource's check command: (holder or None when free, error or None).

    Exit 0 and some output: held by that output (first line). Exit 0 and none: free.
    Anything else (a non-zero exit, a command that cannot start, a timeout) is unknown and
    comes back as an error. **Unknown does not block**: a driver warns and starts the feature.
    A broken probe must not stall every initiative that names the resource with nobody
    told why, the claims still guard every holder the orchestrator started, and the guard
    is a convenience over sessions it cannot see, not a lock (the same choice as the
    deny-specs-edit hook, which warns and allows when its script is missing).
    """
    try:
        proc = subprocess.run(["sh", "-c", command], cwd=str(state_root), capture_output=True,
                              text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"check timed out after {timeout:g}s"
    except OSError as exc:
        return None, f"check could not run: {exc}"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        return None, f"check exited {proc.returncode}" + (f": {err[0]}" if err else "")
    out = proc.stdout.strip()
    return (out.splitlines()[0].strip() if out else None), None


def external_holders(state_root: Path, names: Iterable[str], config: dict[str, dict]) -> dict[str, dict]:
    """`{name: {holder, error}}` for each name whose resource has a check command; each command
    runs once."""
    out: dict[str, dict] = {}
    for name in dict.fromkeys(names):
        spec = config.get(name)
        if not spec or not spec.get("check"):
            continue
        holder, error = check_holder(spec["check"], state_root, spec.get("timeout", CHECK_TIMEOUT))
        out[name] = {"holder": holder, "error": error}
    return out


# --------------------------------------------------------------------------- #
# claims
# --------------------------------------------------------------------------- #


def _host() -> str:
    return socket.gethostname()


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def claim_alive(claim: dict) -> bool:
    """True unless the claim's process is known to be gone. A claim from another host cannot
    be checked from here and counts as alive."""
    if claim.get("host") != _host():
        return True
    pid = claim.get("pid")
    return isinstance(pid, int) and pid_alive(pid)


def _claims_dir(state_root: Path) -> Path:
    return state_root / CLAIMS_DIR


def _claim_path(state_root: Path, initiative: str, fid: str) -> Path:
    return _claims_dir(state_root) / f"{initiative}-{fid}.json"


def read_claims(state_root: Path) -> list[dict]:
    """Every live claim in this orchestration repo, any initiative, ordered by feature.
    Read only: stale claims are skipped, not removed."""
    folder = _claims_dir(state_root)
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob("*.json")):
        try:
            claim = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(claim, dict) and claim.get("feature") and claim_alive(claim):
            out.append(claim)
    return out


def _prune(state_root: Path) -> None:
    folder = _claims_dir(state_root)
    if not folder.is_dir():
        return
    for path in folder.glob("*.json"):
        try:
            claim = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            claim = None
        if not isinstance(claim, dict) or not claim_alive(claim):
            with contextlib.suppress(OSError):
                path.unlink()


def ensure_run_root(state_root: Path) -> Path:
    """`<state root>/.specfuse-run/`, created with the `.gitignore` that keeps it out of git.
    Shared with the other runtime state kept there (preflight "could not run" records, #224)."""
    root = state_root / RUN_DIR
    root.mkdir(parents=True, exist_ok=True)
    ignore = root / ".gitignore"
    if not ignore.exists():
        # Runtime state, never committed: the folder ignores itself.
        ignore.write_text("# specfuse runtime state (resource claims); never committed\n*\n",
                          encoding="utf-8")
    return root


def _ensure_run_dir(state_root: Path) -> Path:
    ensure_run_root(state_root)
    folder = _claims_dir(state_root)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@contextlib.contextmanager
def _locked(state_root: Path) -> Iterator[None]:
    folder = _ensure_run_dir(state_root)
    try:
        import fcntl
    except ImportError:  # no flock (Windows): best effort, unlocked
        yield
        return
    with (folder.parent / LOCK_FILE).open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


# --------------------------------------------------------------------------- #
# the rule
# --------------------------------------------------------------------------- #


def internal_conflicts(needs: list[dict], claims: list[dict], feature: str) -> list[dict]:
    """Conflicts between *needs* and the resources other running features hold."""
    out = []
    for need in needs:
        for claim in claims:
            if claim.get("feature") == feature:
                continue
            for held in claim.get("resources") or []:
                if held.get("name") != need["name"]:
                    continue
                if EXCLUSIVE in (need["mode"], held.get("mode")):
                    out.append({
                        "resource": need["name"], "mode": need["mode"], "kind": "internal",
                        "holder": claim["feature"], "holder_mode": held.get("mode"),
                        "pid": claim.get("pid"), "host": claim.get("host"),
                        "since": claim.get("started"),
                    })
    return out


def external_conflicts(needs: list[dict], external: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    """(conflicts, unknown) for *needs* from check-command results."""
    conflicts, unknown = [], []
    for need in needs:
        result = external.get(need["name"])
        if not result:
            continue
        if result.get("error"):
            unknown.append({"resource": need["name"], "error": result["error"]})
        elif result.get("holder"):
            conflicts.append({"resource": need["name"], "mode": need["mode"], "kind": "external",
                              "holder": result["holder"], "holder_mode": None})
    return conflicts, unknown


def describe(conflict: dict) -> str:
    """One line naming who holds what."""
    if conflict["kind"] == "capacity":
        return (f"{conflict['running']} features already running "
                f"({', '.join(conflict['holders'])}); running.max_features in "
                f"project/limits.yml is {conflict['max']}")
    if conflict["kind"] == "internal":
        where = f"pid {conflict.get('pid')}" + (f" on {conflict['host']}" if conflict.get("host") != _host() else "")
        return (f"{conflict['resource']} ({conflict['mode']}) is held by {conflict['holder']} "
                f"({conflict.get('holder_mode')}, {where}, since {conflict.get('since')})")
    return (f"{conflict['resource']} ({conflict['mode']}) is held outside the orchestrator: "
            f"{conflict['holder']} (its check command says so)")


@dataclass
class Grant:
    """The outcome of `acquire`: whether the feature may start, and why not."""

    feature: str
    ok: bool
    conflicts: list[dict] = field(default_factory=list)
    unknown: list[dict] = field(default_factory=list)
    undeclared: list[str] = field(default_factory=list)
    claim_path: Path | None = None

    def message(self) -> str:
        return "; ".join(describe(c) for c in self.conflicts)

    def warnings(self) -> list[str]:
        out = [f"{u['resource']}: holder unknown ({u['error']}); not blocking" for u in self.unknown]
        out += [f"{name}: not declared in {RESOURCES_FILE.as_posix()}; only claims are checked"
                for name in self.undeclared]
        return out

    def release(self) -> None:
        if self.claim_path is not None:
            with contextlib.suppress(OSError):
                self.claim_path.unlink()
            self.claim_path = None


def capacity_conflicts(claims: list[dict], feature: str, max_running: int | None) -> list[dict]:
    """A `capacity` conflict when *max_running* features other than *feature* already run (#249)."""
    if not max_running:
        return []
    others = [c.get("feature", "?") for c in claims if c.get("feature") != feature]
    if len(others) < max_running:
        return []
    return [{"kind": "capacity", "resource": "running.max_features", "max": max_running,
             "running": len(others), "holders": sorted(others)}]


def acquire(state_root: Path, initiative: str, fid: str, repo: str, needs: list[dict], *,
            dry_run: bool = False, config: dict[str, dict] | None = None,
            max_running: int | None = None) -> Grant:
    """Decide whether `initiative/fid` may start now, and when it may, claim its resources.

    Check commands run first; then, under the claims lock, the live claims of every
    initiative are read and, when nothing conflicts, this feature's claim is written. With
    *max_running* (`running.max_features` of `project/limits.yml`, #249), a feature is also
    refused while that many other features hold a claim. In a dry run nothing is written
    (the verdict is still computed). Call `Grant.release()` when the run ends; a claim left
    by a crashed driver goes stale with its process.
    """
    feature = f"{initiative}/{fid}"
    if config is None:
        config, _problems = load_config(state_root)
    names = [n["name"] for n in needs]
    undeclared = [n for n in names if n not in config]
    conflicts, unknown = external_conflicts(needs, external_holders(state_root, names, config))
    if dry_run:
        claims = read_claims(state_root)
        conflicts += internal_conflicts(needs, claims, feature)
        conflicts += capacity_conflicts(claims, feature, max_running)
        return Grant(feature, not conflicts, conflicts, unknown, undeclared)
    with _locked(state_root):
        _prune(state_root)
        claims = read_claims(state_root)
        conflicts += internal_conflicts(needs, claims, feature)
        conflicts += capacity_conflicts(claims, feature, max_running)
        if conflicts:
            return Grant(feature, False, conflicts, unknown, undeclared)
        path = _claim_path(state_root, initiative, fid)
        path.write_text(json.dumps({
            "feature": feature, "initiative": initiative, "id": fid, "repo": repo,
            "resources": needs, "pid": os.getpid(), "host": _host(), "started": _now(),
        }, indent=2) + "\n", encoding="utf-8")
    return Grant(feature, True, [], unknown, undeclared, claim_path=path)


# --------------------------------------------------------------------------- #
# assessment, for callers that start nothing
# --------------------------------------------------------------------------- #


def _registry(state_root: Path, initiative: str) -> dict:
    from specfuse.orchestrator import status

    fm, _body = status.read_registry(state_root / "features" / f"{initiative}.md")
    return fm


def _ancestors(graph: dict[str, list[str]]) -> dict[str, set[str]]:
    """`{fid: every fid it depends on, transitively}`."""
    memo: dict[str, set[str]] = {}

    def walk(fid: str, seen: frozenset[str]) -> set[str]:
        if fid in memo:
            return memo[fid]
        out: set[str] = set()
        for dep in graph.get(fid, []):
            if dep in seen:
                continue
            out.add(dep)
            out |= walk(dep, seen | {dep})
        memo[fid] = out
        return out

    for fid in graph:
        walk(fid, frozenset({fid}))
    return memo


def assess(state_root: Path, initiative: str, *, run_checks: bool = False,
           claims: list[dict] | None = None, config: dict[str, dict] | None = None) -> list[dict]:
    """Per-feature resource verdicts for *initiative*, without starting or claiming anything.

    One entry per registry graph entry that declares `resources`, in registry order:

    - `feature` (`FNN`), `correlation_id`, `assigned_repo`, `needs` (`[{name, mode}]`);
    - `running`: whether a live claim for this feature exists (it holds its needs now);
    - `conflicts`: `[{resource, mode, kind: internal|external, holder, holder_mode, ...}]`,
      the holders that would stop it starting now (internal: another running feature of any
      initiative; external: a check command's report, only with *run_checks*);
    - `unknown`: `[{resource, error}]` check commands that failed or timed out (not blocking);
    - `undeclared`: needed names `project/resources.yml` does not describe;
    - `contenders`: sibling features of this initiative that need one of the same resources,
      one side `exclusive`, with no `depends_on` path between the two, so they could be ready
      together and one will wait for the other (a plan-level hint; serialize them with
      `depends_on` to make the order explicit);
    - `blocked`: `conflicts` is non-empty and the feature is not itself running.

    Check commands run only when *run_checks* is true (each once per call). *claims* and
    *config* default to what the state root holds.
    """
    fm = _registry(state_root, initiative)
    if config is None:
        config, _problems = load_config(state_root)
    if claims is None:
        claims = read_claims(state_root)
    graph = fm.get("feature_graph") or fm.get("task_graph") or []
    needs_by = {e["id"]: feature_needs(e) for e in graph if isinstance(e, dict) and e.get("id")}
    ancestors = _ancestors({e["id"]: list(e.get("depends_on") or []) for e in graph
                            if isinstance(e, dict) and e.get("id")})
    all_names = [n["name"] for needs in needs_by.values() for n in needs]
    external = external_holders(state_root, all_names, config) if run_checks else {}
    out = []
    for entry in graph:
        fid = entry.get("id") if isinstance(entry, dict) else None
        needs = needs_by.get(fid) or []
        if not needs:
            continue
        cid = f"{initiative}/{fid}"
        conflicts = internal_conflicts(needs, claims, cid)
        ext_conflicts, unknown = external_conflicts(needs, external)
        conflicts += ext_conflicts
        running = any(c.get("feature") == cid for c in claims)
        contenders = []
        for other, other_needs in needs_by.items():
            if other == fid or other in ancestors.get(fid, set()) or fid in ancestors.get(other, set()):
                continue
            for need in needs:
                for o in other_needs:
                    if o["name"] == need["name"] and EXCLUSIVE in (o["mode"], need["mode"]):
                        contenders.append({"feature": other, "resource": need["name"],
                                           "mode": o["mode"]})
        out.append({
            "feature": fid,
            "correlation_id": cid,
            "assigned_repo": entry.get("assigned_repo"),
            "needs": needs,
            "running": running,
            "conflicts": conflicts,
            "unknown": unknown,
            "undeclared": [n["name"] for n in needs if n["name"] not in config],
            "contenders": contenders,
            "blocked": bool(conflicts) and not running,
        })
    return out


def overview(state_root: Path, names: Iterable[str] = (), *, run_checks: bool = False,
             claims: list[dict] | None = None, config: dict[str, dict] | None = None) -> list[dict]:
    """`[{name, description, declared, held_by, external}]` for every declared resource, every
    resource a live claim holds, and *names*; ordered by name. `external` is the check
    command's `{holder, error}`, only with *run_checks* (else null)."""
    if config is None:
        config, _problems = load_config(state_root)
    if claims is None:
        claims = read_claims(state_root)
    held: dict[str, list[dict]] = {}
    for claim in claims:
        for res in claim.get("resources") or []:
            held.setdefault(res.get("name"), []).append({"feature": claim["feature"], "mode": res.get("mode")})
    every = sorted({*config, *held, *names} - {None})
    external = external_holders(state_root, every, config) if run_checks else {}
    return [{
        "name": name,
        "description": (config.get(name) or {}).get("description"),
        "declared": name in config,
        "held_by": held.get(name, []),
        "external": external.get(name),
    } for name in every]
