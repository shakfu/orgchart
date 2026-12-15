"""Tests for orgchart."""

from __future__ import annotations

import importlib.util
import io
import itertools
import json
import random
import re
import zlib
from importlib.metadata import requires
from pathlib import Path
from xml.etree import ElementTree

import pytest

import orgchart
from orgchart.cli import main
from orgchart.fonts import HELVETICA, HELVETICA_BOLD, load_font
from orgchart.layout import Box, Chart, Line, _hits, wrap

EXAMPLES = Path(__file__).parent.parent / "examples"
EPS = 1e-6

FLAT = [
    {"id": "a", "name": "Ada", "title": "CEO"},
    {"id": "b", "name": "Bob", "title": "CTO", "manager": "a"},
    {"id": "c", "name": "Cy", "manager": "a", "color": "#abc"},
    {"id": "d", "name": "Di", "manager": "b"},
]


def names(p: orgchart.Person) -> object:
    return [p.name, [names(c) for c in p.reports]] if p.reports else p.name


def count(roots: list[orgchart.Person]) -> int:
    return sum(1 for r in roots for _ in r.walk())


# --- loading -----------------------------------------------------------------


def test_flat_records_build_tree() -> None:
    (root,) = orgchart.from_records(FLAT)
    assert names(root) == ["Ada", [["Bob", ["Di"]], "Cy"]]
    assert root.reports[1].color == "#abc"


def test_csv_headers_case_insensitive_and_id_defaults_to_name() -> None:
    (root,) = orgchart.loads(" Name ,Title,MANAGER\nAda,CEO,\nBob,CTO,Ada\n", "csv")
    assert names(root) == ["Ada", ["Bob"]]


def test_load_csv_file_strips_bom(tmp_path: Path) -> None:
    p = tmp_path / "org.csv"
    p.write_bytes("\ufeffname,manager\nAda,\nBob,Ada\n".encode())
    (root,) = orgchart.load(p)
    assert names(root) == ["Ada", ["Bob"]]


def test_nested_json() -> None:
    data = {"name": "Ada", "children": [{"name": "Bob", "children": [{"name": "Di"}]}]}
    (root,) = orgchart.loads(json.dumps(data), "json")
    assert names(root) == ["Ada", [["Bob", ["Di"]]]]
    assert root.reports[0].reports[0].id == "0.0.0"


def test_flat_json_and_multiple_roots() -> None:
    roots = orgchart.loads(json.dumps([{"name": "A"}, {"name": "B"}]), "json")
    assert [r.name for r in roots] == ["A", "B"]


def test_assistants_and_dotted_from_csv() -> None:
    text = "id,name,manager,assistant,dotted\na,A,,,\nb,B,a,Yes,\nc,C,a,,\nd,D,c,no,a; b\n"
    (root,) = orgchart.loads(text, "csv")
    assert [p.id for p in root.assistants] == ["b"]
    assert [p.id for p in root.reports] == ["c"]
    assert root.reports[0].reports[0].dotted == ["a", "b"]


def test_assistants_and_dotted_from_nested_json() -> None:
    data = {
        "id": "ceo",
        "name": "A",
        "children": [
            {"name": "B", "assistant": True},
            {"name": "C", "dotted": ["ceo"]},
        ],
    }
    (root,) = orgchart.loads(json.dumps(data), "json")
    assert [p.name for p in root.assistants] == ["B"]
    assert root.reports[0].dotted == ["ceo"]


def test_example_files_load() -> None:
    (csv_root,) = orgchart.load(EXAMPLES / "acme.csv")
    assert csv_root.assistants and any(p.dotted for p in csv_root.walk())
    assert len(orgchart.load(EXAMPLES / "acme.json")) == 1


