"""Org chart data model and JSON/CSV loaders.

Two input shapes are accepted:

- Flat records (CSV rows, or a JSON list): ``name`` is required; ``id``,
  ``title``, ``department``, ``manager``, ``color``, ``assistant`` and
  ``dotted`` are optional. ``manager`` (alias ``manager_id``) references
  another record's ``id``; ``id`` defaults to ``name``. A record with an empty
  ``manager`` is a root.
- Nested JSON: an object (or list of objects) with the same fields except
  ``manager``, plus an optional ``children`` (alias ``reports``) list of the
  same shape.

Field names are case-insensitive; spaces and hyphens read as underscores, so
``Manager ID`` is ``manager_id``. A *columns* mapping renames further input
fields, e.g. ``{"Reports To": "manager"}``. ``assistant`` (true/false) draws a person
beside the manager's connector instead of in the reports row; assistants
cannot have reports. ``dotted`` lists ids of secondary managers, as a JSON
list or a ``;``-separated string. Text is stripped of control characters and
runs of whitespace become one space.
"""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "DEFAULT_ENCODING",
    "FIELDS",
    "OrgChartError",
    "Person",
    "from_records",
    "from_tree",
    "load",
    "loads",
]

# utf-8-sig also strips the byte order mark that spreadsheet exports prepend.
DEFAULT_ENCODING = "utf-8-sig"
_HEX_COLOR = re.compile(r"#(?:[0-9a-fA-F]{3}){1,2}")
_TRUE = {"true", "yes", "y", "1", "x"}
_FALSE = {"", "false", "no", "n", "0"}
_ALIASES = {"manager_id": "manager", "reports": "children"}
FIELDS = (
    "id",
    "name",
    "title",
    "department",
    "manager",
    "color",
    "assistant",
    "dotted",
    "children",
)


class OrgChartError(ValueError):
    """Raised for invalid org chart input."""


@dataclass
class Person:
    """One box in the chart."""

    id: str
    name: str
    title: str = ""
    color: str | None = None
    department: str = ""
    reports: list[Person] = field(default_factory=list)
    assistants: list[Person] = field(default_factory=list)
    dotted: list[str] = field(default_factory=list)

    def walk(self) -> Iterator[Person]:
        """Yield this person and everyone below in pre-order, assistants first."""
        stack = [self]
        while stack:  # iterative: input depth must not hit the recursion limit
            p = stack.pop()
            yield p
            stack.extend(reversed([*p.assistants, *p.reports]))


def _norm(name: Any) -> str:
    return "_".join(str(name).strip().lower().replace("-", " ").split())


class _Fields:
    """Resolve input field names, applying built-in aliases and a user column mapping."""

    def __init__(self, columns: Mapping[str, str] | None) -> None:
        self.aliases = dict(_ALIASES)
        self.mapped: set[str] = set()
        self.seen: set[str] = set()
        for src, dst in (columns or {}).items():
            target = _ALIASES.get(_norm(dst), _norm(dst))
            if target not in FIELDS:
                raise OrgChartError(
                    f"column mapping: unknown field {dst!r}; expected one of {', '.join(FIELDS)}"
                )
            self.aliases[_norm(src)] = target
            self.mapped.add(_norm(src))

    def key(self, name: Any) -> str:
        norm = _norm(name)
        self.seen.add(norm)
        return self.aliases.get(norm, norm)

    def check(self) -> None:
        """Reject mapped names that never occurred: most likely a misspelling."""
        missing = sorted(self.mapped - self.seen)
        if missing:
            raise OrgChartError(
                f"column mapping: {', '.join(map(repr, missing))} not found in the input"
            )


def _text(value: Any, where: str, key: str) -> str:
    if value is None:
        return ""
    if isinstance(value, (bool, Mapping, list)):
        raise OrgChartError(f"{where}: {key!r} must be text, got {type(value).__name__}")
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # a JSON id 1.0 matches a manager 1
    # Control characters are invalid in XML 1.0 and invisible elsewhere.
    kept = (
        c
        for c in str(value)
        if c.isspace() or (unicodedata.category(c) not in ("Cc", "Cs") and c not in "\ufffe\uffff")
    )
    return " ".join("".join(kept).split())


def _normalise(raw: Any, where: str, fields: _Fields) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise OrgChartError(f"{where}: expected an object, got {type(raw).__name__}")
    rec: dict[str, Any] = {}
    for k, v in raw.items():
        key = fields.key(k)
        if key in rec:
            raise OrgChartError(f"{where}: duplicate field {key!r}")
        rec[key] = v
    return rec


