"""Tidy tree layout producing backend-neutral drawing primitives.

Positions are computed on two axes, *breadth* (along a row of siblings) and
*depth* (manager to report), then mapped to x/y by ``Style.orientation``.
Every box has the same depth extent, so levels sit at a fixed pitch.
"""

from __future__ import annotations

import bisect
import heapq
import itertools
import math
from collections.abc import Iterator
from dataclasses import dataclass, field

from orgchart.fonts import HELVETICA, HELVETICA_BOLD, Metrics, load_font
from orgchart.model import Person

__all__ = ["Box", "Chart", "Line", "Style", "Text", "font_metrics", "layout", "wrap"]


@dataclass(frozen=True)
class Style:
    """Sizes in points; colors as ``#rgb``/``#rrggbb``.

    ``orientation`` is ``"tb"`` (top to bottom) or ``"lr"`` (left to right).
    ``max_width`` caps box width by wrapping text at spaces; 0 disables it.
    ``stack_leaves`` stacks a manager's reports in two columns beside a
    vertical connector line when all of them are leaves and there are at least
    this many; 0 disables it.
    ``root_gap`` separates unconnected trees. Departments take fills from
    ``palette`` in order of first appearance; a person's ``color`` overrides.
    ``font``/``bold_font`` are TrueType/OpenType paths, measured and embedded
    in PDFs; they need fontTools. ``bold_font`` defaults to ``font``.
    """

    name_size: float = 12
    title_size: float = 10
    pad_x: float = 10
    pad_y: float = 8
    min_width: float = 90
    max_width: float = 220
    sibling_gap: float = 16
    level_gap: float = 36
    margin: float = 20
    orientation: str = "tb"
    stack_leaves: int = 0
    fill: str = "#ffffff"
    stroke: str = "#333333"
    line: str = "#666666"
    text: str = "#111111"
    background: str | None = "#ffffff"
    stroke_width: float = 1
    root_gap: float = 48
    palette: tuple[str, ...] = (
        "#dbeafe",
        "#ffedd5",
        "#dcfce7",
        "#fee2e2",
        "#ccfbf1",
        "#fef9c3",
        "#f3e8ff",
        "#fce7f3",
        "#ecfccb",
        "#cffafe",
    )
    font: str | None = None
    bold_font: str | None = None


@dataclass(frozen=True)
class Box:
    x: float
    y: float
    w: float
    h: float
    fill: str
    person: Person


@dataclass(frozen=True)
class Line:
    x1: float
    y1: float
    x2: float
    y2: float
    dashed: bool = False


@dataclass(frozen=True)
class Text:
    """Single line of text, horizontally centred on ``x``; ``y`` is the baseline."""

    x: float
    y: float
    text: str
    size: float
    bold: bool
    box: int = -1  # index into Chart.boxes


@dataclass
class Chart:
    width: float
    height: float
    style: Style
    boxes: list[Box] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    texts: list[Text] = field(default_factory=list)


def font_metrics(style: Style) -> tuple[Metrics, Metrics]:
    """Return (regular, bold) metrics for *style*."""
    if style.font is None:
        return HELVETICA, HELVETICA_BOLD
    regular = load_font(style.font)
    return regular, load_font(style.bold_font) if style.bold_font else regular


def wrap(text: str, metrics: Metrics, size: float, limit: float) -> list[str]:
    """Break *text* at spaces into lines no wider than *limit*, where words allow."""
    lines: list[str] = []
    for word in text.split():
        if lines and metrics.width(f"{lines[-1]} {word}", size) <= limit:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


# Per-level (low, high) breadth extents of a subtree, relative to its root's centre.
_Contour = list[tuple[float, float]]
_Seg = tuple[float, float, float, float]  # b1, d1, b2, d2


def _pack_left(contours: list[_Contour], gap: float) -> list[float]:
    """Place contours in order, each as close to the previous ones as *gap* allows."""
    shifts: list[float] = []
    right: list[float] = []  # rightmost edge so far, per level
    for cont in contours:
        common = min(len(right), len(cont))
        shift = max((right[d] - cont[d][0] + gap for d in range(common)), default=0.0)
        for d, (_, hi) in enumerate(cont):
            if d < len(right):
                right[d] = hi + shift
            else:
                right.append(hi + shift)
        shifts.append(shift)
    return shifts


