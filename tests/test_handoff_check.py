"""`specfuse pm handoff check`: the contract's mechanical consumer gates."""

from __future__ import annotations

import json
import subprocess

import pytest

from specfuse.orchestrator import cli, handoff, paths

SECTIONS = [s.heading for s in handoff.parse_contract(
    paths.substrate("templates", handoff.CONTRACT)).sections]


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def _manifest_text(cid="FEAT-2026-0007", source="SOURCE", seven="_None._", drop=None, blank=None):
    out = [f"# Handoff manifest — {cid}", ""]
    for heading in SECTIONS:
        if heading == drop:
            continue
        out += [heading, ""]
        if heading.startswith("## 1."):
            out += [f"- **Correlation ID:** {cid}", "- **Feature title:** Demo",
                    f"- **Source commit:** {source}", "- **Produced:** 2026-12-21T00:00:00Z",
                    "- **Producer:** /prepare-handoff v0.3"]
        elif heading.startswith("## 7."):
            out += [seven]
        elif heading != blank:
            out += ["_None._"]
        out += [""]
    return "\n".join(out) + "\n"


@pytest.fixture
def specs(tmp_path):
    """A specs repo on `main` with one spec, and a manifest produced at HEAD."""
    repo = tmp_path / "specs"
    (repo / "api" / "specs" / "v1").mkdir(parents=True)
    (repo / "api" / "docs" / "handoffs").mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main", str(repo))
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "api" / "specs" / "v1" / "a.yaml").write_text("a: 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "spec")
    head = _git(repo, "rev-parse", "--short", "HEAD")
    manifest = repo / "api" / "docs" / "handoffs" / "FEAT-2026-0007.md"
    manifest.write_text(_manifest_text(source=head))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "handoff")
    return repo, manifest


def _commit(repo, rel, text="x\n"):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", f"touch {rel}")


def _kinds(manifest, **kw):
    findings, _ = handoff.check(manifest, **kw)
    return [f.kind for f in findings]


def test_the_template_names_eleven_sections():
    assert len(SECTIONS) == 11
    assert SECTIONS[6] == "## 7. Open spec issues blocking planning"


def test_a_fresh_complete_manifest_passes(specs):
    _, manifest = specs
    assert _kinds(manifest) == []


def test_commits_to_exempt_paths_keep_it_fresh(specs):
    repo, manifest = specs
    _commit(repo, "docs/notes.md")
    _commit(repo, "api/docs/handoffs/FEAT-2026-0008.md")
    assert _kinds(manifest) == []


def test_a_spec_change_after_the_source_commit_makes_it_stale(specs):
    repo, manifest = specs
    _commit(repo, "api/specs/v1/b.yaml")
    findings, _ = handoff.check(manifest)
    assert [f.kind for f in findings] == ["stale"]
    assert "api/specs/v1/b.yaml" in findings[0].message


def test_an_unknown_source_commit_is_stale(specs):
    repo, _ = specs
    manifest = repo / "api" / "docs" / "handoffs" / "FEAT-2026-0007.md"
    manifest.write_text(_manifest_text(source="deadbee"))
    assert _kinds(manifest) == ["stale"]


def test_missing_section_is_a_finding(specs):
    _, manifest = specs
    manifest.write_text(_manifest_text(source="HEAD", drop=SECTIONS[9]))
    assert "missing_section" in _kinds(manifest)


def test_blank_section_is_a_finding_and_names_the_marker(specs):
    _, manifest = specs
    manifest.write_text(_manifest_text(source="HEAD", blank=SECTIONS[5]))
    findings, _ = handoff.check(manifest)
    blank = [f for f in findings if f.kind == "empty_section"]
    assert blank and "_None._" in blank[0].message


def test_out_of_order_sections_are_a_finding(specs):
    _, manifest = specs
    text = _manifest_text(source="HEAD")
    text = text.replace(SECTIONS[1], "## TMP").replace(SECTIONS[2], SECTIONS[1]).replace("## TMP", SECTIONS[2])
    manifest.write_text(text)
    assert "section_order" in _kinds(manifest)


def test_correlation_id_must_match_the_filename(specs):
    _, manifest = specs
    manifest.write_text(_manifest_text(cid="FEAT-2026-0009", source="HEAD"))
    assert "header_field" in _kinds(manifest)
    manifest.write_text(_manifest_text(cid="T-1", source="HEAD"))
    assert "header_field" in _kinds(manifest)


def test_an_init_keyed_manifest_from_the_dossier_path_is_accepted(specs):
    repo, _ = specs
    manifest = repo / "api" / "docs" / "handoffs" / "INIT-2026-0004.md"
    manifest.write_text(_manifest_text(cid="INIT-2026-0004", source="HEAD"))
    findings, info = handoff.check(manifest)
    assert [f.kind for f in findings] == []
    assert info["correlation_id"] == "INIT-2026-0004"


def test_a_manifest_keyed_by_a_keyed_feature_id_is_accepted(specs):
    """A specs repo with a project key mints FEAT-<KEY>-YYYY-NNNN and names manifests after it (#201)."""
    repo, _ = specs
    manifest = repo / "api" / "docs" / "handoffs" / "FEAT-ACME-2026-0001.md"
    manifest.write_text(_manifest_text(cid="FEAT-ACME-2026-0001", source="HEAD"))
    findings, info = handoff.check(manifest)
    assert [f.kind for f in findings] == []
    assert info["correlation_id"] == "FEAT-ACME-2026-0001"


