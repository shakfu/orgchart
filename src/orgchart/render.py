"""SVG, PDF and PNG backends for a laid-out :class:`~orgchart.layout.Chart`.

SVG and PDF are written with the standard library. PNG needs Pillow
(``pip install 'orgchart[png]'``); embedding ``Style.font`` needs fontTools.
"""

from __future__ import annotations

import hashlib
import io
import unicodedata
import warnings
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from orgchart.fonts import EmbeddedFont, load_font
from orgchart.layout import Chart, Line, Style, Text, font_metrics

__all__ = ["FORMATS", "render", "save", "to_pdf", "to_png", "to_svg"]

FORMATS = ("svg", "pdf", "png")
_BOLD_ATTR = ' font-weight="bold"'
_DASH = (4.0, 3.0)  # dash, gap in points


def _rgb(color: str) -> tuple[int, int, int]:
    h = color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _n(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _font_family(style: Style) -> str:
    if style.font is None:
        return "Helvetica, Arial, sans-serif"
    return "'{}', sans-serif".format(load_font(style.font).family.replace("'", ""))


def to_svg(chart: Chart) -> str:
    """Return *chart* as an SVG document; ``Style.font`` is referenced by family name."""
    s = chart.style
    w, h = _n(chart.width), _n(chart.height)
    out = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" font-family={quoteattr(_font_family(s))}>'
        )
    ]
    if s.background:
        out.append(f'<rect width="100%" height="100%" fill="{s.background}"/>')
    for dashed in (False, True):
        dash = f' stroke-dasharray="{_n(_DASH[0])} {_n(_DASH[1])}"' if dashed else ""
        out.append(f'<g stroke="{s.line}" stroke-width="{_n(s.stroke_width)}"{dash}>')
        out += [
            f'<line x1="{_n(ln.x1)}" y1="{_n(ln.y1)}" x2="{_n(ln.x2)}" y2="{_n(ln.y2)}"/>'
            for ln in chart.lines
            if ln.dashed == dashed
        ]
        out.append("</g>")
    texts: dict[int, list[Text]] = {}
    for t in chart.texts:
        texts.setdefault(t.box, []).append(t)
    out.append(
        f'<g stroke="{s.stroke}" stroke-width="{_n(s.stroke_width)}" fill="{s.text}" '
        'text-anchor="middle">'
    )
    for i, b in enumerate(chart.boxes):
        p = b.person
        tip = " | ".join(x for x in (p.name, p.title, p.department) if x)
        out.append(f"<g data-id={_xml_attr(p.id)}><title>{_xml_text(tip)}</title>")
        out.append(
            f'<rect x="{_n(b.x)}" y="{_n(b.y)}" width="{_n(b.w)}" height="{_n(b.h)}" '
            f'fill="{b.fill}"/>'
        )
        out += [
            f'<text x="{_n(t.x)}" y="{_n(t.y)}" font-size="{_n(t.size)}" stroke="none"'
            f"{_BOLD_ATTR if t.bold else ''}>{_xml_text(t.text)}</text>"
            for t in texts.get(i, [])
        ]
        out.append("</g>")
    out.append("</g></svg>\n")
    return "\n".join(out)


def _xml_safe(text: str) -> str:
    """Drop characters XML 1.0 forbids; the loaders already do, library callers may not."""
    return "".join(
        c
        for c in text
        if c in "\t\n\r"
        or (unicodedata.category(c) not in ("Cc", "Cs") and c not in "\ufffe\uffff")
    )


def _xml_text(text: str) -> str:
    return escape(_xml_safe(text))


def _xml_attr(text: str) -> str:
    return quoteattr(_xml_safe(text))


def _pdf_literal(text: str) -> bytes:
    raw = text.encode("cp1252", errors="replace")
    return b"(" + raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


def _pdf_stream(data: bytes, extra: str = "") -> bytes:
    z = zlib.compress(data)
    head = f"<< /Length {len(z)} /Filter /FlateDecode{extra} >>\nstream\n"
    return head.encode() + z + b"\nendstream"


def _to_unicode(pairs: dict[int, str]) -> bytes:
    """ToUnicode CMap mapping glyph ids back to text, so PDF text can be copied."""
    items = sorted(pairs.items())
    body = []
    for i in range(0, len(items), 100):  # bfchar blocks hold at most 100 entries
        chunk = items[i : i + 100]
        body.append(f"{len(chunk)} beginbfchar")
        body += [f"<{g:04X}> <{c.encode('utf-16-be').hex().upper()}>" for g, c in chunk]
        body.append("endbfchar")
    return "\n".join(
        [
            "/CIDInit /ProcSet findresource begin 12 dict begin begincmap",
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
            "/CMapName /Adobe-Identity-UCS def /CMapType 2 def",
            "1 begincodespacerange <0000> <FFFF> endcodespacerange",
            *body,
            "endcmap CMapName currentdict /CMap defineresource pop end end",
        ]
    ).encode()