def _parse(rec: dict[str, Any], where: str, default_id: str | None = None) -> tuple[Person, bool]:
    """Return the person and its assistant flag."""

    def get(key: str) -> str:
        return _text(rec.get(key), where, key)

    name = get("name")
    if not name:
        raise OrgChartError(f"{where}: missing 'name'")
    color = get("color") or None
    if color and not _HEX_COLOR.fullmatch(color):
        raise OrgChartError(f"{where}: color must be #rgb or #rrggbb, got {color!r}")
    raw_flag = rec.get("assistant")
    if isinstance(raw_flag, bool):
        assistant = raw_flag
    else:
        flag = get("assistant").lower()
        if flag not in _TRUE | _FALSE:
            raise OrgChartError(f"{where}: assistant must be true or false, got {flag!r}")
        assistant = flag in _TRUE
    dotted = rec.get("dotted") or []
    items = dotted if isinstance(dotted, list) else get("dotted").split(";")
    person = Person(get("id") or default_id or name, name, get("title"), color, get("department"))
    person.dotted = [d for d in (_text(i, where, "dotted") for i in items) if d]
    return person, assistant


def _attach(manager: Person, person: Person, assistant: bool) -> None:
    (manager.assistants if assistant else manager.reports).append(person)


def _finish(roots: list[Person]) -> list[Person]:
    """Check ids are unique, assistants are leaves, and dotted ids exist."""
    people: dict[str, Person] = {}
    for p in (q for r in roots for q in r.walk()):
        if p.id in people:
            raise OrgChartError(f"duplicate id {p.id!r}")
        people[p.id] = p
        if any(a.reports or a.assistants for a in p.assistants):
            raise OrgChartError(f"{p.id!r}: an assistant cannot have reports")
    for p in people.values():
        for d in p.dotted:
            if d not in people:
                raise OrgChartError(f"{p.id!r}: unknown dotted-line manager {d!r}")
            if d == p.id:
                raise OrgChartError(f"{p.id!r}: dotted-line manager is itself")
    return roots


def _from_entries(entries: Iterable[tuple[Any, str]], fields: _Fields) -> list[Person]:
    people: dict[str, tuple[Person, bool, str]] = {}
    for raw, where in entries:
        rec = _normalise(raw, where, fields)
        person, assistant = _parse(rec, where)
        if person.id in people:
            raise OrgChartError(f"{where}: duplicate id {person.id!r}")
        people[person.id] = (person, assistant, _text(rec.get("manager"), where, "manager"))

    roots = []
    for pid, (person, assistant, mid) in people.items():
        if not mid:
            if assistant:
                raise OrgChartError(f"{pid!r}: an assistant needs a manager")
            roots.append(person)
        elif mid not in people:
            raise OrgChartError(f"{pid!r}: unknown manager {mid!r}")
        else:
            _attach(people[mid][0], person, assistant)

    reached = {id(p) for r in roots for p in r.walk()}
    if len(reached) != len(people):
        # Anyone unreached has a manager chain that ends in a loop; name the loop.
        pid = next(k for k, (p, _, _) in people.items() if id(p) not in reached)
        chain: list[str] = []
        while pid not in chain:
            chain.append(pid)
            pid = people[pid][2]
        raise OrgChartError("reporting cycle: " + " -> ".join([*chain[chain.index(pid) :], pid]))
    return _finish(roots)


def from_records(
    records: Iterable[Mapping[str, Any]], columns: Mapping[str, str] | None = None
) -> list[Person]:
    """Build the forest from flat records; return the roots in input order.

    *columns* maps input field names to orgchart fields, e.g.
    ``{"Reports To": "manager"}``; names match as in the input.
    """
    fields = _Fields(columns)
    roots = _from_entries(((r, f"record {i}") for i, r in enumerate(records, 1)), fields)
    fields.check()
    return roots


def from_tree(
    data: Mapping[str, Any] | list[Any], columns: Mapping[str, str] | None = None
) -> list[Person]:
    """Build the forest from nested ``children`` objects; ids default to tree paths.

    *columns* is as for :func:`from_records`.
    """
    fields = _Fields(columns)
    roots = _from_tree(data, fields)
    fields.check()
    return roots


