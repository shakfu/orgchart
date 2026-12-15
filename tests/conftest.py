"""Shared fixtures: tiny generated fonts, so tests need no system fonts."""

from __future__ import annotations

from pathlib import Path

import pytest

# (unicode, glyph name, advance); outlines are plain rectangles.
GLYPHS = [(None, ".notdef", 500), (0x20, "space", 250), (0x41, "A", 600), (0x6F22, "uni6F22", 1000)]


def build_font(path: Path, cff: bool) -> Path:
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    names = [g[1] for g in GLYPHS]
    fb = FontBuilder(1000, isTTF=not cff)
    fb.setupGlyphOrder(names)
    fb.setupCharacterMap({u: n for u, n, _ in GLYPHS if u is not None})

    def draw(pen: object, name: str) -> None:
        if name != "space":
            pen.moveTo((50, 0))  # type: ignore[attr-defined]
            pen.lineTo((50, 700))  # type: ignore[attr-defined]
            pen.lineTo((450, 700))  # type: ignore[attr-defined]
            pen.lineTo((450, 0))  # type: ignore[attr-defined]
            pen.closePath()  # type: ignore[attr-defined]

    if cff:
        charstrings = {}
        for _, n, adv in GLYPHS:
            pen = T2CharStringPen(adv, None)
            draw(pen, n)
            charstrings[n] = pen.getCharString()
        fb.setupCFF("TestCFF-Regular", {"FullName": "Test CFF"}, charstrings, {})
    else:
        glyphs = {}
        for _, n, _ in GLYPHS:
            tpen = TTGlyphPen(None)
            draw(tpen, n)
            glyphs[n] = tpen.glyph()
        fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics({n: (adv, 50) for _, n, adv in GLYPHS})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    family = "Test CFF" if cff else "Test Sans"
    fb.setupNameTable(
        {
            "familyName": family,
            "styleName": "Regular",
            "psName": family.replace(" ", "") + "-Regular",
        }
    )
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    fb.setupPost()
    fb.save(str(path))
    return path


@pytest.fixture(scope="session")
def ttf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    pytest.importorskip("fontTools")
    return build_font(tmp_path_factory.mktemp("fonts") / "test.ttf", cff=False)


@pytest.fixture(scope="session")
def otf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    pytest.importorskip("fontTools")
    return build_font(tmp_path_factory.mktemp("fonts") / "test.otf", cff=True)
