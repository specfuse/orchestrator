#
# Copyright 2026 Specfuse contributors.
#
"""The environment a QA-execution or live-host feature needs, named at decomposition (#224).

A `qa_execution` feature, and any feature whose acceptance needs a running host, depends on
things no implementation feature of the plan may build: a host to run against, tokens from an
identity provider, seeded data. Nothing asked whether they existed, so one QA feature blocked
after every implementation feature had merged (no audience for its tokens, no way to mint
them, no runner for the host), and a test plan asserted behaviour only a consent grant can
show while the fixtures used a password grant. `task-decomposition` therefore names the
environment on the graph entry:

    feature_graph:
      - id: F05
        type: qa_execution
        depends_on: [F02, F03, F04]
        assigned_repo: acme/api
        preflight: [dev-cert, test-users]      # checks of project/preflight.yml, run before dispatch
        environment:
          host:
            needs: "the API and the web app on the local HTTPS host"
            exists: true
          auth:
            needs: "access tokens for the two standing test users, audience `orders`"
            identity_provider: "authorization-code grant with a consent screen"
            exists: false
            resolution: {kind: feature, feature: F03}    # F03 builds it; F05 depends on F03
          data:
            needs: none                                    # the explicit "not needed"

Three pieces, always all three: `host`, `auth`, `data`. Each says what the feature `needs`
(`none` when it needs nothing of that kind) and whether that `exists` today. `auth` also says
what the assertions need from the identity provider (`identity_provider`: grant type, consent,
audience, claims). A piece that does not exist carries a `resolution`:

- `{kind: feature, feature: FNN}`: a feature of this graph builds it, and this feature depends
  on it (directly or through other features);
- `{kind: scoped, note}`: the plan is scoped to what exists; the note says what was left out;
- `{kind: moved, note}`: the assertions that need it were moved; the note says where.

This module is the check and the plan's "Environment" section. It is not a command of its
own: `specfuse pm evidence` (#223) runs it beside the default-branch check, because both
answer the same question at the same two points (plan-review Phase A and Phase B): was the
graph checked against what exists, before the human approves it?
"""

from __future__ import annotations

FIELD = "environment"
PREFLIGHT_FIELD = "preflight"
PIECES = ("host", "auth", "data")
SECTION = "Environment"
NONE = "none"
BY_FEATURE = "feature"
SCOPED = "scoped"
MOVED = "moved"
RESOLUTIONS = (BY_FEATURE, SCOPED, MOVED)
IDP = "identity_provider"
PREFLIGHT_FILE = "project/preflight.yml"


def needs_environment(entry: dict) -> bool:
    """A `qa_execution` entry always; any other entry that names an environment or declares
    preflight checks (it says it needs a host)."""
    return (entry.get("type") == "qa_execution" or FIELD in entry
            or bool(entry.get(PREFLIGHT_FIELD)))


def not_needed(piece) -> bool:
    return isinstance(piece, dict) and str(piece.get("needs") or "").strip().lower() == NONE


def preflight_names(entry: dict) -> list[str]:
    """The preflight check names an entry declares, each once, in declared order."""
    names = entry.get(PREFLIGHT_FIELD)
    if not isinstance(names, list):
        return []
    return list(dict.fromkeys(str(n) for n in names if isinstance(n, str) and n))


def _ancestors(graph: list[dict]) -> dict[str, set[str]]:
    """`{id: every id it depends on, transitively}`."""
    deps = {e["id"]: [d for d in (e.get("depends_on") or []) if isinstance(d, str)] for e in graph}
    out: dict[str, set[str]] = {}
    for fid in deps:
        seen: set[str] = set()
        stack = list(deps[fid])
        while stack:
            dep = stack.pop()
            if dep in seen:
                continue
            seen.add(dep)
            stack.extend(deps.get(dep, []))
        out[fid] = seen
    return out


