# TODO

## Critical

## High

## Medium

- [ ] Dotted-line routing examines at most 4000 candidate routes per line before relaxing the rule against running along other lines. On very large charts a dashed line can then overlap another line.

- [ ] Text is not shaped. Kerning, ligatures and right-to-left or complex scripts (Arabic, Devanagari) render incorrectly.

## Low

- [ ] SVG output names `Style.font` by family but does not embed it. Viewers without that font substitute another, and box sizes then fit less well.

- [ ] Only the first face of a font collection (`.ttc`) can be selected.

- [ ] Wrapping breaks only at spaces. A long unbroken word (or CJK text without spaces) widens the box.
