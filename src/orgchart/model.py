"""Org chart data model and JSON/CSV loaders.

Two input shapes are accepted:

- Flat records (CSV rows, or a JSON list): ``name`` is required; ``id``,
  ``title``, ``manager``, ``color``, ``assistant`` and ``dotted`` are optional.
  ``manager`` references another record's ``id``; ``id`` defaults to ``name``.
  A record with an empty ``manager`` is a root.
- Nested JSON: an object (or list of objects) with the same fields except
  ``manager``, plus an optional ``children`` list of the same shape.

``assistant`` (true/false) draws a person beside the manager's connector
instead of in the reports row; assistants cannot have reports. ``dotted`` lists
ids of secondary managers, as a JSON list or a ``;``-separated string.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = ["OrgChartError", "Person", "from_records", "from_tree", "load", "loads"]

_HEX_COLOR = re.compile(r"#(?:[0-9a-fA-F]{3}){1,2}")
_TRUE = {"true", "yes", "y", "1", "x"}
_FALSE = {"", "false", "no", "n", "0"}


class OrgChartError(ValueError):
    """Raised for invalid org chart input."""


@dataclass
class Person:
    """One box in the chart."""

    id: str
    name: str
    title: str = ""
    color: str | None = None
    reports: list[Person] = field(default_factory=list)
    assistants: list[Person] = field(default_factory=list)
    dotted: list[str] = field(default_factory=list)

    def walk(self) -> Iterator[Person]:
        """Yield this person and everyone below, assistants included."""
        yield self
        for p in (*self.assistants, *self.reports):
            yield from p.walk()


def _clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _parse(raw: Any, where: str) -> tuple[Person, bool, str]:
    """Return the person, its assistant flag, and its manager id."""
    if not isinstance(raw, Mapping):
        raise OrgChartError(f"{where}: expected an object, got {type(raw).__name__}")
    rec = {str(k).strip().lower(): v for k, v in raw.items() if k is not None}

    def get(key: str) -> str:
        return _clean(rec.get(key))

    name = get("name")
    if not name:
        raise OrgChartError(f"{where}: missing 'name'")
    color = get("color") or None
    if color and not _HEX_COLOR.fullmatch(color):
        raise OrgChartError(f"{where}: color must be #rgb or #rrggbb, got {color!r}")
    flag = get("assistant").lower()
    if flag not in _TRUE | _FALSE:
        raise OrgChartError(f"{where}: assistant must be true or false, got {flag!r}")
    dotted = rec.get("dotted") or []
    items = dotted if isinstance(dotted, list) else str(dotted).split(";")
    person = Person(get("id") or name, name, get("title"), color)
    person.dotted = [d for d in map(_clean, items) if d]
    return person, flag in _TRUE, get("manager")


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


def from_records(records: Iterable[Mapping[str, Any]]) -> list[Person]:
    """Build the forest from flat records; return the roots in input order."""
    people: dict[str, tuple[Person, bool, str]] = {}
    for i, raw in enumerate(records, 1):
        entry = _parse(raw, f"record {i}")
        if entry[0].id in people:
            raise OrgChartError(f"record {i}: duplicate id {entry[0].id!r}")
        people[entry[0].id] = entry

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

    if sum(1 for r in roots for _ in r.walk()) != len(people):
        raise OrgChartError("reporting cycle: some people have no path to a root")
    return _finish(roots)


def from_tree(data: Mapping[str, Any] | list[Any]) -> list[Person]:
    """Build the forest from nested ``children`` objects; ids default to tree paths."""
    nodes = data if isinstance(data, list) else [data]

    def build(node: Any, path: str) -> tuple[Person, bool]:
        person, assistant, _ = _parse(node, path)
        if not (isinstance(node, Mapping) and _clean(node.get("id"))):
            person.id = path
        children = node.get("children") or []
        if not isinstance(children, list):
            raise OrgChartError(f"{path}: 'children' must be a list")
        for j, c in enumerate(children):
            _attach(person, *build(c, f"{path}.{j}"))
        return person, assistant

    roots = []
    for i, n in enumerate(nodes):
        root, assistant = build(n, str(i))
        if assistant:
            raise OrgChartError(f"{root.id!r}: an assistant needs a manager")
        roots.append(root)
    return _finish(roots)


def _is_nested(data: Any) -> bool:
    items = data if isinstance(data, list) else [data]
    return any(isinstance(n, Mapping) and "children" in n for n in items)


def loads(text: str, fmt: str) -> list[Person]:
    """Parse *text* as ``"json"`` or ``"csv"``; return the roots."""
    if fmt == "csv":
        return from_records(csv.DictReader(io.StringIO(text)))
    if fmt == "json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise OrgChartError(f"invalid JSON: {e}") from e
        if _is_nested(data):
            return from_tree(data)
        if not isinstance(data, list):
            raise OrgChartError("JSON must be a list of records or a nested object")
        return from_records(data)
    raise OrgChartError(f"unsupported input format {fmt!r}")


def load(path: str | Path) -> list[Person]:
    """Load a ``.json`` or ``.csv`` file; return the roots."""
    path = Path(path)
    fmt = path.suffix.lower().lstrip(".")
    # utf-8-sig strips the BOM that spreadsheet exports prepend.
    return loads(path.read_text(encoding="utf-8-sig"), fmt)