@pytest.mark.parametrize("cid", [
    "FEAT-acme-2026-0001",     # key must be upper case
    "FEAT-A-2026-0001",        # key is 2 to 6 characters
    "FEAT-ACMEINC-2026-0001",  # ... not 7
    "FEAT-1ACME-2026-0001",    # and starts with a letter
    "INIT-ACME-2026-0001",     # an initiative takes no key
    "FEAT-ACME-2026-0001/F01",
])
def test_malformed_keyed_ids_are_still_rejected(specs, cid):
    repo, _ = specs
    manifest = repo / "api" / "docs" / "handoffs" / f"{cid.replace('/', '-')}.md"
    manifest.write_text(_manifest_text(cid=cid, source="HEAD"))
    assert "header_field" in _kinds(manifest)


def test_open_blockers_in_section_7_stop_planning(specs):
    _, manifest = specs
    seven = ("| Issue | Title | Assignee |\n|---|---|---|\n"
             "| `acme/specs#12` | Ambiguous totals | someone |\n\n"
             "> _§7 is non-empty. Per the contract, the PM agent will not transition this "
             "feature to `planning` until these issues are resolved._")
    manifest.write_text(_manifest_text(source="HEAD", seven=seven))
    findings, _ = handoff.check(manifest)
    blockers = [f for f in findings if f.kind == "open_blockers"]
    assert blockers and "acme/specs#12" in blockers[0].message


def test_empty_marker_followed_by_prose_is_empty(specs):
    _, manifest = specs
    manifest.write_text(_manifest_text(source="HEAD", seven="_None._ Decided on 2026-11-05 (§11)."))
    assert "open_blockers" not in _kinds(manifest)


def test_project_contract_without_manifest_headings_falls_back_with_a_note(specs, tmp_path):
    _, manifest = specs
    state = tmp_path / "orch"
    (state / "project").mkdir(parents=True)
    (state / "project" / handoff.CONTRACT).write_text("# A hand-written contract\n\n### 1. Feature header\n")
    findings, info = handoff.check(manifest, state_root=state)
    assert findings == []
    assert any("Manifest heading" in n for n in info["notes"])


def test_cli_exit_codes_and_json(specs, capsys):
    repo, manifest = specs
    assert cli.main(["handoff", "check", "--manifest", str(manifest)]) == 0
    assert "ok: ready to register" in capsys.readouterr().out
    _commit(repo, "api/specs/v1/c.yaml")
    assert cli.main(["handoff", "check", "--manifest", str(manifest), "--json"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["findings"][0]["kind"] == "stale"
    assert out["correlation_id"] == "FEAT-2026-0007"
    assert cli.main(["handoff", "check", "--manifest", str(repo / "nope.md")]) == 2


def test_check_writes_nothing(specs):
    repo, manifest = specs
    before = _git(repo, "status", "--porcelain")
    handoff.check(manifest)
    assert _git(repo, "status", "--porcelain") == before


def _contract_with_inputs(tmp_path, inputs_paragraph):
    """A project contract: the template, with its Freshness inputs paragraph replaced."""
    template = paths.substrate("templates", handoff.CONTRACT).read_text(encoding="utf-8")
    start = template.index("Freshness inputs: TODO(project)")
    end = template.index("\n\n", start)
    state = tmp_path / "orch"
    (state / "project").mkdir(parents=True)
    (state / "project" / handoff.CONTRACT).write_text(
        template[:start] + inputs_paragraph + template[end:], encoding="utf-8")
    return state


_INPUTS = ("Freshness inputs: `api/specs/v1/`, `api/docs/Handbook_*.md`,\n"
           "`acme-project.json`.")


def test_the_template_names_no_freshness_inputs():
    contract = handoff.parse_contract(paths.substrate("templates", handoff.CONTRACT))
    assert contract.freshness_inputs == []
    assert contract.exempt_paths == ["api/docs/handoffs/", "docs/"]


def test_freshness_inputs_are_parsed_across_lines(tmp_path):
    state = _contract_with_inputs(tmp_path, _INPUTS)
    contract = handoff.load_contract(state)
    assert contract.freshness_inputs == ["api/specs/v1/", "api/docs/Handbook_*.md",
                                         "acme-project.json"]
    assert contract.notes == []


def test_with_freshness_inputs_only_an_input_makes_it_stale(specs, tmp_path):
    repo, manifest = specs
    state = _contract_with_inputs(tmp_path, _INPUTS)
    _commit(repo, ".agent/state.json")
    _commit(repo, "scripts/tool.sh")
    _commit(repo, "api/docs/Other.md")
    assert _kinds(manifest, state_root=state) == []
    _commit(repo, "api/docs/Handbook_API.md")
    findings, _ = handoff.check(manifest, state_root=state)
    assert [f.kind for f in findings] == ["stale"]
    assert "freshness inputs" in findings[0].message
    assert "api/docs/Handbook_API.md" in findings[0].message
    assert "scripts/tool.sh" not in findings[0].message


def test_a_root_file_input_makes_it_stale(specs, tmp_path):
    repo, manifest = specs
    state = _contract_with_inputs(tmp_path, _INPUTS)
    _commit(repo, "acme-project.json")
    assert _kinds(manifest, state_root=state) == ["stale"]


def test_without_freshness_inputs_an_unlisted_path_still_makes_it_stale(specs):
    repo, manifest = specs
    _commit(repo, "scripts/tool.sh")
    assert _kinds(manifest) == ["stale"]


def test_a_todo_inputs_paragraph_names_no_inputs(tmp_path):
    state = _contract_with_inputs(
        tmp_path, "Freshness inputs: TODO(project): `api/specs/v1/` and the rest.")
    assert handoff.load_contract(state).freshness_inputs == []
