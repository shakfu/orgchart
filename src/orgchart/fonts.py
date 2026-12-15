"""Font metrics for layout, and font subsetting for PDF embedding.

Without a font file, text is measured with Helvetica metrics, which match Arial
and the PDF base-14 fonts. A TrueType/OpenType file (``Style.font``) is
measured from its own tables and embedded in PDFs; that needs fontTools
(``pip install 'orgchart[fonts]'``). Text is not shaped: no kerning, ligatures
or complex-script reordering.
"""

from __future__ import annotations

import io
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

__all__ = ["HELVETICA", "HELVETICA_BOLD", "EmbeddedFont", "Metrics", "load_font"]

# Advance widths (1/1000 em) for ASCII 32..126, from Adobe's Helvetica AFMs.
_REGULAR_AFM = """
278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556
556 556 556 556 556 556 278 278 584 584 584 556 1015 667 667 722 722 667 611 778
722 278 500 667 556 833 722 778 667 778 722 667 611 722 667 944 667 667 611 278
278 278 469 556 333 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556
556 556 333 500 278 556 500 722 500 500 500 334 260 334 584
"""
_BOLD_AFM = """
278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278 556 556 556 556
556 556 556 556 556 556 333 333 584 584 584 611 975 722 722 722 722 667 611 778
722 278 556 722 611 833 722 778 667 778 722 667 611 722 667 944 667 667 611 333
278 333 584 556 333 556 611 556 611 556 333 611 611 278 278 556 278 889 611 611
611 611 389 556 333 611 556 778 556 556 500 389 280 389 584
"""


class Metrics(Protocol):
    @property
    def ascent(self) -> float:
        """Em fraction above the baseline."""

    @property
    def descent(self) -> float:
        """Em fraction below the baseline, positive."""

    def width(self, text: str, size: float) -> float: ...


@dataclass(frozen=True)
class _AfmMetrics:
    widths: tuple[int, ...]
    ascent: float = 0.718
    descent: float = 0.207

    def width(self, text: str, size: float) -> float:
        return sum(self._advance(c) for c in text) * size / 1000

    def _advance(self, char: str) -> int:
        o = ord(char)
        if 32 <= o <= 126:
            return self.widths[o - 32]
        if unicodedata.combining(char):
            return 0
        # CJK and other wide characters are one em; others get the average Latin width.
        return 1000 if unicodedata.east_asian_width(char) in ("W", "F") else 556


HELVETICA = _AfmMetrics(tuple(map(int, _REGULAR_AFM.split())))
HELVETICA_BOLD = _AfmMetrics(tuple(map(int, _BOLD_AFM.split())))


class EmbeddedFont:
    """A TrueType/OpenType font file: metrics, glyph ids, and subset bytes."""

    def __init__(self, path: str) -> None:
        try:
            from fontTools.ttLib import TTFont
        except ImportError as e:
            raise ImportError(
                "custom fonts require fontTools: pip install 'orgchart[fonts]'"
            ) from e
        self.path = path
        try:
            with open(path, "rb") as f:  # read once: lazy parsing would hold the file open
                self._data = f.read()
            self._tt: Any = TTFont(io.BytesIO(self._data), fontNumber=0, lazy=True)
            tt = self._tt
            self.upm: int = tt["head"].unitsPerEm
            self.ascent = tt["hhea"].ascent / self.upm
            self.descent = -tt["hhea"].descent / self.upm
            self._hmtx = tt["hmtx"]
        except OSError:
            raise
        except Exception as e:  # fontTools raises TTLibError, KeyError, struct.error, ...
            raise ValueError(f"{path}: not a usable TrueType/OpenType font ({e})") from e
        self.is_cff = "CFF " in tt
        self._cmap: dict[int, str] = tt.getBestCmap() or {}
        name = tt.get("name", None)
        self.family: str = str(name and name.getBestFamilyName() or "sans-serif")
        ps = (name and name.getDebugName(6)) or self.family
        self.postscript_name: str = "".join(c for c in ps if c.isalnum() or c in "-_") or "Font"

    def glyph(self, char: str) -> tuple[int, int]:
        """Return (glyph id, advance in font units); unmapped characters use .notdef."""
        gname = self._cmap.get(ord(char), ".notdef")
        return self._tt.getGlyphID(gname), self._hmtx[gname][0]

    def width(self, text: str, size: float) -> float:
        return sum(self.glyph(c)[1] for c in text) * size / self.upm

    def descriptor(self) -> dict[str, float]:
        """PDF font-descriptor numbers, in 1/1000 em."""
        tt, k = self._tt, 1000 / self.upm
        head, os2 = tt["head"], tt.get("OS/2", None)
        cap = getattr(os2, "sCapHeight", 0) or tt["hhea"].ascent
        return {
            "xmin": head.xMin * k,
            "ymin": head.yMin * k,
            "xmax": head.xMax * k,
            "ymax": head.yMax * k,
            "ascent": self.ascent * 1000,
            "descent": -self.descent * 1000,
            "cap": cap * k,
            "italic": float(tt["post"].italicAngle),
        }

    def subset(self, text: str) -> bytes:
        """Return a font file holding only the glyphs of *text*, with glyph ids kept."""
        from fontTools import subset
        from fontTools.ttLib import TTFont

        opts = subset.Options()
        opts.retain_gids = True
        opts.notdef_outline = True
        opts.layout_features = []
        opts.name_IDs = []
        font = TTFont(io.BytesIO(self._data), fontNumber=0)
        sub = subset.Subsetter(opts)
        sub.populate(unicodes={ord(c) for c in text})
        sub.subset(font)
        buf = io.BytesIO()
        font.save(buf)
        return buf.getvalue()


@lru_cache(maxsize=8)
def load_font(path: str) -> EmbeddedFont:
    return EmbeddedFont(path)
