#!/usr/bin/env python3
#
# Copyright 2026 Specfuse contributors.
#
"""runner.py — initiative runner.

Drives a full INIT-YYYY-NNNN initiative end-to-end:

  1. Poller pass: adopt all state:ready impl features into component loop folders.
  2. Run the loop (`specfuse.loop.loop`) in each component repo (sequential, one repo then the next) for
     every adopted feature that is not yet done.
  3. Stop on:
       - gate awaiting review (loop exit 0, human must arm next gate then re-run),
       - blocker (loop exit 1, work unit needs human attention),
       - unarmed gate (loop exit 2, arm draft WUs then re-run),
       - initiative complete (all impl features done).
  4. After each feature completes, re-poll to unblock newly-unblocked deps then
     continue to the next feature.

Shared execution resources (#209): this is the one place an implementation feature's loop is
started, so it is where the resource guard sits. Before it runs a feature's loop, the runner
asks `resources.acquire` whether a resource the feature needs (`resources:` on its registry
entry) is held, by another running feature of any initiative in this orchestration repo (their
drivers' claims under `.specfuse-run/claims/`) or by whatever the resource's check command in
`project/resources.yml` reports. When one is, the feature is left waiting (status
`waiting_resource`, not failed), the summary says who holds what, and the next pass retries.
When none is, the runner claims the feature's resources for as long as its loop runs. Within
one runner, features run one after the other, so the guard matters across runners (one per
initiative) and against sessions the orchestrator did not start.

Preflight (#224): a feature whose registry entry names `preflight:` checks (declared in
`project/preflight.yml`) has them run just before its loop, after its resources are claimed.
When one fails the loop is not started: the feature's pass status is `could_not_run` (not
`blocked`: no work unit ran, no attempt was made), the check's name and output are printed,
its resources are released, a record is written under `.specfuse-run/could-not-run/`, the
runner moves on to the next feature and exits 3 at the end of the pass. In a dry run no check
command is run. See `specfuse.orchestrator.preflight`.

Regeneration gate (#228): an entry that carries `regen:` is a regeneration planned as its own
graph entry. The runner never starts a loop for it (whoever owns the generator hand-off does
it), and it does not start the loop of a feature that depends on it, directly or through other
features, until it is done: its issue is done, or its pull request is merged with no failed or
running check. Such a feature is left waiting (status `waiting_regen`, not failed, no attempt
made) and the summary names the regen entry, where a failure is reported. See
`specfuse.orchestrator.regen`.

Limits and the stop switch (#249): before it starts each feature's loop, the runner reads
`project/limits.yml` and the initiative's recorded agent spend, and the stop records of
`specfuse pm stop`. At or over a limit, or while a stop covers the initiative, it starts nothing
more for it: the feature's pass status is `over_budget` or `stopped` (no attempt is made), the
summary names the limit and the measured value or the stop, and the runner exits 4.
`running.max_features` is enforced with the resource claims: a feature over the cap is left
waiting (`waiting_resource`) and the next pass retries. See `specfuse.orchestrator.limits`.

Arming on plan (#251): with `gate_arm: auto-on-plan` in `project/autonomy.yml` (project-wide or
for the initiative), a gate the loop leaves awaiting review, or a next gate left drafted, is
armed by the runner itself when the gate that just closed ran on plan (the loop's own
off-plan signal, `specfuse.loop.gate_eval.evaluate_off_plan_signal`: no blocked unit, no
replan, no cost overrun) and the loop's arm predicate recorded `would_arm: true` for it. The
reason is printed and appended to the gate file. A supervised feature, an off-plan gate, a
predicate that withheld, or a loop that cannot be read stops for the human as before. See
`auto_arm`.

Standing re-arms (#252): a unit the loop gave back as `could_not_run` with `failure_class:
environment` is re-armed by the runner, citing the initiative's active standing authorization
for `re-arm-non-code-failure`, once the feature's preflight checks pass again, at most twice.
A `sandbox` refusal, or anything else, stays the human's. See `specfuse.orchestrator.rearm`.

Verification cadence (#211): before it starts a feature's loop, the runner prints whether the
feature's close runs the full suite or the area subset (`specfuse pm verification`). Display
only; the PM stamps the close unit.

QA features (qa_authoring / qa_execution / qa_curation / qa_regression) are NOT
driven here — loop.py is single-repo + edit-and-commit; QA is cross-repo and
edit-free. When QA features become ready the runner lists them and exits cleanly
so you can drive them via specfuse.orchestrator.qa_dispatcher.

Exit codes:
  0  clean stop: gate awaiting_review OR all impl features done.
  1  work unit blocked (spinning / agent escalation) — human attention needed.
  2  gate not armed — use --approve or flip draft WUs to pending then re-run.
  3  poller / adopt error or missing prerequisite (including a failed preflight check:
     a feature could not run).
  4  a limit of project/limits.yml was reached, or `specfuse pm stop` is in place: nothing
     more was started (#249).

Usage:
    specfuse runner                              # newest INIT-*.md
    specfuse runner --feature features/INIT-2026-0001.md
    specfuse runner --dry-run                    # no writes, no dispatch
    specfuse runner --approve                    # approve gate then continue
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

from specfuse.orchestrator import (
    autonomy,
    feature_commit,
    herdr,
    limits,
    locate,
    paths,
    poller,
    preflight,
    rearm,
    regen,
    resources,
    verification,
)
from specfuse.orchestrator.cli import self_provision_if_stale

try:
    import yaml
except ImportError:
    sys.stderr.write("error: pyyaml required. install: pip install specfuse-orchestrator\n")
    sys.exit(3)

POLLER = Path(__file__).resolve().parent / "poller.py"

FM_RE = re.compile(r"^---\s*$", re.MULTILINE)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def parse_frontmatter(path: Path) -> dict:
    text = path.read_text()
    if not text.startswith("---"):
        return {}
    end = text.index("\n---", 3)
    return yaml.safe_load(text[3:end]) or {}


def find_default_registry() -> Path:
    candidates = sorted(
        p for p in (paths.state_root() / "features").glob("INIT-*.md")
        if not p.name.endswith(("-plan.md", "-issues-dryrun.md"))
    )
    if not candidates:
        sys.stderr.write("error: no features/INIT-*.md found; pass --feature\n")
        sys.exit(3)
    return candidates[-1]


def repo_checkout(repos_root: Path, repo_slug: str) -> Path:
    return repos_root / repo_slug.split("/")[-1]


def encode_id(feature_id: str) -> str:
    """INIT-YYYY-NNNN/FNN -> INIT-YYYY-NNNN-FNN (matches adopt_feature.py)."""
    return feature_id.replace("/", "-")


def find_feature_branch(repo_path: Path, correlation_id: str, fid: str) -> str | None:
    """Locate the feature branch for `INIT-YYYY-NNNN/FNN` in `repo_path`.

    Convention (adopt_feature.py): `feat/<encoded-id>-<slug>`. Scans local
    branches first, falls back to remote-tracking branches. Returns the first
    match or None if no branch exists yet (feature has not been adopted).
    """
    encoded = f"{correlation_id}-{fid}"
    pattern = f"feat/{encoded}-*"
    for ref_filter in (("--list", pattern), ("--remote", "--list", f"origin/{pattern}")):
        r = subprocess.run(
            ["git", "-C", str(repo_path), "branch", *ref_filter, "--format=%(refname:short)"],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            continue
        for line in r.stdout.strip().splitlines():
            line = line.strip()
            if not line:
                continue
            # strip `origin/` prefix from remote-tracking refs
            return line[len("origin/"):] if line.startswith("origin/") else line
    return None


def feature_worktree(repos_root: Path, repo_slug: str, correlation_id: str,
                     fid: str, dry_run: bool = False) -> tuple[Path | None, str]:
    """Return (worktree_path, status) for a `repo_slug` feature.

    status is one of:
      - `worktree`        — worktree exists / was created on the feature branch (path returned)
      - `main`            — adopted-in-main-but-no-branch-yet; loop's first run will create
                            the branch via ensure_feature_branch. Returns the main checkout
                            path so the loop runs there once; subsequent runs use a worktree.
      - `not_adopted`     — no branch, no .specfuse/features/<dir> in main — adoption never
                            happened. Path is None.
      - `repo_missing`    — main checkout absent or not a git repo. Path is None.
      - `dry_run`         — `dry_run` is set and the worktree does not exist yet: reports the
                            worktree it would create instead of running `git worktree add`
                            (#121). Path is None.
    """
    main_checkout = repo_checkout(repos_root, repo_slug)
    if not (main_checkout / ".git").exists() and not main_checkout.is_dir():
        return None, "repo_missing"

    branch = find_feature_branch(main_checkout, correlation_id, fid)
    if branch is None:
        # No branch yet — was the feature at least adopted in the main checkout?
        if find_adopted_dir(main_checkout, correlation_id, fid) is not None:
            # Loop will create the branch on first run (ensure_feature_branch).
            # Subsequent passes will see the branch and switch to worktree mode.
            print(f"    [bootstrap] {repo_slug} {fid} adopted in main but no branch yet — "
                  f"first loop pass runs in main checkout (loop creates the branch)")
            return main_checkout, "main"
        return None, "not_adopted"

    # If the main checkout is currently on the feature branch (e.g. loop's first pass
    # ran there to bootstrap the branch), use main directly — git won't let us create
    # a second worktree on a branch already checked out.
    main_on_branch = subprocess.run(
        ["git", "-C", str(main_checkout), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True, text=True,
    ).stdout.strip()
    if main_on_branch == branch:
        print(f"    [main] {repo_slug} {fid}: main checkout is on feature branch — "
              f"dispatching loop in main (worktree blocked by git)")
        return main_checkout, "main"

    wt_root = repos_root / f"{repo_slug.split('/')[-1]}-wt"
    wt_path = wt_root / f"{correlation_id}-{fid}"
    if wt_path.is_dir():
        r = subprocess.run(
            ["git", "-C", str(wt_path), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True,
        )
        on_branch = r.stdout.strip() if r.returncode == 0 else ""
        if on_branch != branch:
            print(f"    [warn] worktree {wt_path.name} on {on_branch!r}, expected {branch!r}")
        return wt_path, "worktree"
    if dry_run:
        print(f"    [dry] {repo_slug} {fid}: would create {wt_path} on {branch}")
        return None, "dry_run"
    wt_root.mkdir(parents=True, exist_ok=True)
    print(f"    [worktree] {repo_slug} {fid} -> creating {wt_path} on {branch}")
    r = subprocess.run(
        ["git", "-C", str(main_checkout), "worktree", "add", str(wt_path), branch],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        # If git refuses because the branch is already checked out somewhere, fall
        # back to whichever existing worktree carries it.
        stderr = (r.stderr or "").strip()
        m = re.search(r"already used by worktree at '([^']+)'", stderr)
        if m:
            existing = Path(m.group(1))
            print(f"    [main] {repo_slug} {fid}: branch already checked out at {existing} — "
                  f"reusing that worktree")
            return existing, "main"
        print(f"    [worktree] FAILED for {fid}: {stderr}")
        return None, "dispatch_failed"
    return wt_path, "worktree"


def current_branch(path: Path) -> str | None:
    r = subprocess.run(["git", "-C", str(path), "rev-parse", "--abbrev-ref", "HEAD"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def record_dispatch(correlation_id: str, repo_slug: str, fid: str, wt_path: Path,
                    feature_dir: Path | None, dry_run: bool) -> bool:
    """Emit `feature_dispatched` for a feature about to run in *wt_path* (#154).

    Only when the place changed since the last such event, so a feature that runs
    across many passes in one worktree logs one event. Skipped when the checkout is
    not on the feature's own branch yet (the bootstrap pass in the main checkout, where
    the loop cuts the branch): the next pass records the real place. Returns whether an
    event was emitted (or, in dry-run, would be).
    """
    branch = current_branch(wt_path)
    if not branch or not branch.startswith(locate.branch_prefix(correlation_id, fid)):
        return False
    init = poller.Initiative(correlation_id=correlation_id, involved_repos=[repo_slug],
                             autonomy_default="review")
    payload = locate.dispatch_payload(repo_slug, wt_path, branch, feature_dir)
    if not locate.needs_dispatch_event(poller.read_event_log(init), correlation_id, fid, payload):
        return False
    poller.emit_event(init, poller.event_skeleton(
        f"{correlation_id}/{fid}", locate.FEATURE_DISPATCHED, "pm", poller.pm_version(), payload,
    ), dry_run)
    return True


def find_adopted_dir(repo_path: Path, correlation_id: str, fid: str) -> Path | None:
    """Return the .specfuse/features/<dir> for a given initiative feature, or None."""
    feats = repo_path / ".specfuse" / "features"
    if not feats.is_dir():
        return None
    prefix = f"{correlation_id}-{fid}-"
    for d in feats.iterdir():
        if d.is_dir() and d.name.startswith(prefix):
            return d
    return None


def all_gates_passed(feature_dir: Path) -> bool:
    """True iff every GATE-NN.md in the feature dir has status: passed."""
    gates = sorted(feature_dir.glob("GATE-*.md"))
    if not gates:
        return False
    for g in gates:
        fm = parse_frontmatter(g)
        if fm.get("status") != "passed":
            return False
    return True


def any_gate_awaiting_review(feature_dir: Path) -> bool:
    for g in sorted(feature_dir.glob("GATE-*.md")):
        if parse_frontmatter(g).get("status") == "awaiting_review":
            return True
    return False


def plan_complete(feature_dir: Path) -> bool:
    """True iff loop.py has fired on_feature_complete for this feature.

    loop.py writes `status: complete` to PLAN.md inside on_feature_complete
    (after opening the PR and flipping the GitHub issue label). This is the
    canonical signal that the feature is fully done — not just gates-passed,
    but the close-out side-effects have run.
    """
    plan = feature_dir / "PLAN.md"
    if not plan.is_file():
        return False
    return parse_frontmatter(plan).get("status") == "complete"


def set_frontmatter_field(path: Path, key: str, value: str) -> None:
    """Replace a single key's value in a file's YAML frontmatter."""
    text = path.read_text()
    if not text.startswith("---"):
        raise ValueError(f"{path} has no frontmatter")
    end = text.index("\n---", 3)
    block = text[3:end].splitlines()
    pat = re.compile(rf"^{re.escape(key)}:")
    for i, line in enumerate(block):
        if pat.match(line):
            block[i] = f"{key}: {value}"
            break
    else:
        block.append(f"{key}: {value}")
    path.write_text("---\n" + "\n".join(block) + text[end:])


# Display labels for the per-feature post-pass statuses tracked in feature_status.
# Keep terse: one line per feature in the summary table.
STATUS_LABELS = {
    "done": "done (PR opened)",
    "complete_now": "completed this pass (PR opened)",
    "awaiting_review": "awaiting human gate review",
    "awaiting_review_now": "awaiting human gate review (this pass)",
    "unarmed": "draft WUs not armed",
    "unarmed_now": "draft WUs not armed (this pass)",
    "pending": "in-progress (gates not all passed)",
    "blocked": "blocked — needs human attention",
    "loop_missing": "loop not installed in repo",
    "not_adopted": "not adopted (no branch, no feature dir)",
    "main": "adopted in main but no branch yet",
    "dispatch_failed": "loop dispatch failed",
    "unclear": "loop exited 0 in unclear state",
    "loop_error": "loop crashed (rc!=0,1,2)",
    "dry_run": "would dispatch (dry-run)",
    "repo_missing": "component repo checkout missing",
    "waiting_resource": "waiting on a shared resource (retried next pass)",
    "waiting_regen": "waiting for a regeneration to be green (retried next pass)",
    "could_not_run": "could not run — a preflight check failed (no attempt made)",
    "over_budget": "not started — a limit of project/limits.yml was reached",
    "stopped": "not started — `specfuse pm stop` is in place",
}


def emit_summary(correlation_id: str, impl_entries: list[dict],
                 feature_status: dict[str, str], qa_ready: list[dict],
                 all_impl_done: bool, any_ran: bool,
                 waits: dict[str, str] | None = None,
                 stops: dict[str, str] | None = None,
                 regens: list[dict] | None = None,
                 halts: dict[str, str] | None = None) -> None:
    """Final status block + recommended-next-action line.

    Replaces the old `[idle] ... QA features ready ...` blob with a grouped
    summary the operator can scan in one glance, followed by a concrete
    recommendation (or a clean "nothing to do" when the initiative is done).
    """
    print()
    print("=" * 60)
    print(f"PASS SUMMARY — {correlation_id}")
    print("=" * 60)

    if not impl_entries:
        print("  (no impl features in registry)")
    else:
        # Group by status for a quick visual scan.
        from collections import defaultdict
        groups: dict[str, list[str]] = defaultdict(list)
        for entry in impl_entries:
            fid = entry["id"]
            s = feature_status.get(fid, "pending")
            groups[s].append(fid)
        print(f"  IMPL: {len(impl_entries)} features total")
        # Order: done first, then live-progress, then problems.
        order = ["done", "complete_now", "awaiting_review", "awaiting_review_now",
                 "unarmed", "unarmed_now", "pending", "waiting_resource", "waiting_regen",
                 "could_not_run", "over_budget", "stopped", "main", "blocked",
                 "dispatch_failed", "unclear", "loop_error", "not_adopted",
                 "loop_missing", "dry_run", "repo_missing"]
        for s in order:
            ids = sorted(groups.get(s, []))
            if not ids:
                continue
            print(f"    [{s:>20}] {len(ids):>2} — {', '.join(ids)}")

    for r in regens or []:
        what = "done" if r["done"] else (r.get("status") or regen.UNCHECKED)
        detail = f" — {r['detail']}" if r.get("detail") else ""
        print(f"  REGEN: {r['fid']} ({r['repo']}) {what}{detail} (not driven by runner)")

    if qa_ready:
        print(f"  QA  : {len(qa_ready)} features (not driven by runner)")
        for f in qa_ready:
            print(f"    {f['fid']:>3} ({f['ftype']:>13}) — {f['repo']}")
    else:
        print("  QA  : (no QA features in registry)")

    # ---- recommended-next ----
    print()
    print("RECOMMENDED NEXT")
    print("-" * 60)
    actions = _recommended_actions(impl_entries, feature_status, qa_ready,
                                   all_impl_done, any_ran, waits, stops, correlation_id, regens,
                                   halts)
    if not actions:
        print("  Nothing to do — every feature is done or awaiting a downstream actor.")
    else:
        for i, action in enumerate(actions, 1):
            print(f"  {i}. {action}")
    print()


def _recommended_actions(impl_entries: list[dict], feature_status: dict[str, str],
                         qa_ready: list[dict], all_impl_done: bool,
                         any_ran: bool, waits: dict[str, str] | None = None,
                         stops: dict[str, str] | None = None,
                         correlation_id: str = "<INIT>",
                         regens: list[dict] | None = None,
                         halts: dict[str, str] | None = None) -> list[str]:
    """Compose a prioritized list of concrete next-action strings.

    Each string starts with a verb and ends with the exact command or pointer
    the operator needs. Highest-priority blockers first.
    """
    actions: list[str] = []
    by_status: dict[str, list[str]] = {}
    for entry in impl_entries:
        s = feature_status.get(entry["id"], "pending")
        by_status.setdefault(s, []).append(entry["id"])

    # Blocked: human must unblock before anything else moves.
    for fid in sorted(by_status.get("blocked", [])):
        actions.append(
            f"UNBLOCK {fid}: read the feature's events.jsonl + work/ for failure detail; "
            f"resolve the blocker, then re-run `specfuse runner`."
        )
    # A regeneration that is not done (#228): its failure is the regen entry's, and the
    # features that wait for it were not started.
    for r in regens or []:
        if r["done"]:
            continue
        held = f" {', '.join(r['holds'])} wait for it." if r["holds"] else ""
        whose = (f"not against a work unit of {', '.join(r['holds'])}" if r["holds"]
                 else "not against a work unit")
        detail = f" ({r['detail']})" if r.get("detail") else ""
        actions.append(
            f"REGEN {r['fid']}: the regeneration in {r['repo']} is {r.get('status') or regen.UNCHECKED}"
            f"{detail}.{held} Get the component's gates green on the regen branch and merge it; a "
            f"failure is reported against {r['fid']}, {whose}: record the generator issue in "
            f"`next_step.blocked_by` (`kind: issue`, `feature: {r['fid']}`). `specfuse pm status "
            f"--github --initiative {correlation_id}` shows its checks."
        )
    # Limits and the stop switch (#249): nothing more was started for the initiative.
    stopped_fids = sorted(by_status.get("stopped", []))
    if stopped_fids:
        why = (halts or {}).get(stopped_fids[0], "a stop is in place")
        actions.append(
            f"STOPPED {', '.join(stopped_fids)}: {why}. Nothing more is started; "
            f"`specfuse pm resume --initiative {correlation_id}` (or `specfuse pm resume` for a "
            f"stop on every initiative) lifts it."
        )
    budget_fids = sorted(by_status.get("over_budget", []))
    if budget_fids:
        why = (halts or {}).get(budget_fids[0], "a limit was reached")
        actions.append(
            f"OVER BUDGET {', '.join(budget_fids)}: {why}. Nothing more is started for "
            f"{correlation_id}. Raise the limit in project/limits.yml (`initiatives.{correlation_id}`) "
            f"if the spend is expected, then re-run `specfuse runner`; `specfuse pm limits "
            f"--initiative {correlation_id}` shows the spend per feature."
        )
    # Could not run (#224): a preflight check failed, so the loop was not started.
    for fid in sorted(by_status.get("could_not_run", [])):
        actions.append(
            f"FIX ENVIRONMENT {fid}: {(stops or {}).get(fid, 'a preflight check failed')}. "
            f"Nothing ran and no attempt was counted. Fix it, confirm with "
            f"`specfuse pm preflight --initiative {correlation_id} --feature {fid}`, "
            f"then re-run `specfuse runner`."
        )
    # Awaiting human gate review.
    review_fids = sorted(by_status.get("awaiting_review_now", []) + by_status.get("awaiting_review", []))
    for fid in review_fids:
        actions.append(
            f"REVIEW {fid}: read the feature's GATE-NN-REVIEW.md (or the most-recent WU-93 "
            f"plan-next body), then re-run `specfuse runner --approve` to pass the gate."
        )
    # Unarmed draft WUs.
    unarmed_fids = sorted(by_status.get("unarmed_now", []) + by_status.get("unarmed", []))
    for fid in unarmed_fids:
        actions.append(
            f"ARM {fid}: re-run `specfuse runner --approve` to arm the draft WUs."
        )
    # Adopted-in-main features (loop's first pass needs to run to create the branch).
    main_fids = sorted(by_status.get("main", []))
    for fid in main_fids:
        actions.append(
            f"BOOTSTRAP {fid}: re-run `specfuse runner` — the loop's first pass will "
            f"create the feature branch in the component repo's main checkout and commit the "
            f"adoption."
        )
    # Not adopted at all.
    not_adopted = sorted(by_status.get("not_adopted", []))
    for fid in not_adopted:
        actions.append(
            f"ADOPT {fid}: the poller should have adopted this feature; "
            f"re-run `specfuse runner` to retry, or run `/adopt-feature` (wraps "
            f"`python -m specfuse.loop.adopt_feature <slug> <issue#>`) in the component repo."
        )
    # Loop missing in a repo.
    loop_missing = sorted(by_status.get("loop_missing", []))
    if loop_missing:
        actions.append(
            f"INSTALL LOOP: features {', '.join(loop_missing)} are in a component repo whose "
            f"loop install is missing: {poller.LOOP_MISSING_HINT}."
        )
    # Waiting for a regeneration (#228): nothing to fix in the feature itself.
    for fid in sorted(by_status.get("waiting_regen", [])):
        actions.append(
            f"WAIT {fid}: {(waits or {}).get(fid, 'a regeneration it depends on is not done')}. "
            f"Re-run `specfuse runner` once the regen entry is done; every pass retries."
        )
    # Waiting on a shared resource (#209): nothing to fix, only to wait for the holder.
    for fid in sorted(by_status.get("waiting_resource", [])):
        actions.append(
            f"WAIT {fid}: {(waits or {}).get(fid, 'a resource it needs is held')}. "
            f"Re-run `specfuse runner` once it is free; every pass retries."
        )
    # In-progress (gates not all passed) — runner just needs to keep going.
    pending = sorted(by_status.get("pending", []))
    if pending and not (review_fids or unarmed_fids):
        actions.append(
            f"GRIND {len(pending)} feature(s) — {', '.join(pending)}: re-run "
            f"`specfuse runner` to advance their gates."
        )
    # QA dispatcher needed. A QA feature is "unblocked now" iff every dep FID is in
    # `done` or `complete_now` (impl feature) — QA deps reference sibling FIDs in
    # the same initiative graph.
    done_fids = {fid for fid, s in feature_status.items() if s in ("done", "complete_now")}
    done_fids |= {r["fid"] for r in regens or [] if r["done"]}  # a regen entry is a dependency too
    unblocked_qa = [f for f in qa_ready if all(d in done_fids for d in f["depends_on"])]
    blocked_qa = [f for f in qa_ready if f not in unblocked_qa]
    if unblocked_qa:
        ids = ", ".join(f["fid"] for f in unblocked_qa)
        actions.append(
            f"DISPATCH {len(unblocked_qa)} unblocked QA feature(s) ({ids}) — "
            f"`python3 -m specfuse.orchestrator.qa_dispatcher` (runner does not drive QA)."
        )
    if blocked_qa:
        ids = ", ".join(f["fid"] for f in blocked_qa)
        actions.append(
            f"WAIT on {len(blocked_qa)} QA feature(s) blocked by impl deps ({ids}) — "
            f"they unblock automatically as their depends_on impl features reach `done`."
        )
    if all_impl_done and not qa_ready:
        actions.append(
            "INITIATIVE COMPLETE — `specfuse poller` will emit the "
            "`in_progress → done` transition (or run `/initiative-status` manually)."
        )
    return actions


def approve_gate(feature_dir: Path) -> bool:
    """Approve the current pending gate in a feature dir.

    Handles two cases:
      - Draft WUs (unarmed gate): flip all WU-*.md with status: draft -> pending.
      - Gate awaiting review: set the awaiting_review gate to passed, arm any
        draft WUs in the next gate so the runner can continue immediately.

    Returns True if anything was changed.
    """
    changed = False

    # Case 1: pass any gate that is awaiting_review.
    for gate_file in sorted(feature_dir.glob("GATE-*.md")):
        fm = parse_frontmatter(gate_file)
        if fm.get("status") == "awaiting_review":
            set_frontmatter_field(gate_file, "status", "passed")
            print(f"  [approve] {gate_file.name}: awaiting_review -> passed")
            changed = True

    # Case 2: arm any draft WUs (covers both unarmed-gate and next-gate drafts).
    for wu_file in sorted(feature_dir.glob("WU-*.md")):
        fm = parse_frontmatter(wu_file)
        if fm.get("status") == "draft":
            set_frontmatter_field(wu_file, "status", "pending")
            print(f"  [approve] {wu_file.name}: draft -> pending")
            changed = True

    return changed


def approve_and_commit(feature_dir: Path, feature: str, why: str) -> bool:
    """`approve_gate`, then commit its edits: the loop will not start on uncommitted ones
    (#265). False when the commit failed (the reason printed)."""
    approve_gate(feature_dir)
    return feature_commit.commit_folder(feature_dir, f"chore({feature}): {why}")


# --------------------------------------------------------------------------- #
# Arming on plan (#251)
# --------------------------------------------------------------------------- #

AUTO_ARM = "auto-on-plan"
AUTO_ARMED_DIR = resources.RUN_DIR / "auto-armed"


def _gate_number(gate_file: Path, fm: dict) -> int | None:
    if isinstance(fm.get("gate"), int):
        return fm["gate"]
    m = re.match(r"GATE-(\d+)", gate_file.name)
    return int(m.group(1)) if m else None


def just_closed_gate(feature_dir: Path) -> tuple[int, Path] | None:
    """The gate the loop closed last: the highest one `awaiting_review` or `passed`."""
    found = None
    for gate_file in sorted(feature_dir.glob("GATE-*.md")):
        if "-" in gate_file.stem[5:]:
            continue  # GATE-01-REVIEW.md, GATE-01-CRITERIA.md: not a gate
        fm = parse_frontmatter(gate_file)
        number = _gate_number(gate_file, fm)
        if number is not None and fm.get("status") in ("awaiting_review", "passed") \
                and (found is None or number > found[0]):
            found = (number, gate_file)
    return found


def _arm_predicate(feature_dir: Path, gate: int) -> dict | None:
    """The payload of the latest `arm_predicate_evaluated` the loop recorded for *gate*."""
    log = feature_dir / "events.jsonl"
    found = None
    if log.is_file():
        import json

        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            payload = event.get("payload") if isinstance(event, dict) else None
            if event.get("event_type") == "arm_predicate_evaluated" and isinstance(payload, dict) \
                    and payload.get("gate") == gate:
                found = payload
    return found


def _off_plan(feature_dir: Path, gate: int) -> list[str] | None:
    """The loop's reasons the gate went off plan (empty: on plan); None when it cannot say."""
    try:
        from specfuse.loop import gate_eval  # the loop's own predicate, same interpreter
        decision = gate_eval.evaluate_off_plan_signal(feature_dir, gate)
    except Exception:  # noqa: BLE001 - any failure to read the loop's verdict keeps the human
        return None
    return [] if decision.auto else list(decision.reasons)


def arm_verdict(feature_dir: Path, gate: int) -> tuple[bool, str]:
    """`(may arm, why)` for the gate the loop just closed."""
    predicate = _arm_predicate(feature_dir, gate)
    if predicate is None:
        return False, f"the loop recorded no arm predicate for gate {gate}"
    if predicate.get("would_arm") is not True:
        fired = [f"{name}: {v.get('reason')}" for name, v in (predicate.get("classes") or {}).items()
                 if isinstance(v, dict) and v.get("status") != "clean"]
        detail = "; ".join(fired) or predicate.get("evaluation_error") or "would_arm is not true"
        return False, f"the arm predicate withheld gate {gate} ({detail})"
    off = _off_plan(feature_dir, gate)
    if off is None:
        return False, "the loop's off-plan signal could not be read (specfuse-loop not importable)"
    if off:
        return False, f"gate {gate} went off plan ({'; '.join(off)})"
    return True, f"gate {gate} ran on plan and the arm predicate passed"


def auto_arm(state_root: Path, correlation_id: str, entry: dict, feature_dir: Path,
             autonomy_default: str, dry_run: bool) -> str | None:
    """Arm the feature's next gate without the human when the operator allows it and the
    gate ran on plan (#251). Returns why it armed, or None (the reason printed)."""
    if autonomy.setting(state_root, correlation_id, "gate_arm") != AUTO_ARM:
        return None
    fid = entry["id"]
    if (entry.get("autonomy") or autonomy_default) == "supervised":
        print(f"    [review] {correlation_id}/{fid}: supervised, so its gates stay yours")
        return None
    closed = just_closed_gate(feature_dir)
    if closed is None:
        print(f"    [review] {correlation_id}/{fid}: no closed gate found to judge")
        return None
    gate, gate_file = closed
    ok, why = arm_verdict(feature_dir, gate)
    if not ok:
        print(f"    [review] {correlation_id}/{fid} stays for you: {why}")
        return None
    if dry_run:
        print(f"    [dry] {correlation_id}/{fid}: would arm ({why})")
        return None
    approve_gate(feature_dir)
    import datetime as _dt
    import json

    at = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with gate_file.open("a", encoding="utf-8") as fh:
        fh.write(f"\n- {at}: armed by the orchestrator under `gate_arm: {AUTO_ARM}` "
                 f"(project/autonomy.yml, #251): {why}.\n")
    if not feature_commit.commit_folder(
            feature_dir, f"chore({correlation_id}/{fid}): arm after gate {gate} ({AUTO_ARM})"):
        return None
    resources.ensure_run_root(state_root)
    record = state_root / AUTO_ARMED_DIR / f"{correlation_id}-{fid}.jsonl"
    record.parent.mkdir(parents=True, exist_ok=True)
    with record.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"feature": f"{correlation_id}/{fid}", "gate": gate, "at": at,
                             "why": why}) + "\n")
    return why