def _resolution_problems(piece_name: str, resolution, fid: str, ids: set[str],
                         ancestors: set[str]) -> list[str]:
    if resolution is None:
        return [f"`{piece_name}` does not exist today and has no `resolution`: name the feature of "
                "this graph that builds it (`{kind: feature, feature: FNN}`), scope the plan to "
                "what exists (`{kind: scoped, note}`), or move the assertions that need it "
                "(`{kind: moved, note}`)"]
    if not isinstance(resolution, dict):
        return [f"`{piece_name}.resolution` must be a mapping (kind, and feature or note)"]
    kind = resolution.get("kind")
    if kind not in RESOLUTIONS:
        return [f"`{piece_name}.resolution.kind` must be one of {', '.join(RESOLUTIONS)}"]
    if kind == BY_FEATURE:
        builder = resolution.get("feature")
        if not isinstance(builder, str) or not builder:
            return [f"`{piece_name}.resolution` of kind `feature` needs `feature`: the id of the "
                    "feature of this graph that builds it"]
        if builder == fid:
            return [f"`{piece_name}.resolution` names {fid} itself; name the feature that builds "
                    "what is missing"]
        if builder not in ids:
            return [f"`{piece_name}.resolution` names {builder}, which is not in this graph"]
        if builder not in ancestors:
            return [f"`{piece_name}` is built by {builder}, but {fid} does not depend on it: add "
                    f"{builder} to `depends_on`, or {fid} can be dispatched before its "
                    "environment exists"]
        return []
    if not str(resolution.get("note") or "").strip():
        what = ("what the plan was scoped to and what was left out" if kind == SCOPED
                else "where the assertions that need it were moved")
        return [f"`{piece_name}.resolution` of kind `{kind}` needs a `note`: {what}"]
    return []


def problems(entry: dict, ids: set[str], ancestors: set[str]) -> list[str]:
    """What is wrong with one entry's `environment`; empty when it is complete."""
    fid = entry["id"]
    env = entry.get(FIELD)
    if not isinstance(env, dict):
        return [f"`{FIELD}` must be a mapping with {', '.join(PIECES)}"]
    out = []
    for name in PIECES:
        piece = env.get(name)
        if not isinstance(piece, dict) or not str(piece.get("needs") or "").strip():
            out.append(f"`{FIELD}.{name}` is missing: say what the feature `needs` from the {name} "
                       f"(`needs: {NONE}` when nothing) and whether it `exists` today")
            continue
        if not_needed(piece):
            continue
        if name == "auth" and not str(piece.get(IDP) or "").strip():
            out.append(f"`{FIELD}.auth` needs `{IDP}`: what the assertions need from the identity "
                       "provider (grant type, consent, audience, claims)")
        exists = piece.get("exists")
        if not isinstance(exists, bool):
            out.append(f"`{FIELD}.{name}` needs `exists`: true or false, whether it exists today")
        elif not exists:
            out.extend(_resolution_problems(name, piece.get("resolution"), fid, ids, ancestors))
    return out


def _row(entry: dict) -> dict:
    env = entry.get(FIELD)
    pieces = {}
    for name in PIECES:
        piece = env.get(name) if isinstance(env, dict) else None
        if not isinstance(piece, dict):
            pieces[name] = None
            continue
        needed = not not_needed(piece)
        pieces[name] = {
            "needs": piece.get("needs"),
            "needed": needed,
            "exists": piece.get("exists") if needed and isinstance(piece.get("exists"), bool) else None,
            "resolution": piece.get("resolution") if isinstance(piece.get("resolution"), dict) else None,
        }
    return {"id": entry["id"], "type": entry.get("type"), "assigned_repo": entry.get("assigned_repo"),
            "recorded": isinstance(env, dict), "pieces": pieces, "preflight": preflight_names(entry)}


