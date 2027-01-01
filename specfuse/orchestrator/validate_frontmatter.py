#!/usr/bin/env python3
"""Validate the YAML frontmatter of a feature registry file against
shared/schemas/feature-frontmatter.schema.json.

Supported invocation patterns (only two):

    # Stdin — pipe the full content of a feature file:
    cat features/FEAT-2026-0004.md | specfuse validate-frontmatter
    specfuse validate-frontmatter --stdin   # explicit alias (same behaviour)

    # File — pass a path to a feature .md file:
    specfuse validate-frontmatter --file features/FEAT-2026-0004.md

Any other form (positional arguments, --feature, --input, etc.) is rejected with
an error pointing at the two supported patterns above.

Exit codes:
    0 — frontmatter present and validated successfully against the schema
    1 — frontmatter validation failed (details on stderr)
    2 — setup error (missing dependency, schema not found, no frontmatter block,
        YAML parse failure, bad input, etc.)

The script is the parallel helper to specfuse validate-event for feature
frontmatter validation, per shared/rules/verify-before-report.md §3 (any
feature frontmatter that fails feature-frontmatter.schema.json is invalid;
verify before committing).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from specfuse.orchestrator import paths

try:
    import yaml
except ImportError:
    sys.stderr.write(
        "error: the 'pyyaml' package is required.\n"
        "       install it with: pip install specfuse-orchestrator\n"
    )
    sys.exit(2)

try:
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
except ImportError:
    sys.stderr.write(
        "error: the 'jsonschema' package is required.\n"
        "       install it with: pip install specfuse-orchestrator\n"
    )
    sys.exit(2)

# The core mint contract feature-frontmatter.schema.json composes by `$ref`
# (specfuse/specfuse#179). A byte-identical vendored copy of core's file, resolved
# from this package's substrate by its `$id` — never fetched over the network.
MINT_SCHEMA_FILE = "feature-mint.schema.json"

_UNSUPPORTED_HINT = (
    "Supported invocation patterns:\n"
    "  cat features/FEAT-XXXX-NNNN.md | specfuse validate-frontmatter          # stdin\n"
    "  specfuse validate-frontmatter --stdin                                     # stdin (explicit)\n"
    "  specfuse validate-frontmatter --file features/FEAT-XXXX-NNNN.md          # file\n"
)


def _load_schema(name: str) -> dict:
    schema_path = paths.substrate("schemas", name)
    if not schema_path.is_file():
        sys.stderr.write(f"error: schema not found at {schema_path}\n")
        sys.exit(2)
    with schema_path.open("r", encoding="utf-8") as f:
        schema = json.load(f)
    Draft202012Validator.check_schema(schema)
    return schema


def load_validator() -> Draft202012Validator:
    schema = _load_schema("feature-frontmatter.schema.json")
    mint = _load_schema(MINT_SCHEMA_FILE)
    registry = Registry().with_resource(mint["$id"], Resource.from_contents(mint))
    return Draft202012Validator(schema, registry=registry)


def extract_frontmatter(content: str, source: str) -> dict:
    """Extract and parse the YAML frontmatter block from a markdown file.

    Frontmatter is a `---`-fenced block at the top of the file (the first line
    must be `---`; the block ends at the next `---` line). Returns the parsed
    dict on success; exits with code 2 on any error.
    """
    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        sys.stderr.write(
            f"error: {source}: no YAML frontmatter block found "
            "(file must start with a `---` fence)\n"
        )
        sys.exit(2)

    end_index = None
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            end_index = i
            break

    if end_index is None:
        sys.stderr.write(
            f"error: {source}: frontmatter block opened with `---` but never closed\n"
        )
        sys.exit(2)

    frontmatter_text = "\n".join(lines[1:end_index])
    try:
        data = yaml.safe_load(frontmatter_text)
    except yaml.YAMLError as exc:
        sys.stderr.write(f"error: {source}: YAML parse failure — {exc}\n")
        sys.exit(2)

    if not isinstance(data, dict):
        sys.stderr.write(
            f"error: {source}: frontmatter parsed to a non-object type "
            f"({type(data).__name__}); expected a YAML mapping\n"
        )
        sys.exit(2)

    return data


def _is_mint_echo(err, validator: Draft202012Validator, frontmatter: dict) -> bool:
    """Whether *err* is the misleading echo of a failed mint contract.

    When the `$ref`'d mint schema fails (a bad `state`, a missing field), jsonschema
    counts none of its properties as evaluated, so the root `unevaluatedProperties`
    also reports `correlation_id`, `state`, … as unexpected — pointing at fields that
    are allowed, next to the real error. Drop that error unless the frontmatter has a
    key neither schema declares, in which case the report is genuine.
    """
    if err.validator != "unevaluatedProperties" or list(err.absolute_path):
        return False
    declared = set(validator.schema.get("properties", {}))
    declared |= set(_load_schema(MINT_SCHEMA_FILE).get("properties", {}))
    return set(frontmatter) <= declared


# What a typed external blocker's kind allows (#206), for an error a person can act on: the
# schema's own if/then message ("'closed' was expected") does not say why.
BLOCKER_RULE = ("`issue` takes `until: closed` and a ref `owner/repo#N`; `pr` takes `until: merged` "
                "or `closed` and a ref `owner/repo#N`; `release` takes `until: published` and a ref "
                "`owner/repo@<version or glob>`")
_BLOCKER_LISTS = ("blocked_by", "blocked_by_cleared")


def _message(err, frontmatter: dict) -> str:
    """*err*'s message, made specific for a blocker whose `until` or `ref` does not fit its kind."""
    path = list(err.absolute_path)
    if (len(path) == 4 and path[0] == "next_step" and path[1] in _BLOCKER_LISTS
            and path[3] in ("until", "ref") and "then" in err.schema_path):
        try:
            kind = frontmatter["next_step"][path[1]][path[2]]["kind"]
        except (KeyError, IndexError, TypeError):
            return err.message
        return f"{path[3]} {err.instance!r} does not fit kind `{kind}`: {BLOCKER_RULE}"
    return err.message