@pytest.mark.parametrize(
    ("records", "message"),
    [
        ([{"title": "x"}], "missing 'name'"),
        ([{"name": "A"}, {"name": "A"}], "duplicate id 'A'"),
        ([{"name": "A", "manager": "Z"}], "unknown manager 'Z'"),
        ([{"name": "A", "manager": "B"}, {"name": "B", "manager": "A"}], "cycle"),
        ([{"name": "A", "color": "red"}], "color must be"),
        ([{"name": "A", "color": '#fff" onload="x'}], "color must be"),
        (["A"], "expected an object"),
        ([{"name": "A", "assistant": "maybe"}], "assistant must be true or false"),
        ([{"name": "A", "assistant": "yes"}], "assistant needs a manager"),
        (
            [
                {"name": "A"},
                {"name": "B", "manager": "A", "assistant": "1"},
                {"name": "C", "manager": "B"},
            ],
            "assistant cannot have reports",
        ),
        ([{"name": "A", "dotted": "Z"}], "unknown dotted-line manager 'Z'"),
        ([{"name": "A", "dotted": ["A"]}], "dotted-line manager is itself"),
    ],
)
def test_invalid_records(records: list[object], message: str) -> None:
    with pytest.raises(orgchart.OrgChartError, match=message):
        orgchart.from_records(records)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("text", "fmt", "message"),
    [
        ("{", "json", "invalid JSON"),
        ('{"name": "A"}', "json", "list of records"),
        ('{"name": "A", "children": 3}', "json", "must be a list"),
        ('{"children": []}', "json", "missing 'name'"),
        ('{"name": "A", "assistant": true, "children": []}', "json", "needs a manager"),
        ('{"id": "x", "name": "A", "children": [{"id": "x", "name": "B"}]}', "json", "duplicate"),
        ("", "xml", "unsupported input format"),
    ],
)
def test_invalid_text(text: str, fmt: str, message: str) -> None:
    with pytest.raises(orgchart.OrgChartError, match=message):
        orgchart.loads(text, fmt)


# --- input robustness --------------------------------------------------------


def test_header_names_normalised_and_manager_id_alias() -> None:
    (root,) = orgchart.loads(" ID ,Name,Manager-ID\n1,Ada,\n2,Bob,1\n", "csv")
    assert names(root) == ["Ada", ["Bob"]]


def test_manager_and_manager_id_together_are_duplicates() -> None:
    with pytest.raises(orgchart.OrgChartError, match="duplicate column"):
        orgchart.loads("name,manager,manager_id\nA,,\n", "csv")


HR_EXPORT = (
    "Employee Number,Full Name,Job Title,Reports To,Org Unit\ne1,Ada,CEO,,Exec\ne2,Bob,CTO,e1,Eng\n"
)
HR_COLUMNS = {
    "Employee Number": "id",
    "Full Name": "name",
    "job-title": "title",  # matched after normalisation, like headers
    "Reports To": "manager_id",  # targets accept aliases too
    "Org Unit": "department",
}


def test_column_mapping_reads_an_hr_export() -> None:
    (root,) = orgchart.loads(HR_EXPORT, "csv", columns=HR_COLUMNS)
    assert names(root) == ["Ada", ["Bob"]]
    assert (root.reports[0].id, root.reports[0].title, root.reports[0].department) == (
        "e2",
        "CTO",
        "Eng",
    )


def test_column_mapping_applies_to_records_and_nested_json() -> None:
    (root,) = orgchart.from_records(
        [{"who": "A", "key": "a"}, {"who": "B", "boss": "a"}],
        columns={"who": "name", "key": "id", "boss": "manager"},
    )
    assert names(root) == ["A", ["B"]]
    data = '{"who": "A", "team": [{"who": "B"}]}'
    (root,) = orgchart.loads(data, "json", columns={"who": "name", "team": "children"})
    assert names(root) == ["A", ["B"]]


@pytest.mark.parametrize(
    ("columns", "message"),
    [
        ({"Full Name": "fullname"}, "unknown field 'fullname'"),
        ({**HR_COLUMNS, "Reprots To": "manager"}, "'reprots_to' not found in the input"),
        ({**HR_COLUMNS, "Job Title": "name"}, "duplicate column"),
    ],
)
def test_column_mapping_errors(columns: dict[str, str], message: str) -> None:
    with pytest.raises(orgchart.OrgChartError, match=message):
        orgchart.loads(HR_EXPORT, "csv", columns=columns)


def test_csv_skips_blank_rows_and_reports_real_line_numbers() -> None:
    text = 'id,name\n1,"Ada\nLovelace"\n\n,,\n2,\n'
    with pytest.raises(orgchart.OrgChartError, match="line 6: missing 'name'"):
        orgchart.loads(text, "csv")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("name,manager\nA,,surprise\n", "line 2: more values than header columns"),
        ("name,Name\nA,B\n", "duplicate column"),
        ("id,title\n1,CEO\n", "missing required column 'name'"),
        ("", "no people found"),
        ("name\n", "no people found"),
    ],
)
def test_csv_structure_errors(text: str, message: str) -> None:
    with pytest.raises(orgchart.OrgChartError, match=message):
        orgchart.loads(text, "csv")


def test_empty_json_is_an_error() -> None:
    with pytest.raises(orgchart.OrgChartError, match="no people found"):
        orgchart.loads("[]", "json")


def test_text_is_normalised() -> None:
    (root,) = orgchart.loads('name,title\n"  Ada \t\n Love\x01lace ",C\x0bEO\n', "csv")
    assert (root.name, root.title) == ("Ada Lovelace", "C EO")


