# TODO

## Critical

## High

## Medium

- Dotted-line routing checks segments against boxes only. Dashed segments can run along a solid connector, and two dashed lines can overlap.
- Text is not shaped. Kerning, ligatures and right-to-left or complex scripts (Arabic, Devanagari) render incorrectly.

## Low

- SVG output names `Style.font` by family but does not embed it. Viewers without that font substitute another, and box sizes then fit less well.
- Only the first face of a font collection (`.ttc`) can be selected.
- Wrapping breaks only at spaces. A long unbroken word (or CJK text without spaces) widens the box.