def _embed(font: EmbeddedFont, text: str, add: Callable[[bytes], int]) -> int:
    """Add a Type0 font holding the glyphs of *text*; return its object number."""
    glyphs = {c: font.glyph(c) for c in sorted(set(text))}
    # Subset fonts are named TAG+Name, TAG being six capitals unique to the subset.
    digest = hashlib.sha256(f"{font.path}\0{text}".encode()).digest()
    name = "".join(chr(65 + b % 26) for b in digest[:6]) + "+" + font.postscript_name
    data = font.subset(text)
    ff = "FontFile3" if font.is_cff else "FontFile2"
    extra = " /Subtype /OpenType" if font.is_cff else f" /Length1 {len(data)}"
    file_obj = add(_pdf_stream(data, extra))
    d = font.descriptor()
    desc = add(
        f"<< /Type /FontDescriptor /FontName /{name} /Flags 32 "
        f"/FontBBox [{_n(d['xmin'])} {_n(d['ymin'])} {_n(d['xmax'])} {_n(d['ymax'])}] "
        f"/ItalicAngle {_n(d['italic'])} /Ascent {_n(d['ascent'])} /Descent {_n(d['descent'])} "
        f"/CapHeight {_n(d['cap'])} /StemV 80 /{ff} {file_obj} 0 R >>".encode()
    )
    advances = {gid: adv for gid, adv in glyphs.values()}
    widths = " ".join(f"{g} [{_n(a * 1000 / font.upm)}]" for g, a in sorted(advances.items()))
    subtype = "CIDFontType0" if font.is_cff else "CIDFontType2 /CIDToGIDMap /Identity"
    cid = add(
        f"<< /Type /Font /Subtype /{subtype} /BaseFont /{name} "
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
        f"/FontDescriptor {desc} 0 R /W [{widths}] >>".encode()
    )
    cmap = add(_pdf_stream(_to_unicode({g: c for c, (g, _) in glyphs.items() if g})))
    return add(
        f"<< /Type /Font /Subtype /Type0 /BaseFont /{name} /Encoding /Identity-H "
        f"/DescendantFonts [{cid} 0 R] /ToUnicode {cmap} 0 R >>".encode()
    )


def to_pdf(chart: Chart) -> bytes:
    """Return *chart* as a single-page PDF.

    Without ``Style.font`` the base-14 Helvetica fonts are used; they cover
    cp1252 only, and other characters become ``?`` with a warning. With it, the
    font is subset and embedded, covering every character it has a glyph for.
    """
    s, H = chart.style, chart.height
    regular, bold = font_metrics(s)

    def rgb(color: str, op: str) -> str:
        return " ".join(_n(c / 255) for c in _rgb(color)) + f" {op}"

    ops: list[bytes] = []
    if s.background:
        ops.append(f"{rgb(s.background, 'rg')} 0 0 {_n(chart.width)} {_n(H)} re f".encode())
    ops.append(f"{_n(s.stroke_width)} w {rgb(s.line, 'RG')}".encode())
    for ln in chart.lines:
        dash = f"[{_n(_DASH[0])} {_n(_DASH[1])}] 0 d" if ln.dashed else "[] 0 d"
        ops.append(f"{dash} {_n(ln.x1)} {_n(H - ln.y1)} m {_n(ln.x2)} {_n(H - ln.y2)} l S".encode())
    ops.append(f"[] 0 d {rgb(s.stroke, 'RG')}".encode())
    ops += [
        f"{rgb(b.fill, 'rg')} {_n(b.x)} {_n(H - b.y - b.h)} {_n(b.w)} {_n(b.h)} re B".encode()
        for b in chart.boxes
    ]
    ops.append(f"{rgb(s.text, 'rg')} BT".encode())
    lossy = False
    for t in chart.texts:
        met = bold if t.bold else regular
        x = t.x - met.width(t.text, t.size) / 2
        if isinstance(met, EmbeddedFont):
            shown = b"<" + "".join(f"{met.glyph(c)[0]:04x}" for c in t.text).encode() + b">"
        else:
            try:
                t.text.encode("cp1252")
            except UnicodeEncodeError:
                lossy = True
            shown = _pdf_literal(t.text)
        font = "/F2" if t.bold else "/F1"
        ops.append(
            f"{font} {_n(t.size)} Tf 1 0 0 1 {_n(x)} {_n(H - t.y)} Tm ".encode() + shown + b" Tj"
        )
    ops.append(b"ET")
    if lossy:
        warnings.warn(
            "PDF base-14 fonts cover cp1252 only; other characters were replaced by '?'. "
            "Set Style.font to embed a font that has them.",
            stacklevel=2,
        )

    objects: list[bytes] = [b"", b""]  # catalog and page tree, filled in below

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    if isinstance(regular, EmbeddedFont) and isinstance(bold, EmbeddedFont):
        used = {False: "", True: ""}
        for t in chart.texts:
            used[t.bold] += t.text
        if bold is regular:
            f1 = f2 = _embed(regular, used[False] + used[True], add)
        else:
            f1, f2 = _embed(regular, used[False], add), _embed(bold, used[True], add)
    else:
        base14 = "<< /Type /Font /Subtype /Type1 /BaseFont /{} /Encoding /WinAnsiEncoding >>"
        f1 = add(base14.format("Helvetica").encode())
        f2 = add(base14.format("Helvetica-Bold").encode())
    content = add(_pdf_stream(b"\n".join(ops)))
    page = add(
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_n(chart.width)} {_n(H)}] "
        f"/Resources << /Font << /F1 {f1} 0 R /F2 {f2} 0 R >> >> /Contents {content} 0 R >>".encode()
    )
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{page} 0 R] /Count 1 >>".encode()

    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n".encode()
    out += f"startxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