@pytest.mark.parametrize("value", [{"first": "Ada"}, ["Ada"], True])
def test_structured_json_values_are_rejected(value: object) -> None:
    with pytest.raises(orgchart.OrgChartError, match="'name' must be text"):
        orgchart.from_records([{"name": value}])


def test_integral_float_ids_match_integer_ids() -> None:
    (root,) = orgchart.loads(
        '[{"id": 1, "name": "A"}, {"id": 2.5, "name": "B", "manager": 1.0}]', "json"
    )
    assert root.reports[0].id == "2.5"


def test_nested_reports_alias_and_conflict() -> None:
    (root,) = orgchart.loads('{"name": "A", "reports": [{"name": "B", "reports": null}]}', "json")
    assert names(root) == ["A", ["B"]]
    with pytest.raises(orgchart.OrgChartError, match="duplicate field 'children'"):
        orgchart.loads('{"name": "A", "reports": [], "children": []}', "json")


def test_nested_manager_field_is_rejected() -> None:
    with pytest.raises(orgchart.OrgChartError, match="take their manager from nesting"):
        orgchart.loads('{"name": "A", "children": [{"name": "B", "manager": "X"}]}', "json")


def test_cycle_is_named() -> None:
    with pytest.raises(orgchart.OrgChartError, match="cycle: a -> c -> b -> a"):
        orgchart.loads("id,name,manager\na,A,c\nb,B,a\nc,C,b\nd,D,\n", "csv")


def test_deep_hierarchy_does_not_hit_recursion_limit() -> None:
    # Built as text: json.dumps itself recurses on Python < 3.12.
    depth = 1500  # beyond the default recursion limit of 1000
    text = '{"name": "n", "children": [' * depth + '{"name": "n"}' + "]}" * depth
    try:
        roots = orgchart.loads(text, "json")
    except orgchart.OrgChartError as e:  # the decoder's own limit, on older Pythons
        assert "nested too deeply" in str(e)
        roots = orgchart.from_records(
            [{"id": "0", "name": "n"}]
            + [{"id": str(i), "name": "n", "manager": str(i - 1)} for i in range(1, depth + 1)]
        )
    chart = orgchart.layout(roots)
    assert len(chart.boxes) == depth + 1


def test_encoding_errors_and_option() -> None:
    raw = "name\nJos\xe9\n".encode("cp1252")
    with pytest.raises(orgchart.OrgChartError, match=r"org.csv: not valid UTF-8 text .*byte 8"):
        orgchart.loads(raw, "csv", source="org.csv")
    (root,) = orgchart.loads(raw, "csv", encoding="cp1252")
    assert root.name == "Jos\xe9"
    with pytest.raises(orgchart.OrgChartError, match="unknown encoding"):
        orgchart.loads(raw, "csv", encoding="nope")


def test_departments_get_fills_in_order_of_first_appearance() -> None:
    records = [
        {"id": "a", "name": "A", "department": "Exec"},
        {"id": "b", "name": "B", "department": "Eng", "manager": "a"},
        {"id": "c", "name": "C", "department": "Exec", "manager": "a"},
        {"id": "d", "name": "D", "department": "Eng", "manager": "a", "color": "#123"},
        {"id": "e", "name": "E", "manager": "a"},
    ]
    style = orgchart.Style()
    fill = {b.person.id: b.fill for b in orgchart.layout(orgchart.from_records(records)).boxes}
    assert fill == {
        "a": style.palette[0],
        "b": style.palette[1],
        "c": style.palette[0],
        "d": "#123",
        "e": style.fill,
    }


def test_separate_trees_use_root_gap() -> None:
    roots = orgchart.from_records([{"name": "A"}, {"name": "B"}])
    a, b = orgchart.layout(roots, orgchart.Style(root_gap=100)).boxes
    assert b.x - (a.x + a.w) == pytest.approx(100)


def test_svg_strips_xml_invalid_characters_from_library_input() -> None:
    chart = orgchart.layout([orgchart.Person("x\x01", "A\x00B")])
    root = ElementTree.fromstring(orgchart.to_svg(chart))
    assert [t.text for t in root.iter("{http://www.w3.org/2000/svg}text")] == ["AB"]