def _pack(contours: list[_Contour], gap: float) -> tuple[list[float], _Contour]:
    """Return sibling offsets and their merged contour.

    Offsets average a left-to-right and a right-to-left packing. Both satisfy
    every pairwise separation and span the same width, so the mean does too,
    and small subtrees between large ones end up centred in the free space.
    """
    if not contours:
        return [], []
    if len(contours) == 1:  # a single report: nothing to pack, and no copy for long chains
        return [0.0], contours[0]
    left = _pack_left(contours, gap)
    mirrored = [[(-hi, -lo) for lo, hi in c] for c in reversed(contours)]
    right = [-s for s in reversed(_pack_left(mirrored, gap))]
    shifts = [(lo + r - right[0]) / 2 for lo, r in zip(left, right)]
    merged: _Contour = []
    for cont, sh in zip(contours, shifts):
        for d, (lo, hi) in enumerate(cont):
            if d < len(merged):
                merged[d] = (min(merged[d][0], lo + sh), max(merged[d][1], hi + sh))
            else:
                merged.append((lo + sh, hi + sh))
    return shifts, merged


_Pt = tuple[float, float]


def _hits(p: _Pt, q: _Pt, box: Box, pad: float) -> bool:
    """Whether segment p-q enters *box* grown by *pad* (Liang-Barsky clipping)."""
    t0, t1 = 0.0, 1.0
    dx, dy = q[0] - p[0], q[1] - p[1]
    for den, num in (
        (-dx, p[0] - (box.x - pad)),
        (dx, box.x + box.w + pad - p[0]),
        (-dy, p[1] - (box.y - pad)),
        (dy, box.y + box.h + pad - p[1]),
    ):
        if den == 0:
            if num < 0:
                return False
        elif den < 0:
            t0 = max(t0, num / den)
        else:
            t1 = min(t1, num / den)
    return t0 < t1


def _anchor(box: Box, side: str, toward: _Pt) -> _Pt:
    """Point on *side* of *box*, a quarter of the side off centre toward *toward*.

    The offset keeps dashes off the solid connectors, which meet sides at centre.
    """
    cx, cy = box.x + box.w / 2, box.y + box.h / 2
    if side in ("top", "bottom"):
        x = cx + math.copysign(box.w / 4, toward[0] - cx) if toward[0] != cx else cx
        return x, box.y if side == "top" else box.y + box.h
    y = cy + math.copysign(box.h / 4, toward[1] - cy) if toward[1] != cy else cy
    return box.x if side == "left" else box.x + box.w, y


def _swap(box: Box) -> Box:
    return Box(box.y, box.x, box.h, box.w, box.fill, box.person)


def _cost(path: list[_Pt], gap: float) -> float:
    """Path length plus a penalty per bend."""
    length = sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in itertools.pairwise(path))
    return length + 8 * gap * (len(path) - 2)


def _outward(values: list[float], lo: float, hi: float) -> Iterator[float]:
    """Yield sorted *values* inside [lo, hi] first, then by distance outside it."""
    i, j = bisect.bisect_left(values, lo), bisect.bisect_right(values, hi)
    yield from values[i:j]
    left, right = i - 1, j
    while left >= 0 or right < len(values):
        dl = lo - values[left] if left >= 0 else math.inf
        dr = values[right] - hi if right < len(values) else math.inf
        if dl <= dr:
            yield values[left]
            left -= 1
        else:
            yield values[right]
            right += 1


_Candidate = tuple[float, list[_Pt]]


