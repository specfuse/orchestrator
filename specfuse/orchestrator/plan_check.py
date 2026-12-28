"""Check a QA test plan's structured steps against the OpenAPI spec (#227).

`qa-authoring` used to emit `test_plan_authored` for a plan nobody had checked could
run: a response envelope the schema does not have (`#/items` where it says `#/data`),
a status the operation never returns, a route that does not exist. This module is the
mechanical check behind `specfuse qa plan check` (`specfuse.orchestrator.qa`). For
every step that declares a `request` and an `expect` it checks that

- the route and method exist in the spec (`route`);
- each asserted status is one the operation declares (`status`);
- each asserted body path resolves in the response schema for that status (`path`);

and, for every test and step, that each precondition names a fixture or an earlier
step of the plan (`precondition`).

What it cannot read is reported as a `not-checked` warning: a test with no `steps`, a
step without a request, a path in a syntax it does not parse, a place where the schema
is open. A warning never fails the check and is never dropped. `docs/qa-plan-check.md`
is the contract for the output.

Only OpenAPI (3.x, and 2.0's `responses.<status>.schema` and `basePath`) is read. Paths
are JSONPath (`$.data[0].id`), jq (`.data[0].id`) or JSON Pointer (`#/data/0/id`); the
resolver below is deliberately small, and says so when an expression is beyond it.
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import yaml

METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
NOT_CHECKED = "not-checked"
_SPEC_SUFFIXES = (".yaml", ".yml", ".json")
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__"}
_OPENAPI_SNIFF = re.compile(r"""^\s*\{?\s*["']?(openapi|swagger)["']?\s*:""", re.MULTILINE)


class InputError(Exception):
    """The plan or the spec cannot be read at all (exit 2)."""


@dataclass(frozen=True)
class Item:
    """One finding or warning: the test, the step (None for the test itself), and why."""

    test_id: str | None
    step: str | None
    check: str
    reason: str


@dataclass
class Report:
    findings: list[Item] = field(default_factory=list)
    warnings: list[Item] = field(default_factory=list)
    tests: int = 0
    steps: int = 0
    steps_checked: int = 0


# --- loading -----------------------------------------------------------------------------


def load_plan(path: Path) -> dict:
    """The plan object: a `.md` file's YAML frontmatter, or a whole YAML/JSON file."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"cannot read the plan at {path}: {exc}") from exc
    if Path(path).suffix.lower() in (".md", ".markdown"):
        lines = text.splitlines()
        if not lines or lines[0].strip() != "---":
            raise InputError(f"{path} has no YAML frontmatter (it must start with a `---` line)")
        try:
            end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
        except StopIteration:
            raise InputError(f"{path}: the frontmatter is not closed by a `---` line") from None
        text = "\n".join(lines[1:end])
    try:
        plan = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise InputError(f"{path} does not parse: {exc}") from exc
    if not isinstance(plan, dict) or not isinstance(plan.get("tests"), list):
        raise InputError(f"{path} is not a test plan: no `tests` list")
    return plan


@dataclass
class Node:
    """A value inside a spec file, with the file it came from (relative `$ref`s need it)."""

    file: Path
    value: Any


class RefError(Exception):
    pass


class Specs:
    """The OpenAPI documents to check against, and every file their `$ref`s reach."""

    def __init__(self) -> None:
        self.roots: list[Path] = []
        self._docs: dict[Path, Any] = {}
        self._operations: list[tuple[Path, str, re.Pattern, int, dict, list[str]]] | None = None

    def document(self, path: Path) -> Any:
        path = path.resolve()
        if path not in self._docs:
            self._docs[path] = yaml.safe_load(path.read_text(encoding="utf-8"))
        return self._docs[path]

    def deref(self, node: Node, seen: set | None = None) -> Node:
        """Follow `$ref` until the value is not a reference."""
        seen = set() if seen is None else seen
        while isinstance(node.value, dict) and isinstance(node.value.get("$ref"), str):
            ref = node.value["$ref"]
            target, _, pointer = ref.partition("#")
            if re.match(r"^[a-z][a-z0-9+.-]*://", target, re.IGNORECASE):
                raise RefError(f"`$ref: {ref}` is remote and is not fetched")
            file = (node.file.parent / unquote(target)).resolve() if target else node.file
            key = (file, pointer)
            if key in seen:
                raise RefError(f"`$ref: {ref}` is circular")
            seen.add(key)
            try:
                value = self.document(file)
            except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
                raise RefError(f"`$ref: {ref}` does not resolve ({file.name} cannot be read)") from exc
            for part in pointer.split("/")[1:] if pointer else []:
                part = unquote(part).replace("~1", "/").replace("~0", "~")
                if isinstance(value, dict) and part in value:
                    value = value[part]
                elif isinstance(value, dict) and part.isdigit() and int(part) in value:
                    value = value[int(part)]  # YAML reads an unquoted `200:` key as an integer
                elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
                    value = value[int(part)]
                else:
                    raise RefError(f"`$ref: {ref}` does not resolve")
            node = Node(file, value)
        return node

    def operations(self) -> list[tuple[Path, str, re.Pattern, int, dict, list[str]]]:
        """(file, template, pattern, literal segments, path item, base paths) per route.

        `file` is the file the path item was read from, which is not the root when the
        item is a `$ref` (#243): relative `$ref`s inside it resolve from there."""
        if self._operations is None:
            out = []
            for root in self.roots:
                doc = self.document(root)
                bases = _base_paths(doc)
                for template, item in (doc.get("paths") or {}).items():
                    if not isinstance(template, str):
                        continue
                    try:
                        node = self.deref(Node(root, item))
                    except RefError:
                        continue
                    if not isinstance(node.value, dict):
                        continue
                    pattern, literal = _template_pattern(template)
                    out.append((node.file, template, pattern, literal, node.value, bases))
            self._operations = out
        return self._operations


def _is_openapi(doc: Any) -> bool:
    return isinstance(doc, dict) and ("openapi" in doc or "swagger" in doc) \
        and isinstance(doc.get("paths"), dict)


def load_specs(paths: list[Path | str]) -> Specs:
    """The OpenAPI documents named by `paths`: files, or roots searched for them."""
    specs = Specs()
    for given in paths:
        given = Path(given)
        if given.is_dir():
            candidates = sorted(
                p for p in given.rglob("*")
                if p.suffix.lower() in _SPEC_SUFFIXES and p.is_file()
                and not _SKIP_DIRS & set(p.relative_to(given).parts))
            sniff = True
        elif given.is_file():
            candidates, sniff = [given], False
        else:
            raise InputError(f"no spec at {given}")
        found = 0
        for path in candidates:
            if sniff:
                # A specs root holds schemas, examples and unrelated YAML: only a file whose
                # text has an `openapi:` / `swagger:` key is parsed, and one that has it must parse.
                try:
                    if not _OPENAPI_SNIFF.search(path.read_text(encoding="utf-8")):
                        continue
                except (OSError, UnicodeDecodeError):
                    continue
            try:
                doc = specs.document(path)
            except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
                raise InputError(f"the spec at {path} does not parse: {exc}") from exc
            if _is_openapi(doc):
                specs.roots.append(path)
                found += 1
        if not found:
            raise InputError(f"no OpenAPI document with `paths` at {given}")
    return specs


# --- (a) route and method -----------------------------------------------------------------


def _base_paths(doc: dict) -> list[str]:
    """Path prefixes a plan may put in front of a route: `servers[].url`, 2.0's `basePath`."""
    bases = []
    for server in doc.get("servers") or []:
        if isinstance(server, dict) and isinstance(server.get("url"), str):
            bases.append(urlsplit(server["url"]).path)
    if isinstance(doc.get("basePath"), str):
        bases.append(doc["basePath"])
    return [b.rstrip("/") for b in bases if b.strip("/")]


def _template_pattern(template: str) -> tuple[re.Pattern, int]:
    segments = [s for s in template.strip("/").split("/") if s]
    parts = [re.sub(r"\\\{[^/]*?\\\}", "[^/]+", re.escape(s)) for s in segments]
    literal = sum(1 for s in segments if "{" not in s)
    return re.compile("^/" + "/".join(parts) + "$"), literal


def _normalise_path(raw: str) -> str:
    path = urlsplit(raw).path if "://" in raw else raw.split("?", 1)[0].split("#", 1)[0]
    path = "/" + path.strip().strip("/")
    return path


def find_operation(specs: Specs, method: str, raw_path: str) -> tuple[Node | None, str, str | None]:
    """(operation, the route as the spec spells it, why not) for one request."""
    path = _normalise_path(raw_path)
    method = method.lower()
    matches = []
    for file, template, pattern, literal, item, bases in specs.operations():
        candidates = [path] + [path[len(b):] or "/" for b in bases
                               if path == b or path.startswith(b + "/")]
        if any(pattern.match(c) for c in candidates):
            matches.append((literal, file, template, item))
    if not matches:
        templates = sorted({t for _f, t, *_ in specs.operations()})
        near = difflib.get_close_matches(path, templates, n=3, cutoff=0.5)
        hint = f" (closest: {', '.join(near)})" if near else ""
        return None, path, f"no route `{path}` in the spec{hint}"
    best = max(m[0] for m in matches)
    matches = [m for m in matches if m[0] == best]  # a literal route wins over a templated one
    for _literal, file, template, item in matches:
        if isinstance(item.get(method), dict):
            # An operation may itself be a `$ref` into another file (#243); a `$ref` that
            # does not resolve raises RefError, for the caller to report as not checked.
            operation = specs.deref(Node(file, item[method]))
            if isinstance(operation.value, dict):
                return operation, template, None
    _literal, _file, template, item = matches[0]
    declared = ", ".join(sorted(m.upper() for m in METHODS if m in item)) or "no methods"
    return None, template, f"`{template}` does not declare {method.upper()} (declares {declared})"


# --- (b) status codes ----------------------------------------------------------------------


def _statuses(raw: Any) -> list[str] | None:
    """`expect.status` as a list of `"200"`-style codes, or None when it is not one."""
    values = raw if isinstance(raw, list) else [raw]
    out = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            return None
        text = str(value).strip()
        if not re.fullmatch(r"[1-5]\d\d", text):
            return None
        out.append(text)
    return out or None


def match_status(responses: dict, status: str) -> tuple[Any, str | None]:
    """(the response declared for `status`, the key it was declared under)."""
    by_key = {str(k).strip().upper(): v for k, v in responses.items()}
    for key in (status, status[0] + "XX", "DEFAULT"):
        if key in by_key:
            return by_key[key], key.lower() if key == "DEFAULT" else key
    return None, None


# --- (c) paths -------------------------------------------------------------------------------


class Uninterpretable(Exception):
    """The expression is in a syntax the resolver does not read."""


_COMPARISON = re.compile(r"^(==|!=|>=|<=|>|<)\s*(.*)$", re.DOTALL)
_JQ_TERMINALS = {"length", "type", "keys", "not", "tostring", "tonumber"}
_NAME = {"jsonpath": re.compile(r"[A-Za-z_][\w-]*"), "jq": re.compile(r"[A-Za-z_]\w*")}


def _after_comparison(rest: str) -> str | None:
    """None when `rest` compares with a literal; else the text nothing here interprets."""
    m = _COMPARISON.match(rest)
    if not m:
        return rest
    operand = m.group(2).strip()
    if not operand or operand[0] in ".$@" or re.search(r"\s(and|or)\s|\|", operand):
        return rest
    return None


def parse_path(expr: str) -> tuple[list[tuple], str | None]:
    """(tokens, the trailing text that was not interpreted) for a path expression.

    A token is `("key", name)`, `("index", n)`, `("each",)` or, for JSON Pointer where a
    numeric segment is an index or a key depending on the schema, `("seg", text)`.
    """
    s = expr.strip()
    if s == "#" or s.startswith("#/") or s.startswith("/"):
        pointer = s[1:] if s.startswith("#") else s
        return [("seg", unquote(p).replace("~1", "/").replace("~0", "~"))
                for p in pointer.split("/")[1:]], None
    if s.startswith("$"):
        dialect, s = "jsonpath", s[1:]
    elif s.startswith("."):
        dialect = "jq"
    else:
        raise Uninterpretable("not a JSONPath (`$.a`), jq (`.a`) or JSON Pointer (`#/a`) path")

    tokens: list[tuple] = []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c == ".":
            if s.startswith("..", i):
                raise Uninterpretable("recursive descent (`..`) is not interpreted")
            i += 1
            if i >= n or s[i] in " \t|":
                continue  # jq identity: `.` alone, or `. | ...`
            if s[i] == "[":
                continue
            if s[i] == "*" and dialect == "jsonpath":
                tokens.append(("each",))
                i += 1
                continue
            if s[i] == '"':
                end = s.find('"', i + 1)
                if end < 0:
                    raise Uninterpretable("unterminated string")
                tokens.append(("key", s[i + 1:end]))
                i = end + 1
                continue
            m = _NAME[dialect].match(s, i)
            if not m:
                raise Uninterpretable(f"unexpected `{s[i]}` after `.`")
            tokens.append(("key", m.group()))
            i = m.end()
        elif c == "[":
            end = s.find("]", i)
            if end < 0:
                raise Uninterpretable("unterminated `[`")
            inner = s[i + 1:end].strip()
            if inner.startswith("?"):
                raise Uninterpretable("filter expressions (`[?(...)]`) are not interpreted")
            if inner in ("", "*"):
                tokens.append(("each",))
            elif re.fullmatch(r"-?\d+", inner):
                tokens.append(("index", int(inner)))
            elif re.fullmatch(r"-?\d*\s*:\s*-?\d*(\s*:\s*-?\d*)?", inner):
                if dialect == "jsonpath":
                    tokens.append(("each",))  # a JSONPath slice selects elements; jq's stays an array
            elif len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in "'\"":
                tokens.append(("key", inner[1:-1]))
            else:
                raise Uninterpretable(f"`[{inner}]` is not interpreted")
            i = end + 1
        elif c == "?" and dialect == "jq":
            i += 1
        elif c in " \t":
            rest = s[i:].strip()
            if not rest:
                break
            if rest.startswith("|") and dialect == "jq":
                stage = rest[1:].strip()
                if stage.startswith(".") and not stage.startswith(".."):
                    i = n - len(stage)
                    continue
                word = re.match(r"[a-z_]+", stage)
                if word and word.group() in _JQ_TERMINALS:
                    after = stage[word.end():].strip()
                    return tokens, (_after_comparison(after) if after else None)
                return tokens, stage
            return tokens, _after_comparison(rest)
        else:
            raise Uninterpretable(f"unexpected `{c}`")
    return tokens, None


def render(tokens: list[tuple]) -> str:
    out = "$"
    for token in tokens:
        if token[0] == "each":
            out += "[*]"
        elif token[0] == "index" or (token[0] == "seg" and re.fullmatch(r"-?\d+", token[1])):
            out += f"[{token[1]}]"
        elif re.fullmatch(r"[A-Za-z_][\w-]*", token[1]):
            out += f".{token[1]}"
        else:
            out += f"[{json.dumps(token[1])}]"
    return out


@dataclass
class Outcome:
    """How far a path got in a schema. `status` is `ok`, `open` (the schema does not say)
    or `fail`; `depth` is the number of tokens resolved before it stopped."""

    status: str
    depth: int = 0
    message: str = ""
    declared: frozenset = frozenset()


_TYPE_KEYS = ("properties", "patternProperties", "additionalProperties", "items", "prefixItems",
              "type", "enum", "const")
_COMPOSITIONS = ("allOf", "oneOf", "anyOf")


def _combine(outcomes: list[Outcome]) -> Outcome:
    """One outcome for several branches (`allOf` parts, `oneOf` variants): the path
    resolves when any branch has it, is open when any branch cannot say, and otherwise
    fails where the branch that got furthest did."""
    for status in ("ok", "open"):
        hit = [o for o in outcomes if o.status == status]
        if hit:
            return hit[0]
    deepest = max(o.depth for o in outcomes)
    fails = [o for o in outcomes if o.depth == deepest]
    missing = [o for o in fails if o.declared]
    if missing:
        return Outcome("fail", deepest, missing[0].message,
                       frozenset().union(*(o.declared for o in missing)))
    return fails[0]


def resolve_path(specs: Specs, node: Node, tokens: list[tuple], depth: int = 0,
                 seen: set | None = None) -> Outcome:
    """Whether `tokens[depth:]` exists in the schema at `node`."""
    # A copy per branch: two `oneOf` variants may both reach the same schema, and only a
    # reference met twice on one chain, with no token consumed in between, is a cycle.
    seen = set(seen or ())
    try:
        node = specs.deref(node, seen)
    except RefError as exc:
        return Outcome("open", depth, str(exc))
    if depth == len(tokens):
        return Outcome("ok", depth)
    schema = node.value
    if schema is False:
        return Outcome("fail", depth, "the schema allows nothing here")
    if not isinstance(schema, dict):
        return Outcome("open", depth, "the schema does not constrain this")

    outcomes = [resolve_path(specs, Node(node.file, member), tokens, depth, seen)
                for key in _COMPOSITIONS if isinstance(schema.get(key), list)
                for member in schema[key]]

    def descend(child: Any) -> Outcome:
        return resolve_path(specs, Node(node.file, child), tokens, depth + 1)

    kind, value = tokens[depth][0], tokens[depth][-1]
    types = schema.get("type")
    types = set(types if isinstance(types, list) else [types]) - {None, "null"}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else None
    patterns = schema.get("patternProperties") \
        if isinstance(schema.get("patternProperties"), dict) else None
    additional = schema.get("additionalProperties")
    arrayish = "array" in types or "items" in schema or "prefixItems" in schema
    objectish = "object" in types or props is not None or patterns is not None \
        or isinstance(additional, dict)
    primitive = sorted(types - {"array", "object"})

    if kind == "seg":
        kind = "index" if arrayish and not objectish and re.fullmatch(r"-|\d+", value) else "key"
        value = int(value) if kind == "index" and value != "-" else value

    own: Outcome | None
    if not any(k in schema for k in _TYPE_KEYS):
        # Nothing of its own to say: the compositions decide, or the schema is open.
        own = None if outcomes else Outcome("open", depth, "the schema does not constrain this")
    elif kind == "key":
        key = str(value)
        pattern_hit = next((v for p, v in (patterns or {}).items() if re.search(p, key)), None)
        if props is not None and key in props:
            own = descend(props[key])
        elif pattern_hit is not None:
            own = descend(pattern_hit)
        elif isinstance(additional, dict):
            own = descend(additional)
        elif additional is True:
            own = Outcome("open", depth, f"`{key}` is not declared and `additionalProperties: true` "
                                         "allows any property")
        elif objectish:
            own = Outcome("fail", depth, f"no property `{key}`", frozenset(props or {}))
        elif arrayish:
            own = Outcome("fail", depth, f"it is an array, so `{key}` needs an index first "
                                         "(`[0]`, `[*]` or jq `[]`)")
        elif primitive:
            own = Outcome("fail", depth, f"it is {_a(primitive[0])}, which has no property `{key}`")
        else:
            own = Outcome("open", depth, "the schema does not constrain this")
    else:  # index / each
        items = schema.get("items")
        prefix = schema.get("prefixItems")
        if arrayish:
            if kind == "index" and isinstance(prefix, list) and isinstance(value, int) \
                    and 0 <= value < len(prefix):
                own = descend(prefix[value])
            elif "items" in schema:
                own = descend(items)
            else:
                own = Outcome("open", depth, "the array's `items` are not declared")
        elif objectish:
            own = Outcome("fail", depth, "it is an object, not an array") if kind == "index" \
                else Outcome("open", depth, "iterating an object's values is not interpreted")
        elif primitive:
            own = Outcome("fail", depth, f"it is {_a(primitive[0])}, not an array")
        else:
            own = Outcome("open", depth, "the schema does not constrain this")

    if own is not None:
        outcomes.append(own)
    return _combine(outcomes)


def _a(type_name: str) -> str:
    return ("an " if type_name[0] in "aeiou" else "a ") + type_name


def response_schema(specs: Specs, operation: Node, response: Any) -> tuple[str, Any]:
    """(`schema`, Node) | (`no-body`, None) | (`not-json`, media type) | (`open`, why)."""
    try:
        node = specs.deref(Node(operation.file, response))
    except RefError as exc:
        return "open", str(exc)
    value = node.value if isinstance(node.value, dict) else {}
    content = value.get("content")
    if isinstance(content, dict) and content:
        media = next((m for m in content if "json" in str(m).lower()), None)
        if media is None:
            return "not-json", ", ".join(map(str, content))
        entry = content[media]
        if isinstance(entry, dict) and "schema" in entry:
            return "schema", Node(node.file, entry["schema"])
        return "open", f"the `{media}` response declares no schema"
    if "schema" in value:  # OpenAPI 2.0
        return "schema", Node(node.file, value["schema"])
    return "no-body", None


# --- the plan ----------------------------------------------------------------------------------


def _label(index: int, step: Any) -> str:
    if isinstance(step, dict) and isinstance(step.get("id"), str) and step["id"]:
        return step["id"]
    return f"steps[{index}]"


def check_plan(plan: dict, specs: Specs) -> Report:
    report = Report()
    tests = [t if isinstance(t, dict) else {} for t in plan["tests"]]
    report.tests = len(tests)

    def finding(test_id, step, check, reason):
        report.findings.append(Item(test_id, step, check, reason))

    def warning(test_id, step, reason):
        report.warnings.append(Item(test_id, step, NOT_CHECKED, reason))

    # Names a precondition may use: fixtures, and steps by the order they run in.
    fixtures: set[str] = set()
    raw_fixtures = plan.get("fixtures")
    for i, fixture in enumerate(raw_fixtures if isinstance(raw_fixtures, list) else []):
        name = fixture.get("id") if isinstance(fixture, dict) else None
        if not isinstance(name, str) or not name:
            continue
        if name in fixtures:
            finding(None, f"fixtures[{i}]", "plan", f"fixture id `{name}` is declared twice")
        fixtures.add(name)
    step_at: dict[str, tuple[int, int]] = {}
    for ti, test in enumerate(tests):
        test_id = test.get("test_id") or f"tests[{ti}]"
        steps = test.get("steps")
        for si, step in enumerate(steps if isinstance(steps, list) else []):
            name = step.get("id") if isinstance(step, dict) else None
            if not isinstance(name, str) or not name:
                continue
            if name in fixtures:
                finding(test_id, name, "plan", f"step id `{name}` is also a fixture id; a "
                                               "precondition naming it is ambiguous")
            elif name in step_at:
                finding(test_id, name, "plan", f"step id `{name}` is declared twice in the plan")
            else:
                step_at[name] = (ti, si)

    def check_preconditions(holder: dict, test_id: str, label: str | None, ti: int, si: int | None):
        """`si` is None for a test's own preconditions: only earlier tests' steps count."""
        raw = holder.get("preconditions")
        if raw is None:
            return
        if not isinstance(raw, list) or not all(isinstance(p, str) for p in raw):
            warning(test_id, label, "`preconditions` is not a list of names")
            return
        for name in raw:
            if name in fixtures:
                continue
            if name not in step_at:
                known = ", ".join(sorted(fixtures | set(step_at))) or "none"
                finding(test_id, label, "precondition",
                        f"precondition `{name}` names no fixture or step in the plan "
                        f"(declared: {known})")
                continue
            at = step_at[name]
            if at >= (ti, -1 if si is None else si):
                finding(test_id, label, "precondition",
                        f"precondition `{name}` names a step that runs later, not before this "
                        f"{'test' if si is None else 'step'}")

    for ti, test in enumerate(tests):
        test_id = test.get("test_id") or f"tests[{ti}]"
        check_preconditions(test, test_id, None, ti, None)
        steps = test.get("steps")
        if not isinstance(steps, list) or not steps:
            warning(test_id, None, "the test has no structured `steps`: its `commands` and "
                                   "`expected` are prose")
            continue
        for si, step in enumerate(steps):
            report.steps += 1
            label = _label(si, step)
            if not isinstance(step, dict):
                warning(test_id, label, "the step is not a mapping")
                continue
            check_preconditions(step, test_id, label, ti, si)
            _check_step(specs, step, test_id, label, report, finding, warning)
    return report


def _check_step(specs, step, test_id, label, report, finding, warning) -> None:
    request = step.get("request")
    if not isinstance(request, dict) or not isinstance(request.get("method"), str) \
            or not isinstance(request.get("path"), str) or not request["path"].strip():
        warning(test_id, label, "the step has no `request` with a `method` and a `path`")
        return
    report.steps_checked += 1
    method = request["method"].strip().upper()
    try:
        operation, route, problem = find_operation(specs, method, request["path"])
    except RefError as exc:
        warning(test_id, label, f"{method} {request['path']}: the operation's {exc}, "
                                "so the status and the body paths were not checked")
        return
    if operation is None:
        finding(test_id, label, "route", f"{method} {request['path']}: {problem}")
        return
    name = f"{method} {route}"

    expect = step.get("expect")
    statuses = _statuses(expect.get("status")) if isinstance(expect, dict) else None
    if statuses is None:
        warning(test_id, label, f"{name}: `expect.status` is missing or is not a status code, "
                                "so the status and the body paths were not checked")
        return
    body = expect.get("body", [])
    if not isinstance(body, list) or not all(isinstance(p, str) for p in body):
        warning(test_id, label, f"{name}: `expect.body` is not a list of path strings")
        body = []

    responses = operation.value.get("responses")
    responses = responses if isinstance(responses, dict) else {}
    declared = ", ".join(sorted(str(k) for k in responses)) or "none"
    matched: list[tuple[str, Any]] = []
    for status in statuses:
        response, key = match_status(responses, status)
        if key is None:
            finding(test_id, label, "status",
                    f"{name} does not declare status {status} (declares {declared})")
            continue
        if key == "default":
            warning(test_id, label, f"{name}: status {status} is covered only by the `default` "
                                    "response, so the spec does not say the operation returns it")
        matched.append((status, response))

    for expr in body:
        try:
            tokens, remainder = parse_path(expr)
        except Uninterpretable as exc:
            warning(test_id, label, f"`{expr}`: {exc}")
            continue
        failed = False
        for status, response in matched:
            kind, detail = response_schema(specs, operation, response)
            where = f"the {status} response of {name}"
            if kind == "no-body":
                finding(test_id, label, "path", f"`{expr}`: {where} declares no body")
                failed = True
            elif kind == "not-json":
                warning(test_id, label, f"`{expr}`: {where} is {detail}, not JSON")
            elif kind == "open":
                warning(test_id, label, f"`{expr}`: {where}: {detail}")
            else:
                outcome = resolve_path(specs, detail, tokens)
                if outcome.status == "ok":
                    continue
                at = render(tokens[:outcome.depth])
                message = outcome.message
                if outcome.declared:
                    message += f" (declared: {', '.join(sorted(outcome.declared))})"
                if outcome.status == "fail":
                    finding(test_id, label, "path",
                            f"`{expr}` does not resolve in {where}: at `{at}`, {message}")
                    failed = True
                else:
                    warning(test_id, label, f"`{expr}`: at `{at}` in {where}, {message}")
        if remainder and not failed and matched:
            warning(test_id, label, f"`{expr}`: checked `{render(tokens)}`; `{remainder}` is not "
                                    "interpreted")
