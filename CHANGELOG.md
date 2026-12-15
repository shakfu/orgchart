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
- Assistants (`assistant` field) sit beside the manager's connector line, one level above regular reports. Dotted-line managers (`dotted` field) are drawn as dashed lines. Each dashed line takes the straight segment if it is horizontal or vertical, or else the cheapest orthogonal route of 3 or 5 segments that misses every box and does not run along an already drawn line. Channels offer three tracks per box edge, so several dashed lines can share a gap. Routes are generated cheapest first, and a capped search keeps routing fast on charts of thousands of people.
- `Style.font`/`--font` measures text with a TrueType/OpenType file and embeds a glyph subset in PDFs, so text outside cp1252 renders and copies correctly. This uses fontTools through the `fonts` extra; a hand-written TrueType/CFF subsetter was the alternative. Without a font, unencodable PDF characters still become `?`, now with a warning.
- Input handling and CLI behaviour ported from the earlier `orgchart0` prototype, whose example inputs now load unchanged:
  - field names are normalised (`Manager ID` = `manager_id`, an alias of `manager`; `reports` = `children`);
  - text loses control characters, which made invalid SVG, and integral JSON floats match integer ids;
  - CSV errors cite the line; extra values, duplicate columns, empty input and non-text JSON values are errors instead of being dropped or stringified;
  - a reporting-cycle error names the loop;
  - `--encoding`, `-i/--input-format`, and `-` for stdin and stdout;
  - the CLI refuses to overwrite its input file, which `-o` naming the input previously did.
- `--column SRC=FIELD` (library: `columns={...}`) maps arbitrary input names to fields, for HR exports such as `Reports To`. A mapped name absent from the input is an error, since a misspelled mapping would otherwise drop its column silently.
- `department` field: boxes are filled from `Style.palette` in order of first appearance. Separate trees are `Style.root_gap` apart, wider than siblings. SVG boxes are grouped per person with a `data-id` attribute and a `<title>` tooltip.
- `examples/`: 13 inputs, one per feature, rendered by `make examples` from a table in `examples/render.py` that the tests also use.
- Layout no longer recurses, so hierarchies deeper than Python's recursion limit lay out instead of crashing.
- Without `--font`, East Asian wide characters measure one em instead of the Latin average, so CJK names fit their boxes.