# --------------------------------------------------------------------------- #
# Poller pass
# --------------------------------------------------------------------------- #

def run_poller(registry: Path, repos_root: Path, dry_run: bool) -> int:
    cmd = [
        sys.executable, str(POLLER),
        "--feature", str(registry),
        "--backend", "loop",
        "--repos-root", str(repos_root),
    ]
    if dry_run:
        cmd.append("--dry-run")
    print(f"\n{'='*60}")
    print("POLLER PASS")
    print(f"{'='*60}")
    result = subprocess.run(cmd, env=herdr.child_env())
    return result.returncode


# --------------------------------------------------------------------------- #
# Loop runner
# --------------------------------------------------------------------------- #

def run_loop(repo_path: Path, feature_dir_name: str, dry_run: bool) -> int:
    loop = poller.loop_command(repo_path, "loop")
    if loop is None:
        print(f"[skip] {repo_path.name}: loop not installed ({poller.LOOP_MISSING_HINT})")
        return 3
    cmd = [*loop, "--feature", feature_dir_name]
    if dry_run:
        cmd.append("--dry-run")
    print(f"\n{'='*60}")
    print(f"LOOP  {repo_path.name} / {feature_dir_name}")
    print(f"{'='*60}")
    result = subprocess.run(cmd, cwd=str(repo_path), env=herdr.child_env())
    return result.returncode


