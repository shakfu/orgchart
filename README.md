# orgchart

Generate org charts as SVG, PDF or PNG from JSON or CSV definitions.

SVG and PDF output use only the standard library. PNG output needs Pillow.

## Install

```bash
pip install orgchart            # SVG, PDF
pip install 'orgchart[png]'     # adds PNG (Pillow)
pip install 'orgchart[fonts]'   # adds --font: embedded, subset fonts in PDF (fontTools)
```

## CLI

```bash
orgchart examples/acme.csv                     # writes examples/acme.svg
orgchart examples/acme.csv -o chart.pdf        # format from suffix
orgchart examples/acme.json -o chart.png --scale 3
orgchart examples/acme.csv -o chart.pdf --orientation lr --stack-leaves 4
orgchart staff.csv -o chart.pdf --font NotoSans-Regular.ttf --bold-font NotoSans-Bold.ttf
```

| Option | Meaning |
|-|-|
| `-o, --output` | Output path. Default: input path with the format's suffix. |
| `-f, --format` | `svg`, `pdf` or `png`. Default: output suffix, else `svg`. |
| `--scale` | PNG pixels per point. Default `2`. |
| `--orientation` | `tb` (top to bottom, default) or `lr` (left to right). |
| `--max-width` | Wrap text at spaces to keep boxes this wide, in points. Default `220`; `0` disables. |
| `--stack-leaves N` | Stack a manager's reports in two columns beside a vertical connector line when all are leaves and there are at least N. Default off. |
| `--font`, `--bold-font` | TrueType/OpenType files. Used to measure text, embedded in PDF, and rendered in PNG. SVG names the font family. |

Exit status is 1 on invalid input, with the reason on stderr. Warnings, such as PDF characters that cannot be encoded, also go to stderr.

## Input

### Flat records (CSV, or a JSON list)

```csv
id,name,title,manager,color
ceo,Ada Lovelace,Chief Executive Officer,,#dbeafe
cto,Grace Hopper,Chief Technology Officer,ceo,
```

| Field | Required | Meaning |
|-|-|-|
| `name` | yes | First line of the box, bold. |
| `id` | no | Key that `manager` refers to. Defaults to `name`. |
| `title` | no | Second line of the box. |
| `manager` | no | `id` of the manager. Empty means a root. |
| `color` | no | Box fill, `#rgb` or `#rrggbb`. |
| `assistant` | no | `true`/`yes`/`1` places the person beside the manager's connector line, above regular reports. Assistants cannot have reports. |
| `dotted` | no | Ids of secondary managers, drawn as dashed lines. A JSON list, or `;`-separated in CSV. |

Headers are case-insensitive. Other columns are ignored. Several roots are drawn side by side.

### Nested JSON

```json
{"name": "Ada Lovelace", "title": "CEO", "children": [
  {"name": "Grace Hopper", "title": "CTO"}
]}
```

Nested objects accept every flat field except `manager`. `id` defaults to the tree path (`0.1.2`); give explicit ids to reference people from `dotted`. A top-level list of such objects is a forest. A JSON file is read as nested if any top-level object has a `children` key.

Loading fails with `OrgChartError` on a missing name, duplicate id, unknown manager or dotted-line manager, reporting cycle, malformed color, or an assistant with reports.

## Library

```python
import orgchart

roots = orgchart.load("examples/acme.csv")          # or loads(text, "json"|"csv")
chart = orgchart.layout(roots, orgchart.Style(level_gap=48))
orgchart.save(chart, "acme.pdf")                     # or to_svg / to_pdf / to_png
```

`Style` sets font sizes, padding, gaps, margin, colors, `orientation`, `max_width`, `stack_leaves`, `font` and `bold_font`.

## Limitations

- Without `--font`, box widths use Helvetica metrics. PDF text then uses the base-14 fonts, and characters outside Windows-1252 (cp1252) render as `?`, with a warning. Pass `--font` with a font that covers your script.
- Text is not shaped: no kerning, ligatures, or right-to-left and complex-script layout.
- Wrapping breaks only at spaces.

## Development

```bash
uv sync
make test
make qa      # lint, format check, mypy, tests
```