def _channel_paths(
    a: Box, b: Box, boxes: list[Box], gap: float
) -> tuple[list[Iterator[_Candidate]], list[list[_Pt]]]:
    """Streams of (cost, path) for paths that leave and enter through top/bottom sides.

    Three segments: down or up to a horizontal channel, across, into *b*.
    Five segments: to a channel beside *a*'s row, across to a vertical lane,
    along it to a channel beside *b*'s row, across, into *b*. Channels lie 1,
    1.5 or 2 *gap* outside box edges, so several dashed lines can share a gap
    side by side; lanes lie 1 *gap* out. Each stream visits channels or lanes
    outward from the span between the two boxes, so it is roughly cheapest first.
    Also returns the five-segment paths along the two outermost lanes, which are
    the most expensive but rarely blocked.
    """
    tracks = (1.0, 1.5, 2.0)
    ys = sorted({y for o in boxes for k in tracks for y in (o.y - k * gap, o.y + o.h + k * gap)})
    xs = sorted({x for o in boxes for x in (o.x - gap, o.x + o.w + gap)})
    ca, cb = (a.x + a.w / 2, a.y + a.h / 2), (b.x + b.w / 2, b.y + b.h / 2)

    def exit_to(box: Box, y: float, toward: _Pt) -> _Pt | None:
        if box.y <= y <= box.y + box.h:
            return None
        return _anchor(box, "bottom" if y > box.y else "top", toward)

    def three() -> Iterator[_Candidate]:
        for y in _outward(ys, *sorted((ca[1], cb[1]))):
            pa, pb = exit_to(a, y, (cb[0], y)), exit_to(b, y, (ca[0], y))
            if pa and pb:
                path = [pa, (pa[0], y), (pb[0], y), pb]
                yield _cost(path, gap), path

    def via_lane(y1: float, y2: float, x: float) -> list[_Pt] | None:
        pa, pb = exit_to(a, y1, (x, y1)), exit_to(b, y2, (x, y2))
        if pa and pb:
            return [pa, (pa[0], y1), (x, y1), (x, y2), (pb[0], y2), pb]
        return None

    def five(y1: float, y2: float) -> Iterator[_Candidate]:
        for x in _outward(xs, *sorted((ca[0], cb[0]))):
            path = via_lane(y1, y2, x)
            if path:
                yield _cost(path, gap), path

    def near(box: Box) -> tuple[float, ...]:
        return box.y - gap, box.y + box.h + gap, box.y - 2 * gap, box.y + box.h + 2 * gap

    combos = [(y1, y2) for y1 in near(a) for y2 in near(b)]
    outer = [via_lane(y1, y2, x) for y1, y2 in combos for x in (xs[0], xs[-1])]
    return [three()] + [five(y1, y2) for y1, y2 in combos], [p for p in outer if p]


class _BoxIndex:
    """Uniform grid of boxes, so a segment is tested only against nearby boxes."""

    def __init__(self, boxes: list[Box]) -> None:
        self.cell = max(1.0, max((max(b.w, b.h) for b in boxes), default=1.0))
        self.cells: dict[tuple[int, int], list[Box]] = {}
        for b in boxes:
            for key in self._keys(b.x, b.y, b.x + b.w, b.y + b.h):
                self.cells.setdefault(key, []).append(b)

    def _keys(self, x0: float, y0: float, x1: float, y1: float) -> Iterator[tuple[int, int]]:
        c = self.cell
        for i in range(math.floor(x0 / c), math.floor(x1 / c) + 1):
            for j in range(math.floor(y0 / c), math.floor(y1 / c) + 1):
                yield i, j

    def hits(self, p: _Pt, q: _Pt, pad: float, skip: tuple[Box, Box]) -> bool:
        x0, x1 = sorted((p[0], q[0]))
        y0, y1 = sorted((p[1], q[1]))
        seen: set[int] = set()
        for key in self._keys(x0 - pad, y0 - pad, x1 + pad, y1 + pad):
            for b in self.cells.get(key, ()):
                if id(b) not in seen and b is not skip[0] and b is not skip[1]:
                    seen.add(id(b))
                    if _hits(p, q, b, pad):
                        return True
        return False


