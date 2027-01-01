"""`specfuse pm` CLI: `init` / `upgrade` dispatch (FEAT-2026-0002/T01, gate 1).

`init <dir>` scaffolds the user-owned state repo (FEAT-2026-0002/T02): the
`features/`, `events/`, `project/`, `inbox/`, `overrides/` dirs and a starter
`roadmap.md`, replicating the state-repo half of the retired fork-era setup script. Seed
content is embedded below as packaged data (compiled into this module, not
read from a path in the orchestrator source tree) so it ships with the wheel.

`init <dir>` additionally (FEAT-2026-0002/T03): wires `.claude/settings.json` +
`.claude/CLAUDE.md` (marketplace, plugin, and deny-specs-edit hook — merge-safe,
add-if-absent), provisions the substrate under `shared/` (the rules CLAUDE.md
loads and `shared/hooks/deny-specs-edit.py`, which the hook runs; #172), and
writes `project/NEXT_STEPS.md` — the remainder of the
`scripts/setup.sh` replacement. It also seeds `project/README.md` and the two
specs-seam contracts the authoring kit reads, `project/specs-handoff-contract.md`
and `project/coordination-conventions.md`, from the packaged templates under
`paths.substrate("templates")` (#173), `project/readiness.yml`, which
`specfuse pm readiness` reads (#213), `project/resources.yml`, the shared execution
resources the runner serializes features on (#209), `project/preflight.yml`, the checks
the runner and the QA dispatcher run before starting a feature that needs a host (#224), and
`project/planning.yml`, the size bound of an implementation feature (#226), and
`project/limits.yml`, what one initiative may spend and how many features run at once (#249),
`project/autonomy.yml`, the transitions the orchestrator may take alone (#254),
`project/merge.yml`, the repos handed to GitHub's auto-merge and their thresholds (#255),
`project/generation.yml`, how the project runs its code generator (#271), and
`project/role-notes.md`, the project facts each agent reads after its role file (#276).
`gh repo create` and the interactive
org/repo prompts stay out of scope (operator-run or a later flag).

`init` is local-first (FEAT-2026-0001/T01): it does NOT run `git init` unless
`--git` is passed, and even then it skips `git init` when `<dir>` already sits
inside a git repo (walking up parent directories) so it never nests a repo
inside one that already exists.

`init --target <component|specs> <repo>` (and `init --all`, `init --help`)
forward to `specfuse.orchestrator.init.main`, the pre-existing
ownership-manifest-driven substrate installer — a distinct concern (installing
the orchestrator's substrate into *other* repos) predating this feature.

`init <dir>` and `upgrade <dir>` also install the orchestration repo's own CI,
`.github/workflows/specfuse-validate.yml` from `shared/ci/orchestration/` (#191): it checks
the event lines and registry frontmatter a pull request adds. The file is orchestrator-owned
while it carries the `# specfuse:managed` marker line and is replaced on every run; once the
operator deletes that line it is theirs and is left alone (`_ORCHESTRATION_WORKFLOWS`).

`upgrade [--dry-run] <dir>` (FEAT-2026-0002/T04, gate 2; options #144) copies the frozen substrate tree
from the installed wheel (`paths.substrate()`) into the consumer's `shared/`
mount, overwriting managed files in place. The mount name is derived from
`_RULES_SENTINEL` so it can never drift out of step with the `.claude/CLAUDE.md`
`@shared/rules/...` wiring `_write_claude_md` writes in `init`. The consumer's
user-owned state (`STATE_DIRS` + `roadmap.md`) is never modified: beyond the substrate
mount, the `.claude/` wiring and the managed workflow, `upgrade` only creates the `project/`
seed files (`_PROJECT_SEEDS`) that are missing, and never modifies one that exists.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from specfuse.orchestrator import __version__, paths

STATE_DIRS = ("features", "events", "project", "inbox", "overrides")

# Program name for usage lines and user-facing error text. The suite is driven
# through the single `specfuse` command (`specfuse pm ...`); the flat
# `specfuse-orchestrator` console script is a deprecated alias kept for
# standalone installs, so the subcommand form is what we advertise either way.
_PROG = "specfuse pm"

# Stamp file written under the substrate mount recording the wheel version
# that last provisioned it; self_provision_if_stale() compares against this
# to skip re-copying the tree on every steady-state driver run.
_SUBSTRATE_VERSION_STAMP = ".substrate-version"

# --- .claude wiring constants (mirror this repo's own .claude/settings.json,
# which is itself the downstream-facing constant: specfuse/loop/scaffold.py's
# _write_settings_json uses the identical marketplace/plugin shape). ---
_MARKETPLACE_KEY = "specfuse"
_MARKETPLACE_VALUE: dict = {
    "source": {
        "source": "github",
        "repo": "specfuse/specfuse",
    },
}
_PLUGIN_KEY = "specfuse@specfuse"
# The deny-specs-edit guard ships in the substrate (shared/hooks/), so `init` and
# `upgrade` provision the script along with the rules it enforces (#172). The
# command fails open: with the script missing it warns and allows the call, never
# exit 2 (a PreToolUse exit 2 blocks every edit in the repo).
_DENY_HOOK_MATCHER = "Edit|Write|MultiEdit|NotebookEdit"
_DENY_HOOK_COMMAND = (
    'f="$CLAUDE_PROJECT_DIR/shared/hooks/deny-specs-edit.py"; '
    'if [ -f "$f" ]; then python3 "$f"; '
    'else echo "specfuse: $f is missing, so the specs-edit guard is off; '
    'run specfuse pm upgrade" >&2; fi'
)
_DENY_HOOK_ENTRY: dict = {
    "matcher": _DENY_HOOK_MATCHER,
    "hooks": [{"type": "command", "command": _DENY_HOOK_COMMAND}],
}
# What init/upgrade wired before #172: a script path nothing ever wrote, which
# blocked every edit. `upgrade` replaces this exact entry with _DENY_HOOK_ENTRY, unless
# the repo has that script of its own.
_LEGACY_DENY_HOOK_SCRIPT = Path("scripts") / "hooks" / "deny-specs-edit.py"
_LEGACY_DENY_HOOK_ENTRY: dict = {
    "matcher": _DENY_HOOK_MATCHER,
    "hooks": [
        {
            "type": "command",
            "command": 'python3 "$CLAUDE_PROJECT_DIR/scripts/hooks/deny-specs-edit.py"',
        }
    ],
}

_RULES_BLOCK = (
    "## Specfuse orchestrator binding rules (read before any session)\n"
    "@shared/rules/correlation-ids.md\n"
    "@shared/rules/escalation-protocol.md\n"
    "@shared/rules/never-touch.md\n"
    "@shared/rules/override-registry.md\n"
    "@shared/rules/role-switch-hygiene.md\n"
    "@shared/rules/security-boundaries.md\n"
    "@shared/rules/state-vocabulary.md\n"
    "@shared/rules/verify-before-report.md\n"
)
_RULES_SENTINEL = "@shared/rules/never-touch.md"

_NEXT_STEPS_TEMPLATE = """\
# Next steps — {project_name}