def _example_table() -> list[tuple[str, str, list[str]]]:
    spec = importlib.util.spec_from_file_location("render_examples", EXAMPLES / "render.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    table: list[tuple[str, str, list[str]]] = module.EXAMPLES
    return table


EXAMPLE_TABLE = _example_table()


def test_every_example_input_is_rendered() -> None:
    inputs = {p.name for p in EXAMPLES.iterdir() if p.suffix in (".csv", ".json")}
    assert inputs == {src for src, _, _ in EXAMPLE_TABLE}
    assert len({name for _, name, _ in EXAMPLE_TABLE}) == len(EXAMPLE_TABLE)


@pytest.mark.parametrize(
    ("src", "args"),
    [(src, args) for src, _, args in EXAMPLE_TABLE],
    ids=[n for _, n, _ in EXAMPLE_TABLE],
)
def test_examples_render(src: str, args: list[str], tmp_path: Path) -> None:
    assert main([str(EXAMPLES / src), "-o", str(tmp_path / "out.svg"), *args]) == 0
    ElementTree.parse(tmp_path / "out.svg")


# --- text --------------------------------------------------------------------


def test_helvetica_widths_match_afm() -> None:
    # "Hi": H=722, i=222 regular; H=722, i=278 bold.
    assert HELVETICA.width("Hi", 10) == pytest.approx(9.44)
    assert HELVETICA_BOLD.width("Hi", 10) == pytest.approx(10.0)


def test_wrap_respects_limit_and_keeps_long_words() -> None:
    text = "Senior Director of Financial Planning and Analysis"
    lines = wrap(text, HELVETICA, 10, 120)
    assert " ".join(lines) == text and len(lines) > 1
    assert all(HELVETICA.width(t, 10) <= 120 for t in lines)
    assert wrap("Supercalifragilistic", HELVETICA, 10, 20) == ["Supercalifragilistic"]
    assert wrap("", HELVETICA, 10, 100) == []


# --- layout ------------------------------------------------------------------


def random_forest(seed: int, n: int = 60) -> list[orgchart.Person]:
    rng = random.Random(seed)
    records: list[dict[str, object]] = []
    for i in range(n):
        words = rng.randint(1, 8)
        rec: dict[str, object] = {
            "id": str(i),
            "name": "x" * rng.randint(1, 30),
            "title": " ".join("y" * rng.randint(1, 12) for _ in range(words)),
        }
        if i and rng.random() > 0.05:
            rec["manager"] = str(rng.randrange(i))
        if i > 3 and rng.random() < 0.1:
            rec["dotted"] = [str(rng.randrange(i))]
        records.append(rec)
    # Assistants must be leaves: mark some childless non-roots.
    managers = {r.get("manager") for r in records}
    for r in records:
        if r.get("manager") and r["id"] not in managers and rng.random() < 0.15:
            r["assistant"] = True
    for r in records:  # a dotted line to oneself is invalid
        if r.get("dotted") == [r["id"]]:
            del r["dotted"]
    return orgchart.from_records(records)


def interior_hit(a: tuple[float, float], b: tuple[float, float], box: Box) -> bool:
    """Whether segment a-b enters *box* beyond its border."""
    return _hits(a, b, box, -0.5)


def check_chart(chart: Chart, roots: list[orgchart.Person]) -> None:
    s = chart.style
    assert len(chart.boxes) == count(roots)
    for b in chart.boxes:
        assert b.x >= s.margin - EPS and b.x + b.w <= chart.width - s.margin + EPS
        assert b.y >= s.margin - EPS and b.y + b.h <= chart.height - s.margin + EPS
    for a, b in itertools.combinations(chart.boxes, 2):
        apart_x = a.x + a.w <= b.x + EPS or b.x + b.w <= a.x + EPS
        apart_y = a.y + a.h <= b.y + EPS or b.y + b.h <= a.y + EPS
        assert apart_x or apart_y, (a.person.id, b.person.id)
    for ln in chart.lines:
        if not ln.dashed:
            assert ln.x1 == pytest.approx(ln.x2) or ln.y1 == pytest.approx(ln.y2)
            for b in chart.boxes:
                assert not interior_hit((ln.x1, ln.y1), (ln.x2, ln.y2), b), b.person.id


STYLES = [
    orgchart.Style(),
    orgchart.Style(orientation="lr"),
    orgchart.Style(stack_leaves=2),
    orgchart.Style(orientation="lr", stack_leaves=3, max_width=0),
]


@pytest.mark.parametrize("style", STYLES, ids=["tb", "lr", "tb-stack", "lr-stack-nowrap"])
@pytest.mark.parametrize("seed", range(12))
def test_layout_invariants(seed: int, style: orgchart.Style) -> None:
    """Boxes are disjoint and inside the margin; solid connectors miss every box."""
    roots = random_forest(seed)
    check_chart(orgchart.layout(roots, style), roots)


@pytest.mark.parametrize("seed", range(12))
def test_parents_centred_over_unstacked_reports(seed: int) -> None:
    roots = random_forest(seed)
    chart = orgchart.layout(roots)
    by_person = {id(b.person): b for b in chart.boxes}
    for b in chart.boxes:
        kids = [by_person[id(c)] for c in b.person.reports]
        if kids:
            mid = (kids[0].x + kids[0].w / 2 + kids[-1].x + kids[-1].w / 2) / 2
            assert b.x + b.w / 2 == pytest.approx(mid)
            assert all(k.y > b.y for k in kids)


def test_uniform_depth_extent() -> None:
    roots = random_forest(1)
    assert len({round(b.h, 6) for b in orgchart.layout(roots).boxes}) == 1
    assert len({round(b.w, 6) for b in orgchart.layout(roots, STYLES[1]).boxes}) == 1


def test_lr_puts_reports_to_the_right() -> None:
    chart = orgchart.layout(orgchart.from_records(FLAT), orgchart.Style(orientation="lr"))
    box = {b.person.id: b for b in chart.boxes}
    assert box["b"].x > box["a"].x + box["a"].w
    assert box["c"].x == box["b"].x
    assert box["c"].y > box["b"].y


def test_small_subtree_centred_between_large_siblings() -> None:
    def wide(prefix: str) -> list[dict[str, str]]:
        recs = [{"id": prefix, "name": prefix, "manager": "r"}]
        recs += [{"id": f"{prefix}{i}", "name": "w" * 20, "manager": prefix} for i in range(4)]
        return recs

    records = [{"id": "r", "name": "Root"}, *wide("L")]
    records += [{"id": "m", "name": "m", "manager": "r"}, *wide("R")]
    chart = orgchart.layout(orgchart.from_records(records))
    box = {b.person.id: b for b in chart.boxes}
    left_gap = box["m"].x - (box["L"].x + box["L"].w)
    right_gap = box["R"].x - (box["m"].x + box["m"].w)
    assert left_gap == pytest.approx(right_gap)
    assert left_gap > chart.style.sibling_gap  # left packing alone would give exactly the gap


def test_stacked_leaves_form_two_columns() -> None:
    records = [{"id": "m", "name": "Manager"}]
    records += [{"id": str(i), "name": f"Leaf {i}", "manager": "m"} for i in range(5)]
    chart = orgchart.layout(orgchart.from_records(records), orgchart.Style(stack_leaves=3))
    box = {b.person.id: b for b in chart.boxes}
    spine = box["m"].x + box["m"].w / 2
    assert all(box[i].x + box[i].w < spine for i in "024")
    assert all(box[i].x > spine for i in "13")
    assert box["0"].y < box["2"].y < box["4"].y
    # Without the threshold, the leaves share one row.
    flat = orgchart.layout(orgchart.from_records(records), orgchart.Style(stack_leaves=6))
    assert len({b.y for b in flat.boxes}) == 2


def test_assistant_sits_between_manager_and_reports() -> None:
    records = [
        {"id": "m", "name": "Manager"},
        {"id": "a", "name": "Assistant", "manager": "m", "assistant": "yes"},
        {"id": "r", "name": "Report", "manager": "m"},
    ]
    chart = orgchart.layout(orgchart.from_records(records))
    box = {b.person.id: b for b in chart.boxes}
    assert box["m"].y < box["a"].y < box["r"].y
    assert box["a"].x + box["a"].w < box["m"].x + box["m"].w / 2


def test_dotted_line_routes_around_boxes() -> None:
    chart = orgchart.layout(orgchart.load(EXAMPLES / "acme.csv"))
    dashed = [ln for ln in chart.lines if ln.dashed]
    assert len(dashed) > 1  # orthogonal route: the straight line would cross fin1
    box = {b.person.id: b for b in chart.boxes}
    for ln in dashed:
        for pid, b in box.items():
            if pid not in ("eng2", "fin2"):
                assert not interior_hit((ln.x1, ln.y1), (ln.x2, ln.y2), b), pid


@pytest.mark.parametrize("seed", range(12))
def test_dotted_lines_avoid_boxes_in_random_charts(seed: int) -> None:
    chart = orgchart.layout(random_forest(seed))
    assert any(ln.dashed for ln in chart.lines)
    for ln in (ln for ln in chart.lines if ln.dashed):
        hits = [b for b in chart.boxes if interior_hit((ln.x1, ln.y1), (ln.x2, ln.y2), b)]
        assert hits == []


def runs_along(a: Line, b: Line, tol: float) -> bool:
    """Brute-force check: parallel, within *tol*, and overlapping by more than *tol*."""
    if a.y1 == a.y2 and b.y1 == b.y2 and abs(a.y1 - b.y1) < tol:
        lo, hi = max(min(a.x1, a.x2), min(b.x1, b.x2)), min(max(a.x1, a.x2), max(b.x1, b.x2))
        return hi - lo > tol
    if a.x1 == a.x2 and b.x1 == b.x2 and abs(a.x1 - b.x1) < tol:
        lo, hi = max(min(a.y1, a.y2), min(b.y1, b.y2)), min(max(a.y1, a.y2), max(b.y1, b.y2))
        return hi - lo > tol
    return False


@pytest.mark.parametrize("example", ["matrix.csv", "acme.csv"])
def test_dotted_lines_do_not_run_along_other_lines(example: str) -> None:
    chart = orgchart.layout(orgchart.load(EXAMPLES / example))
    s = chart.style
    tol = min(s.level_gap / 4, s.sibling_gap / 2) / 2
    dashed = [ln for ln in chart.lines if ln.dashed]
    assert dashed
    for i, d in enumerate(dashed):
        assert d.x1 == d.x2 or d.y1 == d.y2  # no diagonal fallback
        for other in chart.lines:
            if other is not d and other not in dashed[i - 1 : i + 2]:
                assert not runs_along(d, other, tol), (d, other)


def test_layout_text_fits_box() -> None:
    roots = random_forest(3)
    chart = orgchart.layout(roots)
    s = chart.style
    inside: dict[int, list[float]] = {}
    for t in chart.texts:
        box = next(b for b in chart.boxes if b.x <= t.x <= b.x + b.w and b.y <= t.y <= b.y + b.h)
        width = (HELVETICA_BOLD if t.bold else HELVETICA).width(t.text, t.size)
        assert width <= box.w - 2 * s.pad_x + EPS
        if " " not in t.text:
            inside.setdefault(id(box), []).append(width)
    # A box wider than max_width holds an unbreakable word that needs the room.
    for b in chart.boxes:
        if b.w > s.max_width + EPS:
            assert max(inside.get(id(b), [0])) + 2 * s.pad_x == pytest.approx(b.w)


def test_layout_rejects_bad_orientation() -> None:
    with pytest.raises(ValueError, match="orientation"):
        orgchart.layout([], orgchart.Style(orientation="rl"))


def test_layout_empty() -> None:
    chart = orgchart.layout([])
    assert chart.boxes == [] and chart.width > 0 and chart.height > 0


# --- rendering ---------------------------------------------------------------


@pytest.fixture
def chart() -> Chart:
    records = [*FLAT, {"id": "e", "name": "<Eve & (Co)\\>", "title": "Se\xf1or", "manager": "a"}]
    records[3] = {**records[3], "dotted": "c"}
    return orgchart.layout(orgchart.from_records(records))


def pdf_content(pdf: bytes) -> bytes:
    """Decompress the page content stream (the last FlateDecode stream before the page)."""
    streams = re.findall(rb"stream\n(.*?)\nendstream", pdf, re.DOTALL)
    texts = [zlib.decompress(s) for s in streams]
    return next(t for t in reversed(texts) if b" Tj" in t)


def check_pdf_xref(pdf: bytes) -> None:
    assert pdf.startswith(b"%PDF-1.7") and pdf.endswith(b"%%EOF\n")
    startxref = int(re.findall(rb"startxref\n(\d+)", pdf)[-1])
    assert pdf[startxref:].startswith(b"xref")
    for i, off in enumerate(re.findall(rb"(\d{10}) 00000 n", pdf), 1):
        assert pdf[int(off) :].startswith(f"{i} 0 obj".encode())


def test_svg_is_wellformed_and_escaped(chart: Chart) -> None:
    root = ElementTree.fromstring(orgchart.to_svg(chart))
    ns = "{http://www.w3.org/2000/svg}"
    texts = [t.text for t in root.iter(f"{ns}text")]
    assert "<Eve & (Co)\\>" in texts and "Se\xf1or" in texts
    people = root.findall(f".//{ns}g[@data-id]")
    assert [g.get("data-id") for g in people] == [b.person.id for b in chart.boxes]
    for g, box in zip(people, chart.boxes):
        assert len(g.findall(f"{ns}rect")) == 1
        assert g.findtext(f"{ns}title", "").startswith(box.person.name)
    dashed = [g for g in root.findall(f"{ns}g") if g.get("stroke-dasharray")]
    assert len(dashed) == 1 and len(dashed[0]) == sum(ln.dashed for ln in chart.lines)


def test_pdf_base14(chart: Chart) -> None:
    pdf = orgchart.to_pdf(chart)
    check_pdf_xref(pdf)
    assert b"/BaseFont /Helvetica-Bold" in pdf
    content = pdf_content(pdf)
    assert b"(Ada) Tj" in content
    assert b"(<Eve & \\(Co\\)\\\\>) Tj" in content
    assert "(Se\xf1or) Tj".encode("latin-1") in content
    assert b"[4 3] 0 d" in content


def test_pdf_base14_warns_on_unencodable_text() -> None:
    chart = orgchart.layout(orgchart.from_records([{"name": "\u6f22"}]))
    with pytest.warns(UserWarning, match="cp1252"):
        pdf = orgchart.to_pdf(chart)
    assert b"(?) Tj" in pdf_content(pdf)


@pytest.mark.parametrize("kind", ["ttf", "otf"])
def test_pdf_embeds_subset_font(kind: str, request: pytest.FixtureRequest) -> None:
    font = str(request.getfixturevalue(kind))
    roots = orgchart.from_records([{"name": "A \u6f22", "title": "A"}])
    chart = orgchart.layout(roots, orgchart.Style(font=font))
    pdf = orgchart.to_pdf(chart)
    check_pdf_xref(pdf)
    assert b"/Subtype /Type0" in pdf and b"/Encoding /Identity-H" in pdf
    if kind == "ttf":
        assert b"/FontFile2" in pdf and b"/CIDFontType2" in pdf
    else:
        assert b"/FontFile3" in pdf and b"/Subtype /OpenType" in pdf
    gid = {"A": 2, " ": 1, "\u6f22": 3}
    shown = "".join(f"{gid[c]:04x}" for c in "A \u6f22").encode()
    assert b"<" + shown + b"> Tj" in pdf_content(pdf)
    # ToUnicode maps the CJK glyph back to U+6F22, so the text can be copied.
    cmaps = [zlib.decompress(s) for s in re.findall(rb"stream\n(.*?)\nendstream", pdf, re.DOTALL)]
    assert any(b"<0003> <6F22>" in c for c in cmaps if b"beginbfchar" in c)


def test_embedded_font_metrics(ttf: Path) -> None:
    font = load_font(str(ttf))
    assert font.width("A A", 10) == pytest.approx((600 + 250 + 600) / 100)
    assert font.width("?", 10) == pytest.approx(5.0)  # unmapped -> .notdef advance
    assert font.family == "Test Sans"
    chart = orgchart.layout(
        orgchart.from_records([{"name": "AAAA"}]), orgchart.Style(font=str(ttf))
    )
    (t,) = chart.texts
    assert font.width(t.text, t.size) == pytest.approx(4 * 600 * t.size / 1000)


def test_svg_uses_font_family(ttf: Path) -> None:
    chart = orgchart.layout(orgchart.from_records([{"name": "A"}]), orgchart.Style(font=str(ttf)))
    assert "font-family=\"'Test Sans', sans-serif\"" in orgchart.to_svg(chart)


def test_bad_font_file(tmp_path: Path) -> None:
    pytest.importorskip("fontTools")
    bad = tmp_path / "bad.ttf"
    bad.write_bytes(b"not a font")
    with pytest.raises(ValueError, match="not a usable"):
        orgchart.layout([], orgchart.Style(font=str(bad)))


def test_png_dimensions(chart: Chart) -> None:
    Image = pytest.importorskip("PIL.Image")
    img = Image.open(io.BytesIO(orgchart.to_png(chart, scale=1.5)))
    assert img.size == (round(chart.width * 1.5), round(chart.height * 1.5))


def test_png_with_custom_font(ttf: Path) -> None:
    Image = pytest.importorskip("PIL.Image")
    chart = orgchart.layout(orgchart.from_records([{"name": "A"}]), orgchart.Style(font=str(ttf)))
    img = Image.open(io.BytesIO(orgchart.to_png(chart, scale=1)))
    assert img.size == (round(chart.width), round(chart.height))


def test_png_dashes_leave_gaps() -> None:
    from orgchart.render import _dashes

    pieces = _dashes(Line(0, 0, 14, 0, dashed=True), scale=1)
    assert [(p[0], p[2]) for p in pieces] == [(0, 4), (7, 11)]
    assert len(_dashes(Line(0, 0, 14, 0), scale=1)) == 1


@pytest.mark.parametrize("fmt", ["svg", "pdf", "png"])
def test_save_infers_format(chart: Chart, tmp_path: Path, fmt: str) -> None:
    pytest.importorskip("PIL")
    path = tmp_path / f"out.{fmt.upper()}"
    orgchart.save(chart, path)
    magic = {"svg": b"<svg", "pdf": b"%PDF", "png": b"\x89PNG"}[fmt]
    assert path.read_bytes().startswith(magic)


def test_save_rejects_unknown_format(chart: Chart, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unsupported output format"):
        orgchart.save(chart, tmp_path / "out.gif")


# --- CLI ---------------------------------------------------------------------


def test_cli_default_output(tmp_path: Path) -> None:
    src = tmp_path / "org.csv"
    src.write_text((EXAMPLES / "acme.csv").read_text())
    assert main([str(src)]) == 0
    assert (tmp_path / "org.svg").read_text().startswith("<svg")


def test_cli_format_flag_overrides_suffix(tmp_path: Path) -> None:
    out = tmp_path / "chart.bin"
    assert main([str(EXAMPLES / "acme.json"), "-o", str(out), "-f", "pdf"]) == 0
    assert out.read_bytes().startswith(b"%PDF")


def test_cli_layout_options(tmp_path: Path, ttf: Path) -> None:
    out = tmp_path / "c.pdf"
    args = [str(EXAMPLES / "acme.csv"), "-o", str(out), "--orientation", "lr"]
    args += ["--stack-leaves", "3", "--max-width", "150", "--font", str(ttf)]
    assert main(args) == 0
    assert b"/FontFile2" in out.read_bytes()


def test_cli_reports_errors_and_warnings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text('[{"name": "A", "manager": "Z"}]')
    assert main([str(bad), "-o", str(tmp_path / "x.svg")]) == 1
    assert "unknown manager 'Z'" in capsys.readouterr().err
    assert main([str(tmp_path / "missing.csv")]) == 1

    cjk = tmp_path / "cjk.json"
    cjk.write_text('[{"name": "\\u6f22"}]')
    assert main([str(cjk), "-o", str(tmp_path / "x.pdf")]) == 0
    assert "orgchart: warning: PDF base-14" in capsys.readouterr().err


@pytest.mark.parametrize(
    "extra",
    [["--scale", "0"], ["--stack-leaves", "-1"], ["--max-width", "-5"], ["--bold-font", "x.ttf"]],
)
def test_cli_rejects_bad_options(extra: list[str]) -> None:
    with pytest.raises(SystemExit):
        main([str(EXAMPLES / "acme.csv"), *extra])


def test_cli_refuses_to_overwrite_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "org.csv"
    src.write_text("name\nA\n")
    assert main([str(src), "-o", str(src), "-f", "svg"]) == 1
    assert "refusing to overwrite" in capsys.readouterr().err
    assert src.read_text() == "name\nA\n"


def test_cli_stdin_to_stdout(
    monkeypatch: pytest.MonkeyPatch, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"name\nA\n")))
    assert main(["-", "-i", "csv", "-f", "pdf"]) == 0
    assert capsysbinary.readouterr().out.startswith(b"%PDF")


