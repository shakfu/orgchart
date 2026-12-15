"""Tests for orgchart."""

from __future__ import annotations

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
    p.write_bytes("﻿name,manager\nAda,\nBob,Ada\n".encode())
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
    assert len(root.findall(f"{ns}g/{ns}rect")) == len(chart.boxes)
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
    chart = orgchart.layout(orgchart.from_records([{"name": "漢"}]))
    with pytest.warns(UserWarning, match="cp1252"):
        pdf = orgchart.to_pdf(chart)
    assert b"(?) Tj" in pdf_content(pdf)


@pytest.mark.parametrize("kind", ["ttf", "otf"])
def test_pdf_embeds_subset_font(kind: str, request: pytest.FixtureRequest) -> None:
    font = str(request.getfixturevalue(kind))
    roots = orgchart.from_records([{"name": "A 漢", "title": "A"}])
    chart = orgchart.layout(roots, orgchart.Style(font=font))
    pdf = orgchart.to_pdf(chart)
    check_pdf_xref(pdf)
    assert b"/Subtype /Type0" in pdf and b"/Encoding /Identity-H" in pdf
    if kind == "ttf":
        assert b"/FontFile2" in pdf and b"/CIDFontType2" in pdf
    else:
        assert b"/FontFile3" in pdf and b"/Subtype /OpenType" in pdf
    gid = {"A": 2, " ": 1, "漢": 3}
    shown = "".join(f"{gid[c]:04x}" for c in "A 漢").encode()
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


# --- packaging ---------------------------------------------------------------


def test_runtime_dependencies_are_optional_extras() -> None:
    assert all("extra ==" in r for r in requires("orgchart") or [])
