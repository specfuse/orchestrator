"""`specfuse pm roadmap`: the initiative roadmap generated from the registries (#273)."""
from __future__ import annotations

import json

from specfuse.orchestrator import cli, poller, roadmap

REG = """---
correlation_id: {init}
state: {state}
{track}{next_step}involved_repos:
  - acme/api
autonomy_default: review
feature_graph:
- id: F01
  type: implementation
  depends_on: []
  assigned_repo: acme/api
- id: F02
  type: implementation
  depends_on: [F01]
  assigned_repo: acme/api
---

# {title}
"""

STEP = """next_step:
  summary: "Arm F02 gate 1"
  owner: human
  blocking_on: "gate review"
  updated: "2026-12-20"
"""


def _state(tmp_path, tracks=True):
    for d in ("features", "events", "project"):
        (tmp_path / d).mkdir(exist_ok=True)
    if tracks:
        (tmp_path / "project" / "tracks.yml").write_text(
            "tracks:\n  - id: product\n    title: Product\n  - id: internal\n    title: Internal\n")
    regs = [("INIT-2026-0040", "in_progress", "product", STEP, "Banking changes"),
            ("INIT-2026-0041", "done", "internal", "", "Release pipeline"),
            ("INIT-2026-0042", "planning", None, STEP.replace("Arm F02 gate 1", "Decompose"), "Tips")]
    for init, state, track, step, title in regs:
        (tmp_path / "features" / f"{init}.md").write_text(REG.format(
            init=init, state=state, track=f"track: {track}\n" if track else "", next_step=step, title=title))
    (tmp_path / "features" / "INIT-2026-0040-plan.md").write_text("# a sidecar, not an initiative\n")
    ev = poller.event_skeleton("INIT-2026-0040/F01", "task_completed", "merge-watcher", "1.0.0",
                               {"pr_url": "https://github.com/acme/api/pull/1", "merge_commit_sha": "a" * 40})
    (tmp_path / "events" / "INIT-2026-0040.jsonl").write_text(json.dumps(ev) + "\n")
    return tmp_path


def test_one_table_per_track_in_declared_order(tmp_path):
    part = roadmap.render(_state(tmp_path))
    assert part.startswith(roadmap.BEGIN) and part.rstrip().endswith(roadmap.END)
    assert part.index("### Product") < part.index("### Internal") < part.index("### Unclassified")
    product = part.split("### Product")[1].split("###")[0]
    assert "INIT-2026-0040" in product and "Banking changes" in product and "`in_progress`" in product
    assert "| 1/2 |" in product, "features done counted from the event log"
    assert "INIT-2026-0041" in part.split("### Internal")[1].split("###")[0]
    assert "INIT-2026-0042" in part.split("### Unclassified")[1].split("###")[0]
    assert "INIT-2026-0040-plan" not in part


def test_next_steps_for_open_initiatives_only(tmp_path):
    part = roadmap.render(_state(tmp_path))
    steps = part.split("### Next steps")[1]
    assert "**INIT-2026-0040** — Arm F02 gate 1 Owner: `human`. Blocking on: gate review." in steps
    assert "INIT-2026-0042" in steps and "INIT-2026-0041" not in steps


def test_no_tracks_means_one_table(tmp_path):
    part = roadmap.render(_state(tmp_path, tracks=False))
    assert "### Initiatives" in part and "### Unclassified" not in part


def test_write_keeps_everything_outside_the_markers(tmp_path):
    root = _state(tmp_path)
    (root / "roadmap.md").write_text(f"# Roadmap\n\nMine.\n\n{roadmap.BEGIN}\nold\n{roadmap.END}\n\n## INIT-2026-0040 notes\n\nKeep.\n")
    assert roadmap.main(["--check", "--state-root", str(root)]) == 1
    assert roadmap.main(["--write", "--state-root", str(root)]) == 0
    text = (root / "roadmap.md").read_text()
    assert text.startswith("# Roadmap\n\nMine.\n\n") and text.endswith("\n## INIT-2026-0040 notes\n\nKeep.\n")
    assert "old" not in text and "### Product" in text
    assert roadmap.main(["--check", "--state-root", str(root)]) == 0
    assert roadmap.main(["--write", "--state-root", str(root)]) == 0
    assert (root / "roadmap.md").read_text() == text, "idempotent"


def test_write_appends_the_markers_when_absent(tmp_path):
    root = _state(tmp_path)
    (root / "roadmap.md").write_text("# Roadmap\n")
    assert roadmap.main(["--check", "--state-root", str(root)]) == 1
    assert roadmap.main(["--write", "--state-root", str(root)]) == 0
    assert (root / "roadmap.md").read_text().startswith("# Roadmap\n\n" + roadmap.BEGIN)


def test_check_catches_state_drift(tmp_path):
    root = _state(tmp_path)
    (root / "roadmap.md").write_text(roadmap.render(root))
    assert roadmap.main(["--check", "--state-root", str(root)]) == 0
    reg = root / "features" / "INIT-2026-0042.md"
    reg.write_text(reg.read_text().replace("state: planning", "state: plan_review"))
    assert roadmap.main(["--check", "--state-root", str(root)]) == 1


def test_cli_prints_and_starter_has_markers(tmp_path, capsys):
    root = _state(tmp_path)
    assert cli.main(["roadmap", "--state-root", str(root)]) == 0
    assert roadmap.BEGIN in capsys.readouterr().out
    fresh = tmp_path / "fresh"
    assert cli.main(["init", str(fresh)]) == 0
    starter = (fresh / "roadmap.md").read_text()
    assert roadmap.BEGIN in starter and roadmap.END in starter
    assert "specfuse pm roadmap --write" in starter


def _untitled(root, init):
    reg = root / "features" / f"{init}.md"
    reg.write_text(reg.read_text().split("\n# ")[0] + "\n## Description\n\nNo heading here.\n")


def test_title_falls_back_to_the_hand_kept_roadmap_row(tmp_path):
    """#294: a registry with no `# ` heading keeps the title its roadmap row already shows."""
    root = _state(tmp_path)
    _untitled(root, "INIT-2026-0041")
    (root / "roadmap.md").write_text(
        "# Roadmap\n\n| ID | Title | Status |\n|---|---|---|\n"
        "| INIT-2026-0041 | Release pipeline \\| v2 | done |\n")
    internal = roadmap.render(root).split("### Internal")[1].split("###")[0]
    assert "| Release pipeline \\| v2 |" in internal
    assert roadmap.main(["--write", "--state-root", str(root)]) == 0
    text = (root / "roadmap.md").read_text()
    text = text.replace("| INIT-2026-0041 | Release pipeline \\| v2 | done |\n", "")
    (root / "roadmap.md").write_text(text)
    assert roadmap.main(["--check", "--state-root", str(root)]) == 0, "the generated row carries the title forward"


def test_heading_wins_over_the_roadmap_row(tmp_path):
    root = _state(tmp_path)
    (root / "roadmap.md").write_text("| [INIT-2026-0040](features/INIT-2026-0040.md) | Old name | x |\n")
    assert "| Banking changes |" in roadmap.render(root)


def test_check_names_initiatives_with_no_title(tmp_path, capsys):
    root = _state(tmp_path)
    _untitled(root, "INIT-2026-0042")
    roadmap.main(["--check", "--state-root", str(root)])
    assert "INIT-2026-0042" in capsys.readouterr().err