def errors_for(validator: Draft202012Validator, frontmatter: dict, source: str) -> list[str]:
    """Error strings for *frontmatter*, sorted by path; empty means it validated. Also the
    rules the schema cannot state: `needs_human` ids unique across the step's lists, and
    standing authorization ids unique within theirs (#212)."""
    errors = sorted(
        validator.iter_errors(frontmatter), key=lambda e: list(e.absolute_path)
    )
    return [
        f"{source} at {'/'.join(str(p) for p in err.absolute_path) or '(root)'}: "
        f"{_message(err, frontmatter)}"
        for err in errors
        if not _is_mint_echo(err, validator, frontmatter)
    ] + needs_human_id_errors(frontmatter, source) + standing_id_errors(frontmatter, source)


def standing_id_errors(frontmatter: dict, source: str) -> list[str]:
    """Errors for a standing authorization id used twice in `history.standing_authorizations`:
    a reference `<INIT>#standing/<id>` must name one record (#212)."""
    if not isinstance(frontmatter, dict):
        return []
    history = frontmatter.get("history") if isinstance(frontmatter.get("history"), dict) else {}
    items = history.get("standing_authorizations")
    seen: set[str] = set()
    errors = []
    for i, item in enumerate(items if isinstance(items, list) else []):
        sid = item.get("id") if isinstance(item, dict) else None
        if not isinstance(sid, str):
            continue
        if sid in seen:
            errors.append(f"{source} at history/standing_authorizations/{i}/id: id {sid!r} is used "
                          "more than once in standing_authorizations")
        seen.add(sid)
    return errors


def needs_human_id_errors(frontmatter: dict, source: str) -> list[str]:
    """Errors for a `needs_human` id used twice across `needs_human` and `needs_human_answered`:
    a reference `<INIT>#needs_human/<id>` must name one answer (#212)."""
    if not isinstance(frontmatter, dict):
        return []
    step = frontmatter.get("next_step") if isinstance(frontmatter.get("next_step"), dict) else {}
    history = frontmatter.get("history") if isinstance(frontmatter.get("history"), dict) else {}
    seen: set[str] = set()
    errors = []
    places = [("next_step", step, "needs_human"), ("next_step", step, "needs_human_answered"),
              ("history", history, "needs_human_answered")]
    for where, block, key in places:
        items = block.get(key)
        for i, item in enumerate(items if isinstance(items, list) else []):
            nid = item.get("id") if isinstance(item, dict) else None
            if not isinstance(nid, str):
                continue
            if nid in seen:
                errors.append(f"{source} at {where}/{key}/{i}/id: id {nid!r} is used more than "
                              "once across needs_human and needs_human_answered")
            seen.add(nid)
    return errors


# Project-defined vocabularies. Core's mint schema fixes the shape of `track` (#132,
# specfuse/specfuse#258) and `theme` (#141, specfuse/specfuse#265): an optional kebab-case id.
# Which ids exist, their order and titles are the project's call, declared in the orchestration
# repo, one file per field. No declaration (no file, or an empty list) = nothing to check.
# `track` and `theme` are independent: a theme may span tracks.
TRACKS_FILE = "project/tracks.yml"
THEMES_FILE = "project/themes.yml"
# (frontmatter field, declaration file, list key in that file), checked in this order.
VOCABULARIES = (("track", TRACKS_FILE, "tracks"), ("theme", THEMES_FILE, "themes"))
_KEBAB_ID = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")


