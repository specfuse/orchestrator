"""Feature and initiative ID patterns — the one place the orchestrator spells them.

A feature ID is `FEAT-YYYY-NNNN`, or, when its repository sets a project key,
`FEAT-<KEY>-YYYY-NNNN` with `KEY` matching `[A-Z][A-Z0-9]{1,5}`
(core's `methodology/rules/correlation-ids.md`, specfuse/specfuse#232). An
initiative ID is `INIT-YYYY-NNNN` and takes no key. Unkeyed IDs stay valid.
"""

import re
from pathlib import Path

FEATURE_ID = r"FEAT-(?:[A-Z][A-Z0-9]{1,5}-)?\d{4}-\d{4}"
INITIATIVE_ID = r"INIT-\d{4}-\d{4}"
ROOT_ID = rf"(?:{FEATURE_ID}|{INITIATIVE_ID})"


def registry_paths(features_dir: Path) -> list[Path]:
    """The initiative registries in `features_dir`, sorted: files named exactly
    `INIT-YYYY-NNNN.md`. A sidecar beside a registry (`-plan.md`, `-readiness.md`,
    `-curation.md`, `-issues-dryrun.md`, any other suffix) is not one (#285)."""
    if not features_dir.is_dir():
        return []
    return sorted(p for p in features_dir.glob("INIT-*.md")
                  if re.fullmatch(rf"{INITIATIVE_ID}\.md", p.name))