# --------------------------------------------------------------------------- #
# Shared resources (#209) and verification cadence (#211)
# --------------------------------------------------------------------------- #

def resource_guard(state_root: Path, correlation_id: str, entry: dict, repo_slug: str,
                   dry_run: bool, max_running: int | None = None) -> resources.Grant:
    """May this feature start now? Claims its resources when it may (see the module notes)."""
    fid = entry["id"]
    grant = resources.acquire(state_root, correlation_id, fid, repo_slug,
                              resources.feature_needs(entry), dry_run=dry_run,
                              max_running=max_running)
    for warning in grant.warnings():
        print(f"    [warn] {correlation_id}/{fid}: {warning}")
    return grant


def regen_states(registry: Path) -> dict[str, dict]:
    """`{fid: {done, status, detail}}` for every regen entry of the registry (#228), read live:
    the entry's issue (done or not) and, when it names one, its pull request's checks. When
    GitHub cannot be read the entry is not done and `detail` says why: never a guess."""
    init = poller.load_initiative(registry)
    entries = {fid: f for fid, f in init.features.items() if f.regen is not None}
    try:
        poller.hydrate_from_github(init)
    except Exception as exc:  # noqa: BLE001 — gh missing, failing or unreadable: not known
        return {fid: {"done": False, "status": regen.ERROR, "detail": f"could not be read: {exc}"}
                for fid in entries}
    out = {}
    for fid, feat in entries.items():
        ref = regen.pr_ref({regen.FIELD: feat.regen})
        if poller.is_done(feat):
            out[fid] = {"done": True, "status": "done", "detail": "its issue is done"}
            continue
        if ref:
            feat.regen_status = regen.pr_status(ref)
        view = feat.regen_status or {"status": regen.UNCHECKED,
                                     "detail": "its issue is not done and it names no pull request"}
        out[fid] = {"done": poller.is_done(feat), "status": view["status"], "detail": view["detail"]}
    return out


