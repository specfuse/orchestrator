#
# Copyright 2026 Specfuse contributors.
#
"""`project/autonomy.yml`: the transitions the operator lets the orchestrator take alone (#248).

Some transitions belong to the human by default because nothing else could take them, not
because each one needs judgment. This file is where the operator hands such a transition to
the orchestrator, project-wide or for one initiative. Seeded by `specfuse pm init` / `upgrade`
from `shared/templates/autonomy.yml` with every dial at its human default; yours once written.

    qa_execution_close: human          # or auto-on-pass (#254)
    gate_arm: review                   # or auto-on-plan (#251)
    initiatives:
      INIT-2026-0040: {qa_execution_close: auto-on-pass}

| Dial | Values | Default |
|---|---|---|
| `qa_execution_close` | `human`: the human moves a reviewed `qa_execution` task to `done`. `auto-on-pass`: the poller does, when its latest run passed and no regression is open (`qa_close.py`). | `human` |
| `gate_arm` | `review`: a gate stops for the human to review it and arm the next (`specfuse runner --approve`). `auto-on-plan`: the runner arms it when the gate ran on plan and the loop's arm predicate passes (`runner.auto_arm`). | `review` |

No file, an unknown dial or an unknown value means the default; a problem is reported, never
an error, so a malformed file can only keep the human on the path.
"""

from __future__ import annotations

from pathlib import Path

import yaml

AUTONOMY_FILE = Path("project") / "autonomy.yml"

DIALS: dict[str, tuple[str, ...]] = {
    # The first value is the default.
    "qa_execution_close": ("human", "auto-on-pass"),
    "gate_arm": ("review", "auto-on-plan"),
}


def load_config(state_root: Path) -> tuple[dict, list[str]]:
    """`({"default": {dial: value}, "initiatives": {INIT: {dial: value}}}, problems)`."""
    config: dict = {"default": {}, "initiatives": {}}
    path = state_root / AUTONOMY_FILE
    if not path.is_file():
        return config, []
    where = AUTONOMY_FILE.as_posix()
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        return config, [f"{where} cannot be read ({exc}); every dial is at its default"]
    if not isinstance(doc, dict):
        return config, [f"{where} is not a mapping; every dial is at its default"]
    problems: list[str] = []

    def block(values: dict, label: str) -> dict:
        out = {}
        for dial, value in values.items():
            if dial not in DIALS:
                problems.append(f"{where}: `{label}{dial}` is not a dial "
                                f"(known: {', '.join(DIALS)}); ignored")
            elif value not in DIALS[dial]:
                problems.append(f"{where}: `{label}{dial}` must be one of "
                                f"{', '.join(DIALS[dial])} (got {value!r}); ignored")
            else:
                out[dial] = value
        return out

    config["default"] = block({k: v for k, v in doc.items() if k != "initiatives"}, "")
    per = doc.get("initiatives") or {}
    if not isinstance(per, dict):
        problems.append(f"{where}: `initiatives` must be a mapping; ignored")
        per = {}
    for initiative, values in per.items():
        if not isinstance(values, dict):
            problems.append(f"{where}: `initiatives.{initiative}` must be a mapping; ignored")
            continue
        config["initiatives"][str(initiative)] = block(values, f"initiatives.{initiative}.")
    return config, problems


def setting(state_root: Path, initiative: str, dial: str, config: dict | None = None) -> str:
    """The value of *dial* for *initiative*: its own, else the project's, else the default."""
    if config is None:
        config, _problems = load_config(state_root)
    return (config["initiatives"].get(initiative, {}).get(dial)
            or config["default"].get(dial) or DIALS[dial][0])