class _SegIndex:
    """Axis-aligned segments already drawn, to keep new dashed lines off them."""

    def __init__(self, cell: float) -> None:
        self.cell = cell
        self.cells: dict[tuple[int, int], list[tuple[float, float, float, float]]] = {}

    def _keys(self, x0: float, y0: float, x1: float, y1: float) -> Iterator[tuple[int, int]]:
        c = self.cell
        for i in range(math.floor(x0 / c), math.floor(x1 / c) + 1):
            for j in range(math.floor(y0 / c), math.floor(y1 / c) + 1):
                yield i, j

    def add(self, p: _Pt, q: _Pt) -> None:
        seg = (min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1]))
        if seg[0] == seg[2] or seg[1] == seg[3]:  # diagonals cannot run along anything
            for key in self._keys(*seg):
                self.cells.setdefault(key, []).append(seg)

    def runs_along(self, p: _Pt, q: _Pt, tol: float) -> bool:
        """Whether p-q is parallel to, within *tol* of, and overlapping a stored segment."""
        x0, x1 = sorted((p[0], q[0]))
        y0, y1 = sorted((p[1], q[1]))
        flat, upright = y1 - y0 < 1e-9, x1 - x0 < 1e-9
        for key in self._keys(x0 - tol, y0 - tol, x1 + tol, y1 + tol):
            for sx0, sy0, sx1, sy1 in self.cells.get(key, ()):
                along_x = flat and sy1 - sy0 < 1e-9 and abs(sy0 - y0) < tol
                along_y = upright and sx1 - sx0 < 1e-9 and abs(sx0 - x0) < tol
                if (along_x and min(x1, sx1) - max(x0, sx0) > tol) or (
                    along_y and min(y1, sy1) - max(y0, sy0) > tol
                ):
                    return True
        return False


def _route(
    a: Box, b: Box, boxes: list[Box], gap: float, index: _BoxIndex, drawn: _SegIndex
) -> list[_Pt]:
    """Polyline from *a* to *b* that avoids every other box, where one exists.

    Tries the straight segment between facing sides if it is axis-aligned,
    then orthogonal paths in roughly increasing length plus a penalty per bend.
    A path must also not run along a line in *drawn*; if none of the cheapest
    candidates qualifies, that rule is dropped. Falls back to the straight
    segment.
    """
    ca, cb = (a.x + a.w / 2, a.y + a.h / 2), (b.x + b.w / 2, b.y + b.h / 2)

    # Candidates share many segments (each exit and entry, for a start), so cache per segment.
    blocked: dict[tuple[_Pt, _Pt], bool] = {}
    overlaps: dict[tuple[_Pt, _Pt], bool] = {}

    def seg_ok(p: _Pt, q: _Pt, strict: bool) -> bool:
        if (p, q) not in blocked:
            blocked[p, q] = index.hits(p, q, gap / 2, (a, b))
        if blocked[p, q] or not strict:
            return not blocked[p, q]
        if (p, q) not in overlaps:
            overlaps[p, q] = drawn.runs_along(p, q, gap / 2)
        return not overlaps[p, q]

    def clear(path: list[_Pt], strict: bool = True) -> bool:
        return all(seg_ok(p, q, strict) for p, q in itertools.pairwise(path))

    if a.y + a.h <= b.y or b.y + b.h <= a.y:
        up, down = (a, b) if a.y < b.y else (b, a)
        straight = [
            _anchor(up, "bottom", cb if up is a else ca),
            _anchor(down, "top", ca if down is b else cb),
        ]
    else:
        lt, rt = (a, b) if a.x < b.x else (b, a)
        straight = [
            _anchor(lt, "right", cb if lt is a else ca),
            _anchor(rt, "left", ca if rt is b else cb),
        ]
    (x1, y1), (x2, y2) = straight
    # A diagonal crosses the solid connectors at odd angles; take it only as a fallback.
    if (abs(x1 - x2) < 1e-9 or abs(y1 - y2) < 1e-9) and clear(straight):
        return straight

    def unswap(path: list[_Pt]) -> list[_Pt]:
        return [(y, x) for x, y in path]

    swapped_boxes = [_swap(o) for o in boxes]

    def candidates() -> Iterator[_Candidate]:
        streams, _ = _channel_paths(a, b, boxes, gap)
        swapped, _ = _channel_paths(_swap(a), _swap(b), swapped_boxes, gap)
        streams += [((c, unswap(path)) for c, path in stream) for stream in swapped]
        return heapq.merge(*streams, key=lambda cp: cp[0])

    # Each pass examines a bounded number of the cheapest candidates, so a dotted
    # line with no clear path cannot scan every channel of a large chart.
    for strict in (True, False):
        for _, path in itertools.islice(candidates(), _MAX_CANDIDATES):
            if clear(path, strict):
                return path
    outer = _channel_paths(a, b, boxes, gap)[1]
    outer += map(unswap, _channel_paths(_swap(a), _swap(b), swapped_boxes, gap)[1])
    outer.sort(key=lambda path: _cost(path, gap))
    return next((path for path in outer if clear(path, strict=False)), straight)