def regen_wait(unmet: list[str], states: dict[str, dict]) -> str:
    """`regen F01 is failing (failed: build)`: what a feature held by regen entries waits for."""
    return "regen " + "; ".join(
        f"{r} is {states.get(r, {}).get('status') or regen.UNCHECKED}"
        + (f" ({states[r]['detail']})" if states.get(r, {}).get("detail") else "")
        for r in unmet)


def hold_for_regen(correlation_id: str, fid: str, unmet: list[str], why: str) -> str:
    """Say that *fid* is not started while the regen entries *unmet* are not done; returns
    its pass status."""
    print(f"[wait] {correlation_id}/{fid}: {why} — loop not started, no attempt counted; the "
          f"failure, if any, is {', '.join(unmet)}'s, not a work unit's of {fid}")
    return "waiting_regen"


def close_notes(state_root: Path, fm: dict) -> dict[str, str]:
    """`{fid: "close runs the full suite (<reason>)" | "close runs the gate's tests plus nearby
    areas (<reason>)"}` for the open implementation features (`specfuse pm verification`).
    Display only: never raises, empty when the plan cannot be computed."""
    try:
        plan = verification.compute(fm, verification.closed_features(state_root, fm))
    except Exception:  # noqa: BLE001 — a display line never fails a pass
        return {}
    labels = {verification.FULL: "full suite", verification.AREA: "gate's tests plus nearby areas"}
    return {f["id"]: f"close runs the {labels[f['close']]} ({f['reason']})"
            for f in plan["features"] if f.get("close")}


