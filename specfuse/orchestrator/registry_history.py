# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""The registry's root `history` block: what already happened that must outlive `next_step`.

`next_step` is removed when an initiative reaches `done` or `abandoned`. The human's recorded
answers (`needs_human_answered`, #212) and the external blockers that cleared
(`blocked_by_cleared`, #206) are kept in `history` instead, so a reference a loop field quotes,
`<INIT>#needs_human/<id>`, still resolves after the initiative closes. Registries written by
0.15.0 kept both lists under `next_step`: readers merge the two places, and the next write
moves them.

The human's standing authorizations (`standing_authorizations`, #212) live here too, and only
here: `specfuse pm answer standing` records one verbatim, `specfuse pm answer revoke` marks it
revoked (the record is kept), and a re-arm cites it as `<INIT>#standing/<id>`.
"""

from __future__ import annotations

import json

KEYS = ("blocked_by_cleared", "needs_human_answered", "standing_authorizations")


def _history_key(item: object) -> str:
    """Identity of a history entry: an answered item by its `id`, a cleared blocker by its
    ref, condition and clearing time; anything else by its content."""
    if isinstance(item, dict) and item.get("id"):
        return f"id:{item['id']}"
    if isinstance(item, dict) and item.get("ref"):
        return f"ref:{item['ref']}|{item.get('until')}|{item.get('cleared_at')}"
    return json.dumps(item, sort_keys=True, default=str)


def _dedupe(items: list) -> list:
    out, seen = [], set()
    for item in items:
        key = _history_key(item)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def lift(frontmatter: dict, new_step: dict | None) -> dict:
    """The root `history` block after a next_step rewrite: what it already held, then the
    history lists of the registry's current next_step, then those of *new_step*, without
    duplicates. Nothing is dropped, so removing next_step at close keeps the human's answers."""
    old_history = frontmatter.get("history") if isinstance(frontmatter.get("history"), dict) else {}
    old_step = frontmatter.get("next_step") if isinstance(frontmatter.get("next_step"), dict) else {}
    out: dict = {}
    for key in KEYS:
        merged = _dedupe(list(old_history.get(key) or []) + list(old_step.get(key) or [])
                         + list((new_step or {}).get(key) or []))
        if merged:
            out[key] = merged
    return out


def view(frontmatter: dict) -> dict:
    """The registry's next_step (empty when there is none) with the root `history` lists merged
    in, for readers that look an answer or a cleared blocker up wherever it is kept."""
    step = dict(frontmatter.get("next_step") or {}) if isinstance(frontmatter.get("next_step"), dict) else {}
    lifted = lift(frontmatter, None)
    step.update(lifted)
    return step
