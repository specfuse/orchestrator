"""The PM skills plan, draft and title at the initiative/feature level (#270).

The PM agent speaks initiatives and features (`INIT-YYYY-NNNN/FNN`, `feature_graph`), and the
poller and the QA dispatcher select feature issues by their pick labels (`specfuse:feature`,
`specfuse:qa-feature`). Skills that still built a task graph and titled issues
`[FEAT-YYYY-NNNN/TNN]` without a pick label had a PM open issues nothing picks up. These checks
hold the skill text to the contract the code reads; the legacy `FEAT` / `task_graph` case is
stated once per skill, not throughout.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "agents" / "pm" / "skills"


def _skill(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def test_issue_drafting_titles_and_labels_feature_issues():
    drafting = _skill("issue-drafting")
    assert "[INIT-YYYY-NNNN/FNN]" in drafting
    for label in ("specfuse:feature", "specfuse:qa-feature", "initiative:"):
        assert label in drafting, label
    # The idempotency search runs on the new title prefix.
    assert '--search "[INIT-YYYY-NNNN/FNN] in:title"' in drafting
    # The issue body is the brief the loop works from.
    assert "brief" in drafting and "loop" in drafting


def test_issue_drafting_keeps_its_disciplines():
    drafting = _skill("issue-drafting")
    for phrase in ("Per-claim verification", "No transitive trust", "Reformulate-or-escalate",
                   "specfuse pm decisions amending", "Idempotency check", "close_judge"):
        assert phrase in drafting, phrase


def test_task_decomposition_builds_a_feature_graph():
    decomposition = _skill("task-decomposition")
    for phrase in ("feature_graph", "feature_graph_drafted", "feature_count"):
        assert phrase in decomposition, phrase
    # The loop, not the PM, owns a feature's gates and work units.
    assert "owns the feature's gates and work units" in decomposition
    assert "never decomposes a feature into gates or work units" in decomposition


@pytest.mark.parametrize("name", ["task-decomposition", "issue-drafting", "plan-review",
                                  "dependency-recomputation", "template-coverage-check"])
def test_legacy_case_is_stated_once(name):
    text = _skill(name)
    assert text.count("## Legacy feature registries") == 1
    assert "FEAT-YYYY-NNNN/TNN" in text