# --------------------------------------------------------------------------- #
# Herdr (#175)
# --------------------------------------------------------------------------- #

# Feature statuses whose loop stopped for a person. The runner keeps child drivers quiet
# (it owns the terminal), so it shows what each would have reported: `blocked` for every
# stop but completion. Once seen, a stop keeps the initiative blocked until the runner exits.
STOPPED_STATUSES = {"blocked", "awaiting_review", "awaiting_review_now",
                    "unarmed", "unarmed_now", "loop_error", "could_not_run",
                    "over_budget", "stopped"}


def write_summary_json(path: str | None, correlation_id: str, rc: int,
                       feature_status: dict[str, str], waits: dict[str, str],
                       stops: dict[str, str], halts: dict[str, str], all_done: bool) -> None:
    """The pass summary as JSON, for a caller that drives the runner (`supervisor.py`, #250)."""
    if not path:
        return
    import json

    Path(path).write_text(json.dumps({
        "initiative": correlation_id, "exit": rc, "all_impl_done": all_done,
        "feature_status": feature_status, "waits": waits, "stops": stops, "halts": halts,
    }, indent=2) + "\n", encoding="utf-8")


class HerdrLine:
    """The runner's one line in Herdr: the initiative's state, not the last child's."""

    def __init__(self, registry: Path, state_root: Path, correlation_id: str, dry_run: bool):
        self.registry = registry
        self.state_root = state_root
        self.reporter = herdr.Reporter(correlation_id, active=not dry_run)
        self.stopped: set[str] = set()

    def note(self, feature_status: dict[str, str]) -> None:
        self.stopped |= {fid for fid, s in feature_status.items() if s in STOPPED_STATUSES}

    def update(self, feature_status: dict[str, str] | None = None) -> None:
        """Report while driving: `working`, or `blocked` once anything stopped."""
        self.note(feature_status or {})
        state = herdr.initiative_state(self.registry, self.state_root,
                                       stopped=self.stopped, driving=True)
        self.reporter.report(state or (herdr.BLOCKED if self.stopped else herdr.WORKING))

    def finish(self, rc: int | None) -> None:
        """Report the state the runner leaves behind, then hold it if the operator asked."""
        if rc is None or rc != 0:
            state = herdr.BLOCKED
        else:
            state = herdr.initiative_state(self.registry, self.state_root, stopped=self.stopped)
        self.reporter.report(state)
        if rc is not None and herdr.hold_requested():
            self.reporter.hold()


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main() -> int:
    ap = argparse.ArgumentParser(description="Initiative runner — poller + loop for each repo.")
    ap.add_argument("--feature", help="Path to an initiative registry .md (default: newest).")
    ap.add_argument("--dry-run", action="store_true",
                    help="Pass --dry-run to both poller and loop; no writes, no dispatch.")
    ap.add_argument("--approve", action="store_true",
                    help="Approve the current gate (arm draft WUs / pass awaiting_review) "
                         "then continue running.")
    ap.add_argument("--repos-root", default=None,
                    help="Parent dir holding component repo checkouts.")
    ap.add_argument("--summary-json", default=None, metavar="PATH",
                    help="Also write the pass summary as JSON to PATH (the supervisor reads it, "
                         "#250): {initiative, exit, feature_status, waits, stops, halts}.")
    args = ap.parse_args()
    self_provision_if_stale(paths.state_root())
    if args.repos_root is None:
        args.repos_root = str(paths.state_root().parent)

    registry = Path(args.feature) if args.feature else find_default_registry()
    if not registry.is_file():
        sys.stderr.write(f"error: registry not found: {registry}\n")
        return 3

    repos_root = Path(args.repos_root)
    fm = parse_frontmatter(registry)
    correlation_id = fm["correlation_id"]
    involved_repos: list[str] = fm.get("involved_repos", [])

    print(f"runner: {correlation_id}  repos={[r.split('/')[-1] for r in involved_repos]}")
    if args.dry_run:
        print("(dry-run mode — no writes)")

    # Own the terminal before any child starts, so the drivers stay quiet in Herdr (#175).
    herdr.claim()
    line = HerdrLine(registry, paths.state_root(), correlation_id, args.dry_run)
    rc = None
    try:
        rc = drive(args, registry, repos_root, correlation_id, involved_repos, line)
        return rc
    finally:
        line.finish(rc)


