"""Project-defined roadmap tracks (#132, following specfuse/specfuse#258).

Core's mint schema gained an optional, kebab-case `track`. Which tracks exist is the
project's call: an orchestration repo declares them in `project/tracks.yml`. When it does,
a registry whose `track` is not declared is an error and a registry without one is a
warning, so adoption can be gradual. When it declares none, any kebab-case `track` passes.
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
{track}feature_graph:
  - id: F01
    type: implementation
    depends_on: []
    assigned_repo: acme/api
---

# Fixture initiative
"""

TRACKS = """tracks:
  - id: product
    title: Product
  - id: platform
    title: Platform
    description: Infrastructure and tooling.
"""


def _repo(tmp_path: Path, tracks: str | None = None) -> Path:
    root = tmp_path / "orch"
    (root / "project").mkdir(parents=True)
    (root / "features").mkdir()
    if tracks is not None:
        (root / "project" / "tracks.yml").write_text(tracks)
    return root


def _registry(root: Path, track: str | None) -> Path:
    path = root / "features" / "INIT-2026-0042.md"
    path.write_text(REGISTRY.format(track="" if track is None else f"track: {track}\n"))
    return path


def test_declared_track_validates(tmp_path):
    root = _repo(tmp_path, TRACKS)
    assert validate_frontmatter.validate(_registry(root, "platform")) == []


def test_undeclared_track_fails_when_the_project_declares_tracks(tmp_path):
    root = _repo(tmp_path, TRACKS)
    errors = validate_frontmatter.validate(_registry(root, "marketing"))
    assert len(errors) == 1
    assert "'marketing'" in errors[0] and "product, platform" in errors[0]


def test_any_kebab_track_passes_when_no_tracks_are_declared(tmp_path):
    root = _repo(tmp_path)
    assert validate_frontmatter.validate(_registry(root, "anything-goes")) == []


def test_empty_track_list_means_none_declared(tmp_path):
    root = _repo(tmp_path, "tracks: []\n")
    assert validate_frontmatter.validate(_registry(root, "anything-goes")) == []


def test_non_kebab_track_fails_at_the_schema(tmp_path):
    root = _repo(tmp_path)
    errors = validate_frontmatter.validate(_registry(root, "Product_Line"))
    assert errors and all("track" in e for e in errors)


def test_missing_track_is_a_warning_not_an_error(tmp_path, monkeypatch, capsys):
    root = _repo(tmp_path, TRACKS)
    path = _registry(root, None)
    assert validate_frontmatter.validate(path) == []
    monkeypatch.setattr(sys, "argv", ["validate-frontmatter", "--file", str(path)])
    assert validate_frontmatter.main() == 0
    err = capsys.readouterr().err
    assert "warning:" in err and "no `track`" in err


def test_malformed_tracks_file_is_reported(tmp_path):
    root = _repo(tmp_path, "tracks:\n  - id: Not Kebab\n    title: X\n")
    errors = validate_frontmatter.validate(_registry(root, "product"))
    assert errors and "project/tracks.yml" in errors[0] and "kebab-case" in errors[0]


def test_duplicate_track_ids_are_reported(tmp_path):
    root = _repo(tmp_path, "tracks:\n  - {id: product, title: A}\n  - {id: product, title: B}\n")
    errors = validate_frontmatter.validate(_registry(root, "product"))
    assert errors and "duplicate track id" in errors[0]


def test_registry_outside_an_orchestration_repo_skips_the_membership_check(tmp_path, monkeypatch):
    monkeypatch.delenv("SPECFUSE_ORCH_STATE", raising=False)
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "INIT-2026-0042.md"
    path.write_text(REGISTRY.format(track="track: anything\n"))
    assert validate_frontmatter.validate(path) == []