def check_graph(graph: list[dict], *, preflight_checks: set[str] | None = None,
                ) -> tuple[list[dict], list[tuple[str, str]], list[str]]:
    """(rows, findings as (feature id, message), warnings) for every entry that needs an
    environment. *preflight_checks* are the names `project/preflight.yml` declares; None
    skips that comparison (no state root at hand)."""
    ids = {e["id"] for e in graph}
    ancestors = _ancestors(graph)
    rows, findings, warnings = [], [], []
    for entry in graph:
        if not needs_environment(entry):
            continue
        fid, repo = entry["id"], entry.get("assigned_repo")
        head = f"{fid} ({repo})"
        rows.append(_row(entry))
        declared = entry.get(PREFLIGHT_FIELD)
        if declared is not None and not (isinstance(declared, list)
                                         and all(isinstance(n, str) and n for n in declared)):
            findings.append((fid, f"{head}: `{PREFLIGHT_FIELD}` must be a list of check names "
                                  f"declared in {PREFLIGHT_FILE}"))
        names = preflight_names(entry)
        if preflight_checks is not None:
            for name in names:
                if name not in preflight_checks:
                    findings.append((fid, f"{head}: preflight check `{name}` is not declared in "
                                          f"{PREFLIGHT_FILE}; its dispatch would stop as could "
                                          "not run. Declare the check or correct the name"))
        if entry.get(FIELD) is None:
            why = ("a `qa_execution` feature runs against a host"
                   if entry.get("type") == "qa_execution"
                   else f"it declares `{PREFLIGHT_FIELD}` checks, so it needs a host")
            findings.append((fid, f"{head}: no `{FIELD}` on the entry ({why}). Name the host, the "
                                  "auth (and what the assertions need from the identity "
                                  "provider) and the data setup, and say for each whether it "
                                  "exists today"))
            continue
        found = problems(entry, ids, ancestors.get(fid, set()))
        findings.extend((fid, f"{head}: {p}") for p in found)
        host = entry[FIELD].get("host") if isinstance(entry[FIELD], dict) else None
        if not found and not names and isinstance(host, dict) and not not_needed(host):
            warnings.append(f"{head}: needs a host and declares no `{PREFLIGHT_FIELD}` check, so "
                            "nothing confirms the host before it is dispatched "
                            f"({PREFLIGHT_FILE}, `specfuse pm preflight`)")
    return rows, findings, warnings


def _resolution_text(resolution) -> str:
    if not isinstance(resolution, dict):
        return "no resolution recorded"
    kind, note = resolution.get("kind"), str(resolution.get("note") or "").strip()
    if kind == BY_FEATURE:
        text = f"built by {resolution.get('feature')}"
    elif kind == SCOPED:
        text = "the plan is scoped to what exists"
    elif kind == MOVED:
        text = "the assertions that need it were moved"
    else:
        return "no resolution recorded"
    return text + (f" ({note})" if note else "")


def _piece_line(name: str, piece) -> str:
    if not isinstance(piece, dict) or not str(piece.get("needs") or "").strip():
        return f"  - {name}: not recorded."
    if not_needed(piece):
        return f"  - {name}: not needed."
    line = f"  - {name}: {str(piece['needs']).strip()}"
    idp = str(piece.get(IDP) or "").strip()
    if idp:
        line += f"; from the identity provider: {idp}"
    exists = piece.get("exists")
    if exists is True:
        line += " — exists today."
    elif exists is False:
        line += f" — does not exist today; {_resolution_text(piece.get('resolution'))}."
    else:
        line += " — not said whether it exists today."
    note = str(piece.get("note") or "").strip()
    return line + (f" {note}" if note else "")


def render_section(fm: dict) -> str:
    """The plan's "Environment" section, from the graph's `environment` and `preflight`."""
    graph = [e for e in (fm.get("feature_graph") or fm.get("task_graph") or [])
             if isinstance(e, dict) and e.get("id")]
    lines = [f"## {SECTION}", "",
             "What each QA-execution or live-host feature needs running, and whether it exists "
             "today (#224). A piece that does not exist names the feature that builds it, or how "
             "the plan was scoped or the assertions moved.", ""]
    needing = [e for e in graph if needs_environment(e)]
    for entry in needing:
        names = preflight_names(entry)
        checks = f"; preflight: {', '.join(names)}" if names else "; no preflight check"
        head = f"- **{entry['id']}** (`{entry.get('assigned_repo')}`, {entry.get('type')}{checks})"
        env = entry.get(FIELD)
        if not isinstance(env, dict):
            lines.append(f"{head}: no environment recorded.")
            continue
        lines.append(f"{head}:")
        lines.extend(_piece_line(name, env.get(name)) for name in PIECES)
    if not needing:
        lines.append("No feature in the graph needs a running host.")
    return "\n".join(lines) + "\n"