def drive(args: argparse.Namespace, registry: Path, repos_root: Path, correlation_id: str,
          involved_repos: list[str], line: HerdrLine) -> int:
    """Poller pass + one loop pass per cycle; returns the runner's exit code."""
    state_root = paths.state_root()
    # Outer loop: poller + one loop pass per cycle.
    # Exits on any non-clean state; re-run after human intervention.
    while True:
        line.update()
        # 1. Poller pass — adopt newly-ready impl features, flip pending→ready labels.
        rc = run_poller(registry, repos_root, args.dry_run)
        if rc != 0:
            sys.stderr.write(f"error: poller exited {rc}\n")
            return 3

        # 2. Re-read registry to get current graph (poller may have changed labels).
        fm = parse_frontmatter(registry)
        notes = close_notes(state_root, fm)

        # Partition features by type and collect impl features per repo.
        impl_by_repo: dict[str, list[dict]] = {r: [] for r in involved_repos}
        qa_ready: list[dict] = []

        graph = fm.get("feature_graph") or fm.get("task_graph") or []
        # Regeneration entries (#228): never loop-driven; their dependents wait for them.
        regen_entries = [e for e in graph if regen.is_regen(e)]
        regen_state = regen_states(registry) if regen_entries else {}
        regen_done = {fid for fid, s in regen_state.items() if s["done"]}
        regens = [{"fid": e["id"], "repo": e["assigned_repo"],
                   "holds": sorted(g["id"] for g in graph
                                   if e["id"] in regen.unmet(g["id"], graph, set())),
                   **regen_state.get(e["id"], {"done": False, "status": regen.UNCHECKED,
                                               "detail": None})}
                  for e in regen_entries]

        for entry in graph:
            if regen.is_regen(entry):
                continue
            ftype: str = entry["type"]
            fid: str = entry["id"]
            repo: str = entry["assigned_repo"]
            if ftype.startswith("qa_"):
                # QA readiness is reported; runner does not drive them.
                qa_ready.append({
                    "fid": fid, "ftype": ftype, "repo": repo,
                    "depends_on": entry.get("depends_on", []) or [],
                })
                continue
            if repo in impl_by_repo:
                impl_by_repo[repo].append(entry)

        # 3. Run loop for each impl feature in each repo, sequential.
        # Each feature lives on its own branch (`feat/<encoded-id>-*`) with the
        # .specfuse/features/<dir> populated by adopt_feature.py. We materialize
        # one git worktree per feature so the loop sees the right tree without
        # branch-juggling in the main checkout.
        any_ran = False
        retry = False  # set to True by --approve to skip the completion check and re-poll
        # Per-feature post-pass status for the final summary. Key: fid; value: one of:
        #   done, complete_now, awaiting_review, awaiting_review_now, unarmed, unarmed_now,
        #   blocked, loop_missing, not_adopted, dispatch_failed.
        feature_status: dict[str, str] = {}
        waits: dict[str, str] = {}  # fid -> who holds the resource it waits for (#209)
        stops: dict[str, str] = {}  # fid -> the preflight check that stopped its dispatch (#224)
        halts: dict[str, str] = {}  # fid -> the limit or stop that kept it from starting (#249)
        caps, cap_problems = limits.load_config(state_root)
        for problem in cap_problems:
            print(f"[warn] {problem}")
        for repo_slug in involved_repos:
            main_path = repo_checkout(repos_root, repo_slug)
            if poller.loop_command(main_path, "loop") is None:
                print(f"[skip] {repo_slug}: loop not installed ({poller.LOOP_MISSING_HINT})")
                for entry in impl_by_repo.get(repo_slug, []):
                    feature_status[entry["id"]] = "loop_missing"
                continue

            for entry in sorted(impl_by_repo.get(repo_slug, []), key=lambda e: e["id"]):
                fid = entry["id"]
                line.update(feature_status)
                # Regeneration gate (#228): the regen entries this feature still waits for.
                unmet = regen.unmet(fid, graph, regen_done)
                if unmet:
                    waits[fid] = regen_wait(unmet, regen_state)

                wt_path, wt_status = feature_worktree(repos_root, repo_slug, correlation_id, fid,
                                                      args.dry_run)
                if wt_path is None and unmet:
                    feature_status[fid] = hold_for_regen(correlation_id, fid, unmet, waits[fid])
                    continue
                if wt_path is None:
                    feature_status[fid] = wt_status or "not_adopted"
                    print(f"[skip] {correlation_id}/{fid}: {wt_status} in {repo_slug}")
                    continue
                feature_dir = find_adopted_dir(wt_path, correlation_id, fid)
                if feature_dir is None and unmet:
                    feature_status[fid] = hold_for_regen(correlation_id, fid, unmet, waits[fid])
                    continue
                if feature_dir is None:
                    print(f"[skip] {correlation_id}/{fid}: branch found but no "
                          f".specfuse/features/{correlation_id}-{fid}-* dir in worktree {wt_path}")
                    feature_status[fid] = "not_adopted"
                    continue

                if plan_complete(feature_dir):
                    print(f"[done] {correlation_id}/{fid} — complete (PR opened)")
                    feature_status[fid] = "done"
                    continue
                # all_gates_passed but not yet complete: fall through to run loop once
                # more so on_feature_complete fires (opens PR, writes status: complete).
                if unmet:
                    feature_status[fid] = hold_for_regen(correlation_id, fid, unmet, waits[fid])
                    continue

                # The install check above ran against main_path; the worktree's branch may predate
                # the legacy scripts, so re-resolve here rather than let run_loop's rc 3 read as a crash.
                if poller.loop_command(wt_path, "loop") is None:
                    print(f"[skip] {correlation_id}/{fid}: loop not installed in worktree {wt_path} "
                          f"({poller.LOOP_MISSING_HINT})")
                    feature_status[fid] = "loop_missing"
                    continue

                # Limits and the stop switch (#249): start nothing more once one applies.
                held = limits.halt(state_root, repos_root, correlation_id, graph, limits=caps)
                if held is not None:
                    halts[fid] = held.reason
                    feature_status[fid] = held.status
                    print(f"[{held.status.replace('_', ' ')}] {correlation_id}/{fid}: loop not "
                          f"started — {held.reason}")
                    continue
                # Shared resources (#209): wait, not fail, while one it needs is held.
                grant = resource_guard(state_root, correlation_id, entry, repo_slug, args.dry_run,
                                       caps.max_running)
                if not grant.ok:
                    waits[fid] = grant.message()
                    feature_status[fid] = "waiting_resource"
                    print(f"[wait] {correlation_id}/{fid}: {waits[fid]} — left waiting; "
                          f"the next pass retries")
                    continue
                # Preflight (#224): could not run, not blocked, when a check it declares fails.
                checks = preflight.guard(state_root, correlation_id, fid, entry, dry_run=args.dry_run)
                if checks is not None and not checks.ok:
                    grant.release()
                    stops[fid] = checks.summary()
                    feature_status[fid] = "could_not_run"
                    print(f"[could not run] {correlation_id}/{fid}: loop not started, no attempt "
                          f"counted")
                    for message_line in checks.message().splitlines():
                        print(f"    {message_line}")
                    continue
                if checks is not None:
                    print(f"    [preflight] {correlation_id}/{fid}: {checks.passed_line()}")
                if fid in notes:
                    print(f"    [verification] {correlation_id}/{fid}: {notes[fid]}")

                # Run the loop for this feature inside its worktree (or main, when wt_status == "main").
                any_ran = True
                try:
                    record_dispatch(correlation_id, repo_slug, fid, wt_path, feature_dir, args.dry_run)
                    rc = run_loop(wt_path, feature_dir.name, args.dry_run)
                finally:
                    grant.release()

                if rc == 0:
                    if args.dry_run:
                        feature_status[fid] = "dry_run"
                        # In dry-run, no real grind happens — annotate and continue.
                        continue
                    if plan_complete(feature_dir):
                        print(f"\n[complete] {correlation_id}/{fid} — feature done (PR opened).")
                        feature_status[fid] = "complete_now"
                    elif any_gate_awaiting_review(feature_dir):
                        if args.approve:
                            print(f"\n[approve] Approving gate for {correlation_id}/{fid}:")
                            if approve_and_commit(feature_dir, f"{correlation_id}/{fid}",
                                                  "approve gate (--approve)"):
                                retry = True
                                break
                            feature_status[fid] = "awaiting_review_now"
                            continue
                        armed = auto_arm(state_root, correlation_id, entry, feature_dir,
                                         fm.get("autonomy_default", "review"), args.dry_run)
                        if armed:
                            print(f"\n[auto-arm] {correlation_id}/{fid}: {armed}")
                            retry = True
                            break
                        feature_status[fid] = "awaiting_review_now"
                    else:
                        feature_status[fid] = "unclear"

                elif rc == 1:
                    # A unit the environment refused, re-armed under the human's standing
                    # authorization once the feature's preflight passes again (#252).
                    if not args.dry_run and rearm.standing_rearm(state_root, correlation_id, entry,
                                                                 feature_dir, args.dry_run):
                        retry = True
                        break
                    feature_status[fid] = "blocked"

                elif rc == 2:
                    if args.approve:
                        print(f"\n[approve] Arming draft WUs for {correlation_id}/{fid}:")
                        if approve_and_commit(feature_dir, f"{correlation_id}/{fid}",
                                              "arm drafted units (--approve)"):
                            retry = True
                            break
                        feature_status[fid] = "unarmed_now"
                        continue
                    armed = auto_arm(state_root, correlation_id, entry, feature_dir,
                                     fm.get("autonomy_default", "review"), args.dry_run)
                    if armed:
                        print(f"\n[auto-arm] {correlation_id}/{fid}: {armed}")
                        retry = True
                        break
                    feature_status[fid] = "unarmed_now"

                else:
                    sys.stderr.write(f"loop exited {rc} for {fid} — unexpected\n")
                    feature_status[fid] = "loop_error"

        # If --approve triggered a gate approval, skip completion check and re-poll.
        if retry:
            continue

        # 4. Check overall completion + emit the final summary.
        # Backfill feature_status for impl features whose dispatch loop didn't touch them
        # this pass (already done before the pass started, etc.). Then group + report.
        impl_entries = [
            entry for repo_slug in involved_repos
            for entry in impl_by_repo.get(repo_slug, [])
        ]
        for repo_slug in involved_repos:
            for entry in impl_by_repo.get(repo_slug, []):
                fid = entry["id"]
                if fid in feature_status:
                    continue
                wt, wt_status = feature_worktree(repos_root, repo_slug, correlation_id, fid, args.dry_run)
                if wt is None:
                    feature_status[fid] = wt_status or "not_adopted"
                    continue
                fdir = find_adopted_dir(wt, correlation_id, fid)
                if fdir is None:
                    feature_status[fid] = "not_adopted"
                elif plan_complete(fdir):
                    feature_status[fid] = "done"
                elif any_gate_awaiting_review(fdir):
                    feature_status[fid] = "awaiting_review"
                else:
                    feature_status[fid] = "pending"

        line.note(feature_status)
        done_total = sum(1 for s in feature_status.values() if s in ("done", "complete_now"))
        all_impl_done = bool(impl_entries) and done_total == len(impl_entries)
        emit_summary(correlation_id, impl_entries, feature_status, qa_ready,
                     all_impl_done, any_ran, waits, stops, regens, halts)
        # A limit or a stop (exit 4) outranks a feature that could not run (exit 3, a missing
        # prerequisite): both are not clean stops.
        rc = limits.EXIT_HALTED if halts else (3 if stops else 0)
        write_summary_json(getattr(args, "summary_json", None), correlation_id, rc,
                           feature_status, waits, stops, halts, all_impl_done)
        return rc


if __name__ == "__main__":
    sys.exit(main())
