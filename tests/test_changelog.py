"""CHANGELOG.md release stamping (#125).

Cutting a release stamps `## [Unreleased]` as `## [<version>] - <date>` in the
same commit that bumps `__version__`. 0.10.0 and 0.10.1 shipped without that
stamp, leaving their entries under Unreleased; these tests make a bump without
a stamp fail CI.
"""

from __future__ import annotations

import re
from pathlib import Path

from specfuse.orchestrator import __version__

CHANGELOG_PATH = Path(__file__).resolve().parent.parent / "CHANGELOG.md"
H2_RE = re.compile(r"^## \[(?P<version>[^\]]+)\](?: - (?P<date>\d{4}-\d{2}-\d{2}))?\s*$", re.M)


def _sections() -> list[tuple[str, str | None]]:
    return [(m["version"], m["date"]) for m in H2_RE.finditer(CHANGELOG_PATH.read_text(encoding="utf-8"))]


def test_unreleased_is_the_first_section():
    sections = _sections()
    assert sections, "CHANGELOG.md has no `## [...]` sections"
    assert sections[0] == ("Unreleased", None)
    assert [v for v, _ in sections].count("Unreleased") == 1


def test_current_version_has_a_dated_released_section():
    released = {v: d for v, d in _sections() if v != "Unreleased"}
    assert __version__ in released, (
        f"__version__ is {__version__} but CHANGELOG.md has no `## [{__version__}] - <date>` "
        "section; stamp Unreleased in the release commit (docs/publish/release-runbook.md §2)"
    )
    assert released[__version__], f"`## [{__version__}]` is missing its date"
