"""Agent docs name the event log by the correlation ID's root (#124).

The Python side keeps one event log per ID root — `events/FEAT-….jsonl` for a
feature, `events/INIT-YYYY-NNNN.jsonl` for everything under an initiative
(`ids.ROOT_ID`; `poller`, `raise_spec_issue`, `reconcile_overrides`). Agent
skills said `/events/<feature_correlation_id>.jsonl`, which for an initiative
feature (`INIT-2026-0012/F14`) names `events/INIT-2026-0012/F14.jsonl`: a file
nothing else writes, so an agent's idempotence read scans the wrong log.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from specfuse.orchestrator import ids

REPO = Path(__file__).resolve().parent.parent
EVENT_LOG_RE = re.compile(r"events/([^\s`)\]]+)\.jsonl")
ROOT_PLACEHOLDER = "<root_correlation_id>"
# `*` = every log (polling); `PROJ-<slug>` = onboarding's project-level log, outside this rule.
ALLOWED_NON_ID = {ROOT_PLACEHOLDER, "*", "PROJ-<slug>"}
ROOT_FULL = re.compile(rf"^{ids.ROOT_ID}$")

DEFINING_DOCS = [
    "agents/qa/CLAUDE.md",
    "agents/pm/CLAUDE.md",
    "agents/component/CLAUDE.md",
    "shared/rules/verify-before-report.md",
]


def _agent_docs() -> list[Path]:
    docs = [p for p in (REPO / "agents").rglob("*.md") if p.name != "version.md"]
    docs += sorted((REPO / "shared" / "rules").glob("*.md"))
    return sorted(docs)


def test_every_event_log_path_names_an_id_root():
    offenders = []
    for path in _agent_docs():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for m in EVENT_LOG_RE.finditer(line):
                name = m.group(1)
                if name in ALLOWED_NON_ID or ROOT_FULL.match(name):
                    continue
                offenders.append(f"{path.relative_to(REPO)}:{lineno}: events/{name}.jsonl")
    assert not offenders, "event-log paths not keyed on the ID root:\n" + "\n".join(offenders)


@pytest.mark.parametrize("relative", DEFINING_DOCS)
def test_root_placeholder_is_defined_with_the_initiative_mapping(relative):
    text = (REPO / relative).read_text(encoding="utf-8")
    assert ROOT_PLACEHOLDER in text
    # The definition must spell out that an initiative feature or task logs to the initiative.
    assert "INIT-2026-0012/F14" in text and "INIT-2026-0012.jsonl" in text


def test_definition_examples_agree_with_ids_root():
    root = re.compile(rf"^({ids.ROOT_ID})")
    assert root.match("INIT-2026-0012/F14")[1] == "INIT-2026-0012"
    assert root.match("INIT-2026-0012/F14/T01")[1] == "INIT-2026-0012"
    assert root.match("FEAT-2026-0042/T03")[1] == "FEAT-2026-0042"