def _from_tree(data: Mapping[str, Any] | list[Any], fields: _Fields) -> list[Person]:
    nodes = data if isinstance(data, list) else [data]
    roots: list[Person] = []
    stack: list[tuple[Any, str, Person | None]] = [
        (n, str(i), None) for i, n in reversed(list(enumerate(nodes)))
    ]
    while stack:  # iterative: input depth must not hit the recursion limit
        node, path, manager = stack.pop()
        rec = _normalise(node, path, fields)
        if _text(rec.get("manager"), path, "manager"):
            raise OrgChartError(f"{path}: nested entries take their manager from nesting")
        person, assistant = _parse(rec, path, default_id=path)
        if manager is not None:
            _attach(manager, person, assistant)
        elif assistant:
            raise OrgChartError(f"{person.id!r}: an assistant needs a manager")
        else:
            roots.append(person)
        children = rec.get("children") or []
        if not isinstance(children, list):
            raise OrgChartError(f"{path}: 'children' must be a list")
        stack += [(c, f"{path}.{j}", person) for j, c in reversed(list(enumerate(children)))]
    return _finish(roots)


def _csv_entries(text: str, fields: _Fields) -> list[tuple[dict[str, str], str]]:
    """Return (record, "line N") pairs; blank rows are skipped."""
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader, None)
        if header is None:
            return []
        cols = [fields.key(h) for h in header]
        dups = sorted({c for c in cols if c and cols.count(c) > 1})
        if dups:
            raise OrgChartError(f"duplicate column(s): {', '.join(dups)}")
        if "name" not in cols:
            raise OrgChartError("missing required column 'name'")
        entries = []
        line = reader.line_num + 1
        for row in reader:
            where, line = f"line {line}", reader.line_num + 1  # a quoted cell can span lines
            if not any(cell.strip() for cell in row):
                continue
            if any(cell.strip() for cell in row[len(cols) :]):
                raise OrgChartError(f"{where}: more values than header columns")
            entries.append(({c: v for c, v in zip(cols, row) if c}, where))
        return entries
    except csv.Error as e:
        raise OrgChartError(f"line {reader.line_num}: {e}") from e


def _is_nested(data: Any, fields: _Fields) -> bool:
    items = data if isinstance(data, list) else [data]
    return any(
        isinstance(n, Mapping) and any(fields.key(k) == "children" for k in n) for n in items
    )


def _decode(raw: bytes, encoding: str) -> str:
    try:
        return raw.decode(encoding)
    except LookupError as e:
        raise OrgChartError(f"unknown encoding {encoding!r}") from e
    except UnicodeDecodeError as e:
        label = "UTF-8" if encoding == DEFAULT_ENCODING else encoding
        raise OrgChartError(
            f"not valid {label} text ({e.reason} at byte {e.start}); "
            "specify the file's encoding, e.g. cp1252"
        ) from e


def loads(
    text: str | bytes,
    fmt: str,
    encoding: str = DEFAULT_ENCODING,
    source: str | None = None,
    columns: Mapping[str, str] | None = None,
) -> list[Person]:
    """Parse *text* as ``"json"`` or ``"csv"``; return the roots.

    Bytes are decoded with *encoding*. Errors are prefixed with *source*.
    *columns* is as for :func:`from_records`.
    """
    try:
        fields = _Fields(columns)
        if isinstance(text, bytes):
            text = _decode(text, encoding)
        if fmt == "csv":
            roots = _from_entries(_csv_entries(text, fields), fields)
        elif fmt == "json":
            try:
                data = json.loads(text)
            except json.JSONDecodeError as e:
                raise OrgChartError(f"invalid JSON: {e}") from e
            except RecursionError as e:  # the decoder recurses on Python < 3.12
                raise OrgChartError("JSON is nested too deeply to parse") from e
            if _is_nested(data, fields):
                roots = _from_tree(data, fields)
            elif isinstance(data, list):
                roots = _from_entries(((r, f"record {i}") for i, r in enumerate(data, 1)), fields)
            else:
                raise OrgChartError("JSON must be a list of records or a nested object")
        else:
            raise OrgChartError(f"unsupported input format {fmt!r}; expected csv or json")
        fields.check()
        if not roots:
            raise OrgChartError("no people found")
        return roots
    except OrgChartError as e:
        if source is None:
            raise
        raise OrgChartError(f"{source}: {e}") from e


def load(
    path: str | Path,
    fmt: str | None = None,
    encoding: str = DEFAULT_ENCODING,
    columns: Mapping[str, str] | None = None,
) -> list[Person]:
    """Load a ``.json`` or ``.csv`` file; *fmt* defaults to the extension."""
    path = Path(path)
    fmt = fmt or path.suffix.lower().lstrip(".")
    return loads(path.read_bytes(), fmt, encoding, source=path.name, columns=columns)
