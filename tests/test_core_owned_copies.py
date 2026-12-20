"""shared/'s copies of core-owned files must match core's (#88).

`shared/` carries copies of files core (specfuse/specfuse) owns: the five core rules,
`event.schema.json`, the definition-plane event payload schemas and
`feature-mint.schema.json`. They ship in this wheel's `_substrate/` and are provisioned
into every orchestration repo's `shared/`, whose CLAUDE.md imports `@shared/rules/...`
into each agent session. Nothing compared them with core, and four rules fell behind
core's current text without anyone noticing.

Core ships its methodology as package data in the `specfuse` suite (`specfuse/_methodology/`).
This test reads those files directly (it does not import the suite's code) and requires
every one that `shared/` also carries to be byte-identical. CI installs the suite next to
the wheel so the comparison runs; without the suite it is skipped, not passed.
"""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

SHARED = Path(__file__).resolve().parent.parent / "shared"
# Today's overlap: 5 rules + event.schema.json + 4 event payload schemas + feature-mint.
# A smaller count means a path moved on one side and the comparison silently shrank.
MIN_SHARED_WITH_CORE = 11

# Copies re-vendored from core's main ahead of a core release. Core merges a change, the
# orchestrator re-vendors it, and only then does core release; until it does, the installed
# suite is behind. Each entry pins the exact bytes taken from core's main (sha256), so any
# other drift still fails. Remove an entry when the released suite carries it:
# test_no_waiver_outlives_core_release fails the day it does.
AHEAD_OF_CORE_RELEASE = {
    # specfuse/specfuse#260 (#258): optional, project-defined `track`; then #268 (#265):
    # optional, project-defined `theme` and a closed `scores` block; core main 63b98109a248.
    "schemas/feature-mint.schema.json":
        "9ed37d5f8617aea7ae6aba5855550a5284225d7f8c32cd8720d23e72c98d5af6",
    # specfuse/specfuse#274 (#154, #155): event types feature_dispatched and
    # feature_label_changed; core main 8c0d0cf869cc.
    "schemas/event.schema.json":
        "922e650d240d23999eb6f52dc9ca2061c4993207763646670f4e6d5fee188c8a",
}


def _core_methodology() -> Path | None:
    spec = importlib.util.find_spec("specfuse")
    for loc in (spec.submodule_search_locations or []) if spec else []:
        candidate = Path(loc) / "_methodology"
        if candidate.is_dir():
            return candidate
    return None


CORE = _core_methodology()
pytestmark = pytest.mark.skipif(CORE is None, reason="specfuse suite not installed: no core methodology to compare")


def _shared_with_core() -> list[str]:
    return sorted(
        str(p.relative_to(CORE)) for p in CORE.rglob("*")
        if p.is_file() and (SHARED / p.relative_to(CORE)).is_file()
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_every_core_owned_copy_matches_core():
    drifted = [rel for rel in _shared_with_core()
               if (SHARED / rel).read_bytes() != (CORE / rel).read_bytes()
               and AHEAD_OF_CORE_RELEASE.get(rel) != _sha256(SHARED / rel)]
    assert not drifted, (
        "shared/ copies differ from core's (specfuse/_methodology/); core is canonical, "
        "re-copy them: " + ", ".join(drifted))


def test_comparison_covers_the_known_core_owned_files():
    shared = _shared_with_core()
    assert len(shared) >= MIN_SHARED_WITH_CORE, shared
    for rel in ("rules/correlation-ids.md", "rules/never-touch.md", "schemas/event.schema.json",
                "schemas/feature-mint.schema.json"):
        assert rel in shared


def test_no_waiver_outlives_core_release():
    caught_up = [rel for rel in AHEAD_OF_CORE_RELEASE
                 if (CORE / rel).is_file() and (CORE / rel).read_bytes() == (SHARED / rel).read_bytes()]
    assert not caught_up, ("the installed specfuse suite now ships these; remove them from "
                           "AHEAD_OF_CORE_RELEASE: " + ", ".join(caught_up))