def _orchestration_repo(path: Path | None) -> Path | None:
    """The orchestration repo a registry belongs to: the nearest ancestor of *path* holding
    `project/` and `features/`, else the one `paths.state_root()` resolves, else None."""
    if path is not None:
        for candidate in Path(path).resolve().parents:
            if (candidate / "project").is_dir() and (candidate / "features").is_dir():
                return candidate
    try:
        return paths.state_root()
    except RuntimeError:
        return None


def _declared(repo: Path | None, file: str, key: str, field: str) -> tuple[list[str] | None, list[str]]:
    """(ids declared under *key* in *repo*/*file*, in order, or None when none are declared;
    problems with the file)."""
    if repo is None or not (repo / file).is_file():
        return None, []
    try:
        doc = yaml.safe_load((repo / file).read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return None, [f"{file}: not valid YAML: {exc}"]
    entries = doc.get(key) if isinstance(doc, dict) else None
    if not entries:
        return None, []
    if not isinstance(entries, list):
        return None, [f"{file}: `{key}` must be a list of {{id, title, description?}}"]
    ids: list[str] = []
    for i, entry in enumerate(entries):
        eid = entry.get("id") if isinstance(entry, dict) else None
        title = entry.get("title") if isinstance(entry, dict) else None
        if not isinstance(eid, str) or not _KEBAB_ID.match(eid) or not isinstance(title, str) or not title.strip():
            return None, [f"{file}: {key}[{i}] needs a kebab-case `id` and a non-empty `title`"]
        if eid in ids:
            return None, [f"{file}: duplicate {field} id {eid!r}"]
        ids.append(eid)
    return ids, []


def _findings(frontmatter: dict, source: str, repo: Path | None,
              field: str, file: str, key: str) -> tuple[list[str], list[str]]:
    """(errors, warnings) for *frontmatter*'s *field* against the ids the project declares.

    Ids declared: an undeclared value is an error; a missing one is a warning, so a project
    can adopt the field gradually. None declared: nothing is checked. A value the schema
    already rejects (not a kebab-case string) is left to the schema error.
    """
    ids, problems = _declared(repo, file, key, field)
    if problems:
        return [f"{source}: {p}" for p in problems], []
    if ids is None:
        return [], []
    value = frontmatter.get(field) if isinstance(frontmatter, dict) else None
    if value is None:
        return [], [f"{source}: no `{field}`; this project declares {key} in {file} "
                    f"({', '.join(ids)})"]
    if isinstance(value, str) and _KEBAB_ID.match(value) and value not in ids:
        return [f"{source} at {field}: {value!r} is not declared in {file} "
                f"({', '.join(ids)})"], []
    return [], []


def declared_tracks(repo: Path | None) -> tuple[list[str] | None, list[str]]:
    """(track ids in declared order, or None when none are declared; problems with the file)."""
    return _declared(repo, TRACKS_FILE, "tracks", "track")


def declared_themes(repo: Path | None) -> tuple[list[str] | None, list[str]]:
    """(theme ids in declared order, or None when none are declared; problems with the file)."""
    return _declared(repo, THEMES_FILE, "themes", "theme")


def track_findings(frontmatter: dict, source: str, repo: Path | None) -> tuple[list[str], list[str]]:
    """(errors, warnings) for *frontmatter*'s `track` against the project's declared tracks."""
    return _findings(frontmatter, source, repo, "track", TRACKS_FILE, "tracks")


def theme_findings(frontmatter: dict, source: str, repo: Path | None) -> tuple[list[str], list[str]]:
    """(errors, warnings) for *frontmatter*'s `theme` against the project's declared themes."""
    return _findings(frontmatter, source, repo, "theme", THEMES_FILE, "themes")


def membership_findings(frontmatter: dict, source: str, repo: Path | None) -> tuple[list[str], list[str]]:
    """(errors, warnings) for every project-declared vocabulary: `track`, then `theme`."""
    errors: list[str] = []
    warnings: list[str] = []
    for field, file, key in VOCABULARIES:
        e, w = _findings(frontmatter, source, repo, field, file, key)
        errors += e
        warnings += w
    return errors, warnings


def needs_human_findings(frontmatter: dict, source: str) -> list[str]:
    """Warnings for a `next_step` a person owns that does not say, in structure, what they owe,
    and for an answered item still listed as owed (#212).

    `owner: human` with no owed `needs_human` item leaves coordinators parsing prose. A warning
    for now, so registries written before the field existed keep validating; it becomes an
    error once they are backfilled.
    """
    step = frontmatter.get("next_step")
    if not isinstance(step, dict):
        return []
    warnings = []
    needs = step.get("needs_human") if isinstance(step.get("needs_human"), list) else []
    owed = [item for item in needs if isinstance(item, dict) and not item.get("answer")]
    if step.get("owner") == "human" and not owed:
        warnings.append(
            f"{source}: next_step.owner is `human` but next_step.needs_human is missing — "
            "add `needs_human: [{what, do, level: stops|call, since}]` so coordinators "
            "need not parse summary/blocking_on (will become an error in a later release)"
        )
    for i, item in enumerate(needs):
        if isinstance(item, dict) and not item.get("id") and not item.get("answer"):
            warnings.append(
                f"{source}: next_step.needs_human[{i}] has no `id` — add one (for example "
                f"`id: nh-{i + 1}`, unique across needs_human and needs_human_answered) so "
                "`specfuse pm answer --id` can name it and its answer keeps a stable reference (#305)"
            )
    for i, item in enumerate(needs):
        if isinstance(item, dict) and item.get("answer"):
            warnings.append(
                f"{source}: next_step.needs_human[{i}] carries an answer but is still listed as "
                "owed — record answers with `specfuse pm answer`, which moves the item to "
                "needs_human_answered"
            )
    return warnings


def check(path: Path | str) -> tuple[list[str], list[str]]:
    """(errors, warnings) for a feature file: the schema, then the project's track and theme
    membership, then a `next_step` a person owns without `needs_human` (a warning)."""
    path = Path(path)
    validator = load_validator()
    content = read_content_from_file(path)
    frontmatter = extract_frontmatter(content, str(path))
    errors = errors_for(validator, frontmatter, str(path))
    member_errors, warnings = membership_findings(frontmatter, str(path), _orchestration_repo(path))
    return errors + member_errors, warnings + needs_human_findings(frontmatter, str(path))


def validate(path: Path | str) -> list[str]:
    """Validate a feature file's YAML frontmatter against feature-frontmatter.schema.json and,
    when the project declares tracks or themes, its `track` and `theme` against them.

    Returns a list of error strings; empty means the frontmatter validated. Membership
    warnings (a missing `track` or `theme`) are not errors; `check()` returns them.
    """
    return check(path)[0]


def read_content_from_file(path: Path) -> str:
    if not path.is_file():
        sys.stderr.write(f"error: file not found: {path}\n")
        sys.exit(2)
    with path.open("r", encoding="utf-8") as f:
        return f.read()


def read_content_from_stdin() -> str:
    data = sys.stdin.read()
    if not data.strip():
        sys.stderr.write("error: no input on stdin\n")
        sys.exit(2)
    return data


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate feature frontmatter against shared/schemas/feature-frontmatter.schema.json.",
        epilog=_UNSUPPORTED_HINT,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--file",
        type=Path,
        metavar="PATH",
        help="Path to a feature .md file whose frontmatter will be validated.",
    )
    parser.add_argument(
        "--stdin",
        action="store_true",
        default=False,
        help="Explicitly read the feature file from stdin (same behaviour as omitting --file).",
    )

    known, unknown = parser.parse_known_args()
    if unknown:
        sys.stderr.write(
            f"error: unsupported argument(s): {' '.join(unknown)}\n\n"
            + _UNSUPPORTED_HINT
        )
        return 2

    args = known

    if args.file is not None and args.stdin:
        sys.stderr.write(
            "error: --file and --stdin are mutually exclusive.\n\n"
            + _UNSUPPORTED_HINT
        )
        return 2

    if args.file is not None:
        source = str(args.file)
        errors, warnings = check(args.file)
    else:
        source = "<stdin>"
        content = read_content_from_stdin()
        validator = load_validator()
        frontmatter = extract_frontmatter(content, source)
        errors = errors_for(validator, frontmatter, source)
        member_errors, warnings = membership_findings(frontmatter, source, _orchestration_repo(None))
        errors += member_errors
        warnings += needs_human_findings(frontmatter, source)

    for warning in warnings:
        sys.stderr.write(f"warning: {warning}\n")

    if errors:
        for err in errors:
            sys.stderr.write(err + "\n")
        sys.stderr.write(
            f"\n{len(errors)} validation error(s) in frontmatter of {source}.\n"
        )
        return 1

    sys.stdout.write(f"ok: {source} frontmatter validated against feature-frontmatter.schema.json\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
