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

import importlib.util
from pathlib import Path

import pytest

SHARED = Path(__file__).resolve().parent.parent / "shared"
# Today's overlap: 5 rules + event.schema.json + 4 event payload schemas + feature-mint.
# A smaller count means a path moved on one side and the comparison silently shrank.
MIN_SHARED_WITH_CORE = 11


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


def test_every_core_owned_copy_matches_core():
    drifted = [rel for rel in _shared_with_core()
               if (SHARED / rel).read_bytes() != (CORE / rel).read_bytes()]
    assert not drifted, (
        "shared/ copies differ from core's (specfuse/_methodology/); core is canonical, "
        "re-copy them: " + ", ".join(drifted))


def test_comparison_covers_the_known_core_owned_files():
    shared = _shared_with_core()
    assert len(shared) >= MIN_SHARED_WITH_CORE, shared
    for rel in ("rules/correlation-ids.md", "rules/never-touch.md", "schemas/event.schema.json",
                "schemas/feature-mint.schema.json"):
        assert rel in shared