Generated by `specfuse pm init`.

This orchestration repo's state dirs (`features/`, `events/`, `project/`,
`inbox/`, `overrides/`, `roadmap.md`) are scaffolded and `.claude/` is wired
(marketplace, plugin, deny-specs-edit hook).

## 1. Install the plugin (done)

`init` already wired `.claude/settings.json` for
`/plugin install specfuse-orchestrator@specfuse`. Nothing to do here unless
you're setting up a second machine.

## 2. Pick where this state lives

`init` doesn't require a repo of its own — pick whichever of these three
shapes fits, now or later:

- **Dedicated repo.** This directory is (or becomes) its own git repo,
  pushed to its own remote. Best when several people share this
  orchestration state.
- **Subdir of an existing repo.** This directory lives inside a repo you
  already have (a monorepo, an existing project). No separate remote needed.
- **Local-first.** This directory stays local — no git repo, no remote —
  while you try the loop out. Nothing below requires publishing.

## 3. Run `/onboard`

Open a Claude Code session at this repo and run `/onboard` — the onboarding
agent inventories your repos and drafts a bootstrap checklist or integration
plan.

It also walks the two specs-seam contracts `init` seeded in `project/`:
`specs-handoff-contract.md` (what a handoff manifest from your specs repo must
contain) and `coordination-conventions.md` (the classification, blocker and
direction-of-reference rules at that seam). Both come from the orchestrator's
templates with `TODO(project):` markers where your project must decide
something. The specs repo's authoring kit (`/prepare-handoff`) reads both from
here and stops when either is missing, so fill them in before your first
handoff.

## 4. Publish, whenever you're ready (optional)

None of the above requires a git remote. When/if you want to share or back up
this state, pick the step matching the shape from step 2 — this is optional,
not a precondition for using the loop:

- Dedicated repo: `git init` (if not already done) + `git remote add origin
  <url>` + push, or `gh repo create` if you want GitHub to host it. On GitHub,
  `.github/workflows/specfuse-validate.yml` then checks the event lines and
  registry frontmatter each pull request adds; make it a required check if
  you like (`shared/ci/README.md`).
- Subdir of an existing repo: commit this directory into that repo's existing
  history — no new remote needed.
- Local-first: nothing to do; keep working locally for as long as you like.

Once you're ready, draft your first feature and hand it to the loop per
`docs/operator-runbook.md`.
"""

ROADMAP_SEED = """\
---
project: <orchestration repo / installation name>
---

# Initiative roadmap

The master index of this orchestration repo's **initiatives** — the cross-repo,
spec-driven units of product value the orchestrator coordinates. The
initiative-grain analog of the loop's per-repo `roadmap.md`, one level up the
hierarchy: `initiative -> feature -> gate -> work unit`.