# Arial shares Helvetica's metrics, so box sizes fit; DejaVu is the Linux fallback.
_FONTS = {
    False: ("Arial.ttf", "arial.ttf", "DejaVuSans.ttf"),
    True: ("Arial Bold.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"),
}


def _png_font(style: Style, size: float, bold: bool) -> Any:
    from PIL import ImageFont

    if style.font is not None:
        return ImageFont.truetype((bold and style.bold_font) or style.font, size)
    for name in _FONTS[bold]:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _dashes(ln: Line, scale: float) -> list[tuple[float, float, float, float]]:
    """Split a line into dash segments, in pixels."""
    dx, dy = (ln.x2 - ln.x1) * scale, (ln.y2 - ln.y1) * scale
    length = (dx * dx + dy * dy) ** 0.5
    if not ln.dashed or length == 0:
        return [(ln.x1 * scale, ln.y1 * scale, ln.x2 * scale, ln.y2 * scale)]
    on, period = _DASH[0] * scale, (_DASH[0] + _DASH[1]) * scale
    x0, y0, ux, uy = ln.x1 * scale, ln.y1 * scale, dx / length, dy / length
    out = []
    pos = 0.0
    while pos < length:
        end = min(pos + on, length)
        out.append((x0 + ux * pos, y0 + uy * pos, x0 + ux * end, y0 + uy * end))
        pos += period
    return out


def to_png(chart: Chart, scale: float = 2.0) -> bytes:
    """Return *chart* as PNG at *scale* pixels per point. Requires Pillow."""
    try:
        from PIL import Image, ImageDraw
    except ImportError as e:
        raise ImportError("PNG output requires Pillow: pip install 'orgchart[png]'") from e
    s = chart.style
    size = (max(1, round(chart.width * scale)), max(1, round(chart.height * scale)))
    bg = (*_rgb(s.background), 255) if s.background else (0, 0, 0, 0)
    img = Image.new("RGBA", size, bg)
    draw = ImageDraw.Draw(img)
    sw = max(1, round(s.stroke_width * scale))
    for ln in chart.lines:
        for x1, y1, x2, y2 in _dashes(ln, scale):
            draw.line([(x1, y1), (x2, y2)], fill=_rgb(s.line), width=sw)
    for b in chart.boxes:
        rect = (b.x * scale, b.y * scale, (b.x + b.w) * scale, (b.y + b.h) * scale)
        draw.rectangle(rect, fill=_rgb(b.fill), outline=_rgb(s.stroke), width=sw)
    fonts: dict[tuple[float, bool], Any] = {}
    for t in chart.texts:
        key = (t.size * scale, t.bold)
        if key not in fonts:
            fonts[key] = _png_font(s, *key)
        pos = (t.x * scale, t.y * scale)
        draw.text(pos, t.text, fill=_rgb(s.text), font=fonts[key], anchor="ms")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def render(chart: Chart, fmt: str, scale: float = 2.0) -> bytes:
    """Return *chart* encoded as ``"svg"``, ``"pdf"`` or ``"png"``."""
    fmt = fmt.lower()
    if fmt == "svg":
        return to_svg(chart).encode("utf-8")
    if fmt == "pdf":
        return to_pdf(chart)
    if fmt == "png":
        return to_png(chart, scale)
    raise ValueError(f"unsupported output format {fmt!r}; choose from {', '.join(FORMATS)}")


def save(chart: Chart, path: str | Path, fmt: str | None = None, scale: float = 2.0) -> None:
    """Write *chart* to *path*; *fmt* defaults to the file extension."""
    path = Path(path)
    data = render(chart, fmt or path.suffix.lstrip("."), scale)
    path.write_bytes(data)