def test_cli_column_mapping(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "hr.csv"
    src.write_text(HR_EXPORT)
    args = [str(src), "-o", str(tmp_path / "x.svg")]
    for k, v in HR_COLUMNS.items():
        args += ["--column", f"{k}={v}"]
    assert main(args) == 0
    assert 'data-id="e2"' in (tmp_path / "x.svg").read_text()
    assert main([*args, "--column", "Reprots To=manager"]) == 1
    assert "hr.csv: column mapping: 'reprots_to' not found" in capsys.readouterr().err


@pytest.mark.parametrize("item", ["noequals", "=name", "Full Name="])
def test_cli_rejects_malformed_column(item: str) -> None:
    with pytest.raises(SystemExit):
        main([str(EXAMPLES / "acme.csv"), "--column", item])


def test_cli_stdin_requires_input_format() -> None:
    with pytest.raises(SystemExit):
        main(["-"])


def test_cli_input_format_overrides_suffix(tmp_path: Path) -> None:
    src = tmp_path / "org.txt"
    src.write_text("name\nA\n")
    assert main([str(src), "-i", "csv"]) == 0
    assert (tmp_path / "org.svg").exists()


def test_cli_reports_unwritable_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "missing-dir" / "x.svg"
    assert main([str(EXAMPLES / "acme.csv"), "-o", str(out)]) == 1
    assert "orgchart: error:" in capsys.readouterr().err


def test_cli_legacy_example_needs_its_encoding(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(EXAMPLES / "legacy-cp1252.csv"), "-o", "-"]) == 1
    assert "not valid UTF-8" in capsys.readouterr().err


# --- packaging ---------------------------------------------------------------


def test_runtime_dependencies_are_optional_extras() -> None:
    assert all("extra ==" in r for r in requires("orgchart") or [])
