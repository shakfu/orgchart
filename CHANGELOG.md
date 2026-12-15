# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-15

### Added

- `orgchart` CLI and library: load `.json`/`.csv` org definitions, lay them out as a top-down tree, and write SVG, PDF or PNG.
- Layout is a contour-based tidy tree sized from Helvetica metrics. It is pure Python rather than `graph-layout` or `ogdf-py`. `graph-layout`'s Reingold-Tilford places unit-size nodes on a fixed canvas, so variable-width boxes overlap. `ogdf-py` is GPL.
- SVG and PDF writers use only the standard library. PNG uses Pillow through the `png` extra.
- Text wraps at spaces to keep boxes within `max_width` (default 220pt). Every box in a chart has the same depth extent, so levels stay aligned.
- Siblings are positioned by averaging a left-to-right and a right-to-left contour packing. This centres small subtrees between large ones. Walker's algorithm spaces several such subtrees evenly instead; averaging keeps them adjacent, and is simpler to implement with contour packing.
- `orientation="lr"` lays the chart out left to right.
- `stack_leaves=N` stacks a manager's reports in two columns beside a vertical connector line, when all are leaves and there are at least N.
- Assistants (`assistant` field) sit beside the manager's connector line, one level above regular reports. Dotted-line managers (`dotted` field) are drawn as dashed lines. Each dashed line takes the straight segment, or else the cheapest orthogonal route of 3 or 5 segments that misses every box.
- `Style.font`/`--font` measures text with a TrueType/OpenType file and embeds a glyph subset in PDFs, so text outside cp1252 renders and copies correctly. This uses fontTools through the `fonts` extra; a hand-written TrueType/CFF subsetter was the alternative. Without a font, unencodable PDF characters still become `?`, now with a warning.
