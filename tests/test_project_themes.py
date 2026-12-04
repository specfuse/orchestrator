"""Project-defined planning themes (#141, following specfuse/specfuse#265).

Core's mint schema gained an optional, kebab-case `theme` and a closed `scores` block.
Which themes exist is the project's call: an orchestration repo declares them in
`project/themes.yml`, the same shape and rules as `project/tracks.yml` (#132). When it
does, a registry whose `theme` is not declared is an error and a registry without one is a
warning. When it declares none, any kebab-case `theme` passes. Themes are independent of
tracks: each file is checked on its own.
"""

from __future__ import annotations

import sys
from pathlib import Path

from specfuse.orchestrator import validate_frontmatter

REGISTRY = """---
correlation_id: INIT-2026-0042
state: drafting
involved_repos:
  - acme/api
autonomy_default: review
{extra}feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
---

# Fixture initiative
"""

THEMES = """themes:
  - id: workforce
    title: Workforce
  - id: compliance
    title: Compliance
    description: Permits, registries, health and safety obligations.
"""

TRACKS = """tracks:
  - id: product
    title: Product
"""


def _repo(tmp_path: Path, themes: str | None = None, tracks: str | None = None) -> Path:
    root = tmp_path / "orch"
    (root / "project").mkdir(parents=True)
    (root / "features").mkdir()
    if themes is not None:
        (root / "project" / "themes.yml").write_text(themes)
    if tracks is not None:
        (root / "project" / "tracks.yml").write_text(tracks)
    return root


def _registry(root: Path, theme: str | None = None, extra: str = "") -> Path:
    path = root / "features" / "INIT-2026-0042.md"
    lines = extra + ("" if theme is None else f"theme: {theme}\n")
    path.write_text(REGISTRY.format(extra=lines))
    return path


def test_declared_theme_validates(tmp_path):
    root = _repo(tmp_path, THEMES)
    assert validate_frontmatter.validate(_registry(root, "compliance")) == []


def test_undeclared_theme_fails_when_the_project_declares_themes(tmp_path):
    root = _repo(tmp_path, THEMES)
    errors = validate_frontmatter.validate(_registry(root, "marketing"))
    assert len(errors) == 1
    assert "'marketing'" in errors[0] and "workforce, compliance" in errors[0]
    assert "project/themes.yml" in errors[0]


def test_any_kebab_theme_passes_when_no_themes_are_declared(tmp_path):
    root = _repo(tmp_path)
    assert validate_frontmatter.validate(_registry(root, "anything-goes")) == []


def test_empty_theme_list_means_none_declared(tmp_path):
    root = _repo(tmp_path, "themes: []\n")
    assert validate_frontmatter.validate(_registry(root, "anything-goes")) == []


def test_non_kebab_theme_fails_at_the_schema(tmp_path):
    root = _repo(tmp_path)
    errors = validate_frontmatter.validate(_registry(root, "Supplier_Cost"))
    assert errors and all("theme" in e for e in errors)


def test_missing_theme_is_a_warning_not_an_error(tmp_path, monkeypatch, capsys):
    root = _repo(tmp_path, THEMES)
    path = _registry(root)
    assert validate_frontmatter.validate(path) == []
    monkeypatch.setattr(sys, "argv", ["validate-frontmatter", "--file", str(path)])
    assert validate_frontmatter.main() == 0
    err = capsys.readouterr().err
    assert "warning:" in err and "no `theme`" in err


def test_malformed_themes_file_is_reported(tmp_path):
    root = _repo(tmp_path, "themes:\n  - id: Not Kebab\n    title: X\n")
    errors = validate_frontmatter.validate(_registry(root, "workforce"))
    assert errors and "project/themes.yml" in errors[0] and "kebab-case" in errors[0]


def test_duplicate_theme_ids_are_reported(tmp_path):
    root = _repo(tmp_path, "themes:\n  - {id: workforce, title: A}\n  - {id: workforce, title: B}\n")
    errors = validate_frontmatter.validate(_registry(root, "workforce"))
    assert errors and "duplicate theme id" in errors[0]


def test_registry_outside_an_orchestration_repo_skips_the_membership_check(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "INIT-2026-0042.md"
    path.write_text(REGISTRY.format(extra="theme: anything\n"))
    assert validate_frontmatter.validate(path) == []


def test_track_and_theme_are_checked_independently(tmp_path):
    root = _repo(tmp_path, THEMES, TRACKS)
    ok = _registry(root, "workforce", extra="track: product\n")
    assert validate_frontmatter.validate(ok) == []
    both_bad = _registry(root, "marketing", extra="track: platform\n")
    errors = validate_frontmatter.validate(both_bad)
    assert len(errors) == 2
    assert "at track:" in errors[0] and "at theme:" in errors[1]


def test_a_theme_does_not_need_a_tracks_file_and_vice_versa(tmp_path, monkeypatch, capsys):
    root = _repo(tmp_path, THEMES)
    path = _registry(root, "workforce", extra="track: anything-goes\n")
    monkeypatch.setattr(sys, "argv", ["validate-frontmatter", "--file", str(path)])
    assert validate_frontmatter.main() == 0
    assert "warning:" not in capsys.readouterr().err


def test_a_scores_estimate_validates(tmp_path):
    root = _repo(tmp_path)
    scores = ("scores:\n  ci: 8\n  bv: 7\n  tf: 9\n  coi: 4\n  r: 3\n"
              "  criteria_revision: 1\n  estimated: \"2026-12-04\"\n")
    assert validate_frontmatter.validate(_registry(root, extra=scores)) == []


def test_scores_are_closed_and_bounded(tmp_path):
    root = _repo(tmp_path)
    errors = validate_frontmatter.validate(
        _registry(root, extra="scores:\n  ci: 11\n  bv: 7\n  tf: 9\n  coi: 4\n  r: 3\n  weight: 2\n"))
    assert errors and all("scores" in e for e in errors)