**One fact, one home.** This roadmap owns *initiative definitions* and a
*pointer to live state*. The canonical state lives in each initiative's registry
frontmatter at `features/INIT-YYYY-NNNN.md` (`state:`, `feature_graph:`); the
registry owns the feature graph; each dispatched feature's **loop** owns that
feature's gates and work units. When this table and a registry disagree, the
**registry wins**.

The roadmap covers initiatives from `planning` onward. The pre-planning states
`drafting` and `validating` happen in the specs repo's ideation backlog; an
initiative graduates onto this roadmap when the specs agent hands it to the PM
at `planning`.

The index below is generated: `specfuse pm roadmap --write` rewrites what sits between the
two markers from the registries and the event log (one table per track of
`project/tracks.yml`, then each open initiative's next step), and `specfuse pm roadmap --check`
says when it has drifted. Write your own notes outside the markers.

<!-- specfuse:roadmap:begin -->
<!-- specfuse:roadmap:end -->

State (canonical lifecycle): `planning` -> `plan_review` -> `generating` ->
`in_progress` -> (`blocked` <-> `in_progress`) -> `done` / `abandoned`.
Pre-roadmap (specs repo): `drafting` -> `validating` -> `planning`.
"""


def _scaffold_state_dirs(target_dir: Path) -> None:
    """Create the user-owned state dirs + a starter roadmap.md under `target_dir`.

    Idempotent: existing dirs and an existing roadmap.md (or any other
    pre-existing user content) are left untouched.
    """
    for name in STATE_DIRS:
        (target_dir / name).mkdir(parents=True, exist_ok=True)
    roadmap = target_dir / "roadmap.md"
    if not roadmap.exists():
        roadmap.write_text(ROADMAP_SEED)


def _inside_existing_repo(target_dir: Path) -> bool:
    """True if `target_dir` (or an ancestor of it) is already a git repo.

    Walks up from `target_dir`'s resolved path checking for a `.git` entry at
    each level, so a target nested inside an existing repo (e.g. a subdir of a
    monorepo) is correctly detected even though `target_dir` itself has no
    `.git`.
    """
    current = target_dir.resolve()
    while True:
        if (current / ".git").exists():
            return True
        parent = current.parent
        if parent == current:
            return False
        current = parent


def _git_init(target_dir: Path) -> None:
    """git-init `target_dir` if it is not already inside a repo.

    Strictly scoped to `target_dir` via `cwd=`; never touches the orchestrator
    repo's own `.git/`. A no-op when `target_dir` is already inside a repo
    (itself or an ancestor), so existing history is never re-initialized,
    nested, or lost.
    """
    if _inside_existing_repo(target_dir):
        return
    subprocess.run(["git", "init", "--quiet"], cwd=target_dir, check=True)


def _merged_claude_md(target_dir: Path) -> str | None:
    """`.claude/CLAUDE.md` with the binding-rules block added, or None when it already has it."""
    claude_md = target_dir / ".claude" / "CLAUDE.md"
    if not claude_md.exists():
        return _RULES_BLOCK
    existing = claude_md.read_text(encoding="utf-8")
    if _RULES_SENTINEL in existing:
        return None
    if not existing.endswith("\n"):
        existing += "\n"
    return existing + "\n" + _RULES_BLOCK


def _write_claude_md(target_dir: Path) -> None:
    """Write/merge `.claude/CLAUDE.md`'s binding-rules block. Add-if-absent."""
    merged = _merged_claude_md(target_dir)
    if merged is None:
        return
    claude_dir = target_dir / ".claude"
    claude_dir.mkdir(parents=True, exist_ok=True)
    (claude_dir / "CLAUDE.md").write_text(merged, encoding="utf-8")


def _merged_settings(target_dir: Path, *, upgrade: bool = False) -> tuple[dict, bool]:
    """(`.claude/settings.json` with the wiring merged in, whether that changes the file).

    Preserves any existing keys; adds the marketplace + enabledPlugins entries
    and the deny-specs-edit PreToolUse hook only if absent. The pre-#172 hook entry,
    which pointed at a script nothing wrote, is replaced by the current one, unless the
    repo has a script of its own at that path: then both stay.

    On `upgrade` the repo is one the operator already configured, so an
    `extraKnownMarketplaces` or `enabledPlugins` key it already has, even empty, is
    theirs and is left alone: upgrade cannot tell an entry never added from one
    removed on purpose (#145). The deny hook is a guard, not a preference, and stays
    add-if-absent either way.
    """
    settings_path = target_dir / ".claude" / "settings.json"
    exists = settings_path.exists()
    data: dict = json.loads(settings_path.read_text(encoding="utf-8")) if exists else {}
    before = json.dumps(data, sort_keys=True)

    if not (upgrade and "extraKnownMarketplaces" in data):
        marketplaces: dict = data.setdefault("extraKnownMarketplaces", {})
        marketplaces.setdefault(_MARKETPLACE_KEY, _MARKETPLACE_VALUE)

    if not (upgrade and "enabledPlugins" in data):
        plugins: dict = data.setdefault("enabledPlugins", {})
        plugins.setdefault(_PLUGIN_KEY, True)

    hooks: dict = data.setdefault("hooks", {})
    pre_tool_use: list = hooks.setdefault("PreToolUse", [])
    # The legacy entry is dropped only when its script is missing: a repo that wrote its
    # own scripts/hooks/deny-specs-edit.py (fork-era setup) keeps it, and the shipped hook
    # runs alongside, so the stricter of the two decides.
    if not (target_dir / _LEGACY_DENY_HOOK_SCRIPT).is_file():
        pre_tool_use[:] = [e for e in pre_tool_use if e != _LEGACY_DENY_HOOK_ENTRY]
    if _DENY_HOOK_ENTRY not in pre_tool_use:
        pre_tool_use.append(_DENY_HOOK_ENTRY)

    return data, not exists or json.dumps(data, sort_keys=True) != before


def _write_settings_json(target_dir: Path, *, upgrade: bool = False) -> None:
    """Merge-safe write of `.claude/settings.json` (see `_merged_settings`)."""
    data, _changed = _merged_settings(target_dir, upgrade=upgrade)
    claude_dir = target_dir / ".claude"
    claude_dir.mkdir(parents=True, exist_ok=True)
    (claude_dir / "settings.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _write_next_steps(target_dir: Path) -> None:
    """Write `project/NEXT_STEPS.md`. Idempotent: leaves an existing file untouched."""
    project_dir = target_dir / "project"
    project_dir.mkdir(parents=True, exist_ok=True)
    next_steps = project_dir / "NEXT_STEPS.md"
    if next_steps.exists():
        return
    project_name = target_dir.resolve().name
    next_steps.write_text(
        _NEXT_STEPS_TEMPLATE.format(project_name=project_name), encoding="utf-8"
    )


# `project/` seed files copied from the packaged templates (`paths.substrate("templates", ...)`):
# (template name, path under `project/`). Operator-owned once written: `init` and
# `upgrade` create a missing one and never overwrite one that exists (#173).
_PROJECT_SEEDS: tuple[tuple[str, str], ...] = (
    ("project-README.md", "README.md"),
    ("specs-handoff-contract.md", "specs-handoff-contract.md"),
    ("coordination-conventions.md", "coordination-conventions.md"),
    # What `specfuse pm readiness` reads: generator repo, areas, component repos (#213).
    ("readiness.yml", "readiness.yml"),
    # The shared execution resources the runner serializes features on (#209).
    ("resources.yml", "resources.yml"),
    # The checks run before a feature that needs a host is dispatched (#224).
    ("preflight.yml", "preflight.yml"),
    # The bounds the PM measures a plan against: the size of an implementation feature (#226).
    ("planning.yml", "planning.yml"),
    # What one initiative may spend and how many features run at once (#249).
    ("limits.yml", "limits.yml"),
    # The transitions the operator lets the orchestrator take alone (#248, #254).
    ("autonomy.yml", "autonomy.yml"),
    # The repos whose merges go to GitHub's auto-merge, and their trust thresholds (#255).
    ("merge.yml", "merge.yml"),
    # How the project runs its generator: what `regeneration-run` reads (#271).
    ("generation.yml", "generation.yml"),
    # The one supported place for project facts the agents read after their role file (#276).
    ("role-notes.md", "role-notes.md"),
)


def _missing_project_seeds(target_dir: Path) -> list[tuple[Path, Path]]:
    """(packaged template, destination) for each `_PROJECT_SEEDS` file absent under `project/`."""
    project_dir = target_dir / "project"
    return [(paths.substrate("templates", template), project_dir / name)
            for template, name in _PROJECT_SEEDS
            if not (project_dir / name).exists()]


def _write_project_seeds(target_dir: Path) -> None:
    """Seed `project/` from the packaged templates. Add-if-absent: never overwrites."""
    for template, dest in _missing_project_seeds(target_dir):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(template.read_text(encoding="utf-8"), encoding="utf-8")


# The orchestration repo's own CI, from the packaged substrate (`shared/ci/orchestration/`):
# (workflow name there, path in the orchestration repo). Not the component-repo CI next to it
# in `shared/ci/` (merge-watcher.yml), which `init --target component` installs elsewhere.
# Orchestrator-owned while the file holds `_MANAGED_MARKER`: `init` and `upgrade` create it
# when missing and replace it when it differs. Without the marker, the operator took the file
# over, and it is left alone (#191).
_ORCHESTRATION_WORKFLOWS: tuple[tuple[str, str], ...] = (
    ("specfuse-validate.yml", ".github/workflows/specfuse-validate.yml"),
)
_MANAGED_MARKER = "# specfuse:managed"


def _workflow_changes(target_dir: Path) -> list[tuple[str, Path, Path]]:
    """("create" | "update" | "keep", packaged workflow, destination) for each
    `_ORCHESTRATION_WORKFLOWS` file that is missing, stale, or taken over by the operator."""
    changes = []
    for name, rel in _ORCHESTRATION_WORKFLOWS:
        src, dest = paths.substrate("ci", "orchestration", name), target_dir / rel
        if not dest.is_file():
            changes.append(("create", src, dest))
            continue
        current = dest.read_text(encoding="utf-8")
        if not any(line.startswith(_MANAGED_MARKER) for line in current.splitlines()):
            changes.append(("keep", src, dest))
        elif current != src.read_text(encoding="utf-8"):
            changes.append(("update", src, dest))
    return changes


def _write_orchestration_workflows(target_dir: Path) -> None:
    """Install or refresh the managed workflows; leave alone one without the marker."""
    for verb, src, dest in _workflow_changes(target_dir):
        if verb == "keep":
            print(f"keep: {dest} (no `{_MANAGED_MARKER}` line, so it is yours; "
                  f"the shipped version is {src.name} under shared/ci/orchestration/)")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")


def _run_init(argv: list[str]) -> int:
    # `--target`/`--all`/`-h`/`--help` route to the pre-existing substrate
    # installer (specfuse.orchestrator.init); a bare directory is the new
    # T02 state-repo scaffold.
    if any(a in ("--target", "--all", "-h", "--help") for a in argv):
        from specfuse.orchestrator import init as init_mod

        old_argv = sys.argv
        sys.argv = [f"{_PROG} init", *argv]
        try:
            return init_mod.main()
        finally:
            sys.argv = old_argv

    init_parser = argparse.ArgumentParser(
        prog=f"{_PROG} init", add_help=False
    )
    init_parser.add_argument("--git", action="store_true")
    init_parser.add_argument("target_dir", nargs="?")
    # parse_args, not parse_known_args: an unknown option is an error, never silently
    # dropped while the scaffold runs for real (#144).
    parsed = init_parser.parse_args(argv)

    if not parsed.target_dir:
        sys.stderr.write(
            f"error: {_PROG} init requires a target directory "
            "(or --target <component|specs> <repo>)\n"
        )
        return 2

    target_dir = Path(parsed.target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    if parsed.git:
        _git_init(target_dir)
    _scaffold_state_dirs(target_dir)
    # The substrate holds the rules `.claude/CLAUDE.md` loads and the script the
    # deny hook runs, so init provisions it rather than waiting for a driver run.
    self_provision_if_stale(target_dir)
    _write_claude_md(target_dir)
    _write_settings_json(target_dir)
    _write_next_steps(target_dir)
    _write_project_seeds(target_dir)
    _write_orchestration_workflows(target_dir)
    return 0


def _substrate_mount_name() -> str:
    """The substrate mount dirname, derived from `_RULES_SENTINEL`.

    `_RULES_SENTINEL` (e.g. `@shared/rules/never-touch.md`) is the single
    source of truth for where the `.claude/CLAUDE.md` wiring expects the
    substrate to live; deriving the mount name from it (rather than a second
    hardcoded constant) makes the two surfaces structurally unable to drift.
    """
    return _RULES_SENTINEL.lstrip("@").split("/", 1)[0]


def _copy_substrate_tree(dst: Path) -> None:
    """Overlay-copy the packaged substrate tree into `dst`.

    Managed files are overwritten with the wheel's copy; any extra files
    already present under `dst` are left untouched (mirrors init.py's
    `copy_tree` overlay semantics).
    """
    src = paths.substrate()
    for root, dirs, files in os.walk(src):
        if "__pycache__" in dirs:
            dirs.remove("__pycache__")
        rel = Path(root).relative_to(src)
        target_root = dst if rel == Path(".") else dst / rel
        target_root.mkdir(parents=True, exist_ok=True)
        for name in files:
            shutil.copy2(Path(root) / name, target_root / name)


def _substrate_changes(dst: Path) -> list[tuple[str, Path]]:
    """("create" | "update", path under `dst`) for each packaged substrate file the overlay
    copy would write: missing under `dst`, or different from the wheel's copy."""
    src = paths.substrate()
    changes: list[tuple[str, Path]] = []
    for root, dirs, files in os.walk(src):
        if "__pycache__" in dirs:
            dirs.remove("__pycache__")
        dirs.sort()
        rel = Path(root).relative_to(src)
        for name in sorted(files):
            target = dst / rel / name
            if not target.is_file():
                changes.append(("create", target))
            elif target.read_bytes() != (Path(root) / name).read_bytes():
                changes.append(("update", target))
    return changes


def provision_substrate(target_dir: Path) -> Path:
    """Sync the frozen substrate from the installed wheel into `target_dir`.

    Writes only under the substrate mount (`target_dir/<mount>`, mount name
    derived from `_RULES_SENTINEL`); never touches `STATE_DIRS` or
    `roadmap.md`. Stamps the mount with the wheel version, which the
    `specfuse-validate` workflow installs (#191). Returns the mount directory.
    """
    mount = target_dir / _substrate_mount_name()
    mount.mkdir(parents=True, exist_ok=True)
    _copy_substrate_tree(mount)
    (mount / _SUBSTRATE_VERSION_STAMP).write_text(__version__, encoding="utf-8")
    return mount


def self_provision_if_stale(state_root: Path) -> bool:
    """Re-provision the substrate under `state_root` iff the wheel version has moved on.

    Compares the installed wheel's `__version__` against the stamp written by
    the previous provision (`<mount>/.substrate-version`). Only substrate
    files are touched; `STATE_DIRS` and `roadmap.md` are never written. Returns
    whether a (re-)provision happened, so callers/tests can assert steady-state
    runs are no-ops.
    """
    mount = state_root / _substrate_mount_name()
    stamp = mount / _SUBSTRATE_VERSION_STAMP
    if stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == __version__:
        return False
    provision_substrate(state_root)
    return True


def _upgrade_plan(target_dir: Path) -> list[str]:
    """One `would create: <path>` / `would update: <path>` line per file `upgrade` would write."""
    mount = target_dir / _substrate_mount_name()
    lines = [f"would {verb}: {path}" for verb, path in _substrate_changes(mount)]
    stamp = mount / _SUBSTRATE_VERSION_STAMP
    if not stamp.is_file():
        lines.append(f"would create: {stamp}")
    elif stamp.read_text(encoding="utf-8").strip() != __version__:
        lines.append(f"would update: {stamp}")
    claude_md = target_dir / ".claude" / "CLAUDE.md"
    if _merged_claude_md(target_dir) is not None:
        lines.append(f"would {'update' if claude_md.exists() else 'create'}: {claude_md}")
    settings = target_dir / ".claude" / "settings.json"
    if _merged_settings(target_dir, upgrade=True)[1]:
        lines.append(f"would {'update' if settings.exists() else 'create'}: {settings}")
    lines.extend(f"would create: {dest}" for _template, dest in _missing_project_seeds(target_dir))
    lines.extend(f"would {verb}: {dest}"
                 for verb, _src, dest in _workflow_changes(target_dir) if verb != "keep")
    return lines


def _deny_hook_scope_warning(target_dir: Path) -> str | None:
    """The shipped deny-specs-edit hook's own `scope_warning`: it is loaded from the
    wheel's substrate, so the warning and the hook read the contract the same way (#202)."""
    script = paths.substrate("hooks", "deny-specs-edit.py")
    spec = importlib.util.spec_from_file_location("_specfuse_deny_specs_edit", script)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
        return module.scope_warning(target_dir)
    except (OSError, AttributeError, SyntaxError):
        return None


def _local_role_copy_notices(target_dir: Path) -> list[str]:
    """One note per local `agents/<role>/` copy: nothing reads or upgrades it (#318).

    The orchestrator's roles are installed in `shared/agents/<role>/`; the specs role ships in
    the specfuse-authoring plugin. A copy a project forked before either existed keeps running
    and drifts. Upgrade only says so: it never deletes the copy.
    """
    root = target_dir / "agents"
    if not root.is_dir():
        return []
    notes = []
    for role_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        role = role_dir.name
        if role == "specs":
            notes.append(
                "note: agents/specs/ is a local copy of the specs role. That role ships in the "
                "specfuse-authoring plugin, not in shared/, and nothing here reads or upgrades "
                "this copy. Enable specfuse-authoring in the specs repo, then delete agents/specs/ "
                "(and any .specfuse/agents/specs/ copy there). See docs/operator-runbook.md.")
        elif (paths.substrate("agents", role, "CLAUDE.md")).is_file():
            notes.append(
                f"note: agents/{role}/ is a local copy of the {role} role. The canonical one is "
                f"installed in shared/agents/{role}/ and overwritten by every upgrade; put "
                f"project facts in project/role-notes.md (`## {role}`), then delete agents/{role}/.")
    return notes


def _run_upgrade(argv: list[str]) -> int:
    # A real parser, so a flag is never taken for the target directory (#144).
    parser = argparse.ArgumentParser(
        prog=f"{_PROG} upgrade",
        description="Sync the frozen substrate from the installed wheel into an existing "
                    "orchestration repo's shared/, merge the .claude/ wiring, create "
                    "missing project/ seed files (never modifies existing ones), and "
                    "install or refresh .github/workflows/specfuse-validate.yml (left "
                    "alone once its `# specfuse:managed` line is deleted).",
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="list the files that would be written; write nothing")
    parser.add_argument("target_dir", nargs="?", help="the orchestration repo to upgrade")
    parsed = parser.parse_args(argv)
    if not parsed.target_dir:
        sys.stderr.write(
            f"error: {_PROG} upgrade requires a target directory\n"
        )
        return 2

    target_dir = Path(parsed.target_dir)
    if parsed.dry_run:
        plan = _upgrade_plan(target_dir)
        for line in plan:
            print(line)
        print(f"[dry-run] {len(plan)} file(s) would be written; nothing written")
        warning = _deny_hook_scope_warning(target_dir)
        if warning:
            sys.stderr.write(warning + "\n")
        for note in _local_role_copy_notices(target_dir):
            sys.stderr.write(note + "\n")
        return 0
    target_dir.mkdir(parents=True, exist_ok=True)
    provision_substrate(target_dir)
    _write_claude_md(target_dir)
    _write_settings_json(target_dir, upgrade=True)
    _write_project_seeds(target_dir)
    _write_orchestration_workflows(target_dir)
    warning = _deny_hook_scope_warning(target_dir)
    if warning:
        sys.stderr.write(warning + "\n")
    for note in _local_role_copy_notices(target_dir):
        sys.stderr.write(note + "\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    from specfuse.orchestrator import __version__

    parser = argparse.ArgumentParser(
        prog=_PROG,
        description="Specfuse orchestrator: initiative-coordination drivers.",
    )
    parser.add_argument(
        "--version", action="version", version=f"specfuse-orchestrator {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_subparser = subparsers.add_parser(
        "init",
        help="scaffold the orchestrator substrate into a target repo",
        add_help=False,
    )
    init_subparser.add_argument(
        "--git",
        action="store_true",
        help="also run `git init` (skipped when already inside a repo)",
    )
    subparsers.add_parser(
        "upgrade",
        help="sync the frozen substrate from the wheel into an existing install "
             "(--dry-run lists what would change)",
        add_help=False,
    )
    subparsers.add_parser(
        "status",
        help="where each initiative stands: read only, offline unless --github "
             "(--json prints the documented contract, docs/status-json.md)",
        add_help=False,
    )
    subparsers.add_parser(
        "handoff",
        help="handoff manifests: check runs the contract's mechanical gates before an "
             "initiative is registered or planned (read only)",
        add_help=False,
    )
    subparsers.add_parser(
        "drift",
        help="generated code against the specs: check reports the generated groups whose "
             "stamp is behind the specs repo (read only, never fetches)",
        add_help=False,
    )
    subparsers.add_parser(
        "learnings",
        help="lessons that recur across component repos' loop LEARNINGS.md, failures that "
             "recurred after another repo recorded the lesson, and where to promote each "
             "(read only, local clones; docs/learnings.md)",
        add_help=False,
    )
    subparsers.add_parser(
        "readiness",
        help="delivery readiness of an initiative before it is picked or planned: "
             "toolchain, concurrent work, blockers, resources, human load, spec readiness "
             "(read only, offline unless --github; docs/readiness.md)",
        add_help=False,
    )
    subparsers.add_parser(
        "decisions",
        help="initiative decision logs: check validates them, next-id allocates an id, render "
             "writes the page next to the log, amending lists what changed a feature's brief "
             "(docs/decision-log.md)",
        add_help=False,
    )
    subparsers.add_parser(
        "update",
        help="one PM status change: next_step, a progress line and decisions, validated, "
             "rendered and committed once (docs/pm-update.md)",
        add_help=False,
    )
    subparsers.add_parser(
        "assurance",
        help="what each initiative owes before done (its assurance tier) and where each item "
             "stands: met, planned, missing or waived (read only; docs/assurance.md)",
        add_help=False,
    )
    subparsers.add_parser(
        "inbox",
        help="QA inbox artifacts (regressions, authoring-time findings) and whether each is "
             "routed; an open one holds the initiative's close (read only; docs/qa-inbox.md)",
        add_help=False,
    )
    subparsers.add_parser(
        "roadmap",
        help="the initiative roadmap generated from the registries: print it, --write it into "
             "roadmap.md between its markers, or --check it for drift",
        add_help=False,
    )
    subparsers.add_parser(
        "notes",
        help="check project/role-notes.md (facts only, no procedures), or show what an agent "
             "of a role reads from it",
        add_help=False,
    )
    subparsers.add_parser(
        "transition",
        help="change an initiative's state along an edge of the feature state machine: state, "
             "next_step and feature_state_changed, validated and committed once (docs/pm-update.md)",
        add_help=False,
    )
    subparsers.add_parser(
        "answer",
        help="record a person's answer to a needs_human item verbatim and move it to the "
             "answered history; `answer standing` / `answer revoke` record or withdraw a standing "
             "authorization; `answer show` prints either with its reference",
        add_help=False,
    )
    subparsers.add_parser(
        "verification",
        help="which feature closes of an initiative run the full suite and which run the "
             "gate's tests plus nearby areas, per its registry `verification` policy (read only)",
        add_help=False,
    )
    subparsers.add_parser(
        "evidence",
        help="what each implementation feature found on its repo's default branch "
             "(`main_evidence`); --check refuses a plan not yet approved in which one has none",
        add_help=False,
    )
    subparsers.add_parser(
        "preflight",
        help="run the project's preflight checks (project/preflight.yml): those a feature "
             "declares, those named, or all; exit 1 when one fails (the feature could not run)",
        add_help=False,
    )
    subparsers.add_parser(
        "supervise",
        help="drive every approved initiative pass after pass (runner + QA dispatcher) and "
             "report each stop that needs you once (docs/supervisor.md)",
        add_help=False,
    )
    subparsers.add_parser(
        "triage",
        help="classify and route each work unit its agent reported blocked: an amendment you "
             "approve, a spec issue, or you (docs/blocked-unit-triage.md)",
        add_help=False,
    )
    subparsers.add_parser(
        "trust",
        help="how far each component repo's closes can be trusted, from recorded events: "
             "judged closes, judge disagreements, human overrides, regressions (read only)",
        add_help=False,
    )
    subparsers.add_parser(
        "limits",
        help="each initiative's agent spend against project/limits.yml, and any stop (read only)",
        add_help=False,
    )
    subparsers.add_parser(
        "stop",
        help="stop every driver from starting anything more, for one initiative (--initiative) "
             "or all; a running work unit finishes (undo with `resume`)",
        add_help=False,
    )
    subparsers.add_parser(
        "resume",
        help="remove a `stop` (one initiative with --initiative, else every stop)",
        add_help=False,
    )
    subparsers.add_parser(
        "validate-changes",
        help="validate the event lines a branch appends and the registry frontmatter it "
             "changes, against --base (what the specfuse-validate workflow runs)",
        add_help=False,
    )
    subparsers.add_parser(
        "qa",
        help="QA checks, the same command as `specfuse qa`: `qa plan check` checks a test "
             "plan's steps against the OpenAPI spec (read only; docs/qa-plan-check.md)",
        add_help=False,
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    # parse_known_args, not parse_args: each subcommand's own flags (e.g.
    # init's --target/--dry-run, or a bare -h/--help meant for it) are none of
    # this dispatcher's business — they pass through to the subcommand handler.
    args, remainder = parser.parse_known_args(argv[:1])
    if args.command == "init":
        return _run_init([*argv[1:], *remainder])
    if args.command == "status":
        from specfuse.orchestrator import status

        return status.main([*argv[1:], *remainder])
    if args.command == "handoff":
        from specfuse.orchestrator import handoff

        return handoff.main([*argv[1:], *remainder])
    if args.command == "drift":
        from specfuse.orchestrator import drift

        return drift.main([*argv[1:], *remainder])
    if args.command == "learnings":
        from specfuse.orchestrator import learnings

        return learnings.main([*argv[1:], *remainder])
    if args.command == "readiness":
        from specfuse.orchestrator import readiness

        return readiness.main([*argv[1:], *remainder])
    if args.command == "decisions":
        from specfuse.orchestrator import decisions

        return decisions.main([*argv[1:], *remainder])
    if args.command == "assurance":
        from specfuse.orchestrator import assurance

        return assurance.main([*argv[1:], *remainder])
    if args.command == "inbox":
        from specfuse.orchestrator import qa_inbox

        return qa_inbox.main([*argv[1:], *remainder])
    if args.command == "roadmap":
        from specfuse.orchestrator import roadmap

        return roadmap.main([*argv[1:], *remainder])
    if args.command == "notes":
        from specfuse.orchestrator import role_notes

        return role_notes.main([*argv[1:], *remainder])
    if args.command == "transition":
        from specfuse.orchestrator import transition

        return transition.main([*argv[1:], *remainder])
    if args.command == "update":
        from specfuse.orchestrator import update

        return update.main([*argv[1:], *remainder])
    if args.command == "answer":
        from specfuse.orchestrator import answer

        return answer.main([*argv[1:], *remainder])
    if args.command == "verification":
        from specfuse.orchestrator import verification

        return verification.main([*argv[1:], *remainder])
    if args.command == "evidence":
        from specfuse.orchestrator import evidence

        return evidence.main([*argv[1:], *remainder])
    if args.command == "preflight":
        from specfuse.orchestrator import preflight

        return preflight.main([*argv[1:], *remainder])
    if args.command == "triage":
        from specfuse.orchestrator import triage

        return triage.main([*argv[1:], *remainder])
    if args.command == "trust":
        from specfuse.orchestrator import trust

        return trust.main([*argv[1:], *remainder])
    if args.command == "supervise":
        from specfuse.orchestrator import supervisor

        return supervisor.main([*argv[1:], *remainder])
    if args.command in ("limits", "stop", "resume"):
        from specfuse.orchestrator import limits

        return limits.main([args.command, *argv[1:], *remainder])
    if args.command == "validate-changes":
        from specfuse.orchestrator import validate_changes

        return validate_changes.main([*argv[1:], *remainder])
    if args.command == "qa":
        from specfuse.orchestrator import qa

        return qa.main([*argv[1:], *remainder])
    return _run_upgrade([*argv[1:], *remainder])


if __name__ == "__main__":
    sys.exit(main())