_MAX_CANDIDATES = 4000


def layout(roots: list[Person], style: Style | None = None) -> Chart:
    """Lay out the forest *roots*; return the positioned chart."""
    s = style or Style()
    if s.orientation not in ("tb", "lr"):
        raise ValueError(f"orientation must be 'tb' or 'lr', got {s.orientation!r}")
    regular, bold = font_metrics(s)
    name_lh, title_lh = s.name_size * 1.2, s.title_size * 1.2
    limit = s.max_width - 2 * s.pad_x if s.max_width > 0 else math.inf
    everyone = [p for r in roots for p in r.walk()]

    lines_of: dict[int, tuple[list[str], list[str]]] = {}
    natural: dict[int, tuple[float, float]] = {}  # id -> (width, height)
    for p in everyone:
        nl = wrap(p.name, bold, s.name_size, limit)
        tl = wrap(p.title, regular, s.title_size, limit)
        widths = [bold.width(t, s.name_size) for t in nl]
        widths += [regular.width(t, s.title_size) for t in tl]
        lines_of[id(p)] = nl, tl
        natural[id(p)] = (
            max(s.min_width, max(widths) + 2 * s.pad_x),
            2 * s.pad_y + len(nl) * name_lh + len(tl) * title_lh,
        )

    tb = s.orientation == "tb"
    depth_ext = max((wh[1 if tb else 0] for wh in natural.values()), default=0.0)

    def breadth(p: Person) -> float:
        return natural[id(p)][0 if tb else 1]

    pitch = depth_ext + s.level_gap  # level to level
    row_pitch = depth_ext + s.sibling_gap  # stacked row to stacked row
    stub = s.sibling_gap
    rel: dict[int, tuple[float, float]] = {}  # id -> (breadth centre, depth top) vs manager
    segs: dict[int, list[_Seg]] = {}

    def levels_through(end: float) -> int:
        """Index of the first level clear of content ending at depth *end*."""
        return math.ceil((end + s.level_gap) / pitch - 1e-9)

    def stack(people: list[Person], start: float, out: list[_Seg]) -> tuple[float, float, float]:
        """Two columns either side of the connector; return (low, high, deepest stub)."""
        lo = hi = deepest = 0.0
        for i, c in enumerate(people):
            row, side = divmod(i, 2)
            half = breadth(c) / 2
            centre = stub + half if side else -stub - half
            top = start + row * row_pitch
            rel[id(c)] = (centre, top)
            deepest = top + depth_ext / 2
            out.append((0.0, deepest, stub if side else -stub, deepest))
            lo, hi = min(lo, centre - half), max(hi, centre + half)
        return lo, hi, deepest

    def stack_end(start: float, n: int) -> float:
        return start + (n + 1) // 2 * row_pitch - s.sibling_gap

    contours: dict[int, _Contour] = {}

    def place(p: Person) -> _Contour:
        """Contour of *p*'s subtree; its reports' contours must already be known."""
        half = breadth(p) / 2
        cont: _Contour = [(-half, half)]
        out: list[_Seg] = []
        spine = 0.0
        level = 1
        if p.assistants:
            lo, hi, spine = stack(p.assistants, pitch, out)
            level = levels_through(stack_end(pitch, len(p.assistants)))
            cont += [(lo, hi)] * (level - 1)
        reports = p.reports
        leaves = not any(c.reports or c.assistants for c in reports)
        if reports and leaves and 0 < s.stack_leaves <= len(reports):
            start = level * pitch
            lo, hi, spine = stack(reports, start, out)
            cont += [(lo, hi)] * (levels_through(stack_end(start, len(reports))) - level)
        elif reports:
            shifts, merged = _pack([contours.pop(id(c)) for c in reports], s.sibling_gap)
            mid = (shifts[0] + shifts[-1]) / 2
            top = level * pitch
            spine = top - s.level_gap / 2
            if len(reports) > 1:
                out.append((shifts[0] - mid, spine, shifts[-1] - mid, spine))
            for c, sh in zip(reports, shifts):
                rel[id(c)] = (sh - mid, top)
                out.append((sh - mid, spine, sh - mid, top))
            cont += [(lo - mid, hi - mid) for lo, hi in merged]
        if spine:
            out.append((0.0, depth_ext, 0.0, spine))
        segs[id(p)] = out
        return cont

    # Reverse pre-order visits reports before managers, without recursion.
    for p in reversed(everyone):
        contours[id(p)] = place(p)
    shifts, _ = _pack([contours[id(r)] for r in roots], s.root_gap)
    placed: list[tuple[float, float, Person]] = []  # (breadth low, depth top, person)
    all_segs: list[_Seg] = []
    todo = [(r, sh, 0.0) for r, sh in reversed(list(zip(roots, shifts)))]
    while todo:  # pre-order, so boxes are listed manager first, left to right
        p, b, d = todo.pop()
        placed.append((b - breadth(p) / 2, d, p))
        all_segs.extend((b + b1, d + d1, b + b2, d + d2) for b1, d1, b2, d2 in segs[id(p)])
        for c in reversed((*p.assistants, *p.reports)):
            cb, cd = rel[id(c)]
            todo.append((c, b + cb, d + cd))

    m = s.margin
    min_b = min((bl for bl, _, _ in placed), default=0.0)
    span_b = max((bl + breadth(p) for bl, _, p in placed), default=0.0) - min_b + 2 * m
    span_d = max((d + depth_ext for _, d, _ in placed), default=0.0) + 2 * m

    def xy(b: float, d: float) -> tuple[float, float]:
        b, d = b - min_b + m, d + m
        return (b, d) if tb else (d, b)

    chart = Chart(span_b if tb else span_d, span_d if tb else span_b, s)
    chart.lines = [Line(*xy(b1, d1), *xy(b2, d2)) for b1, d1, b2, d2 in all_segs]
    fills: dict[str, str] = {}
    for p in everyone:
        if p.department and p.department not in fills and s.palette:
            fills[p.department] = s.palette[len(fills) % len(s.palette)]
    by_id: dict[str, Box] = {}
    for bl, d, p in placed:
        x, y = xy(bl, d)
        w, h = (breadth(p), depth_ext) if tb else (depth_ext, breadth(p))
        fill = p.color or fills.get(p.department) or s.fill
        box = by_id[p.id] = Box(x, y, w, h, fill, p)
        chart.boxes.append(box)
        nl, tl = lines_of[id(p)]
        top = y + (h - len(nl) * name_lh - len(tl) * title_lh) / 2
        rows = [(t, s.name_size, True) for t in nl] + [(t, s.title_size, False) for t in tl]
        for text, size, is_bold in rows:
            met = bold if is_bold else regular
            # Centre the font's ascent+descent box within the 1.2 em line.
            base = top + (1.2 - met.ascent - met.descent) * size / 2 + met.ascent * size
            chart.texts.append(Text(x + w / 2, base, text, size, is_bold, len(chart.boxes) - 1))
            top += 1.2 * size
    # Channels run midway between box edges and the bus lines (level_gap / 2 out).
    gap = min(s.level_gap / 4, s.sibling_gap / 2)
    index = _BoxIndex(chart.boxes)
    drawn = _SegIndex(index.cell)
    for ln in chart.lines:
        drawn.add((ln.x1, ln.y1), (ln.x2, ln.y2))
    for p in everyone:
        for mid in p.dotted:
            path = _route(by_id[mid], by_id[p.id], chart.boxes, gap, index, drawn)
            for u, v in itertools.pairwise(path):
                drawn.add(u, v)
            chart.lines += [Line(*u, *v, dashed=True) for u, v in itertools.pairwise(path)]
    return chart
