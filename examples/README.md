# Examples

Each input renders to `output/<name>.svg`. Regenerate all of them with:

```bash
make examples                                   # SVG
uv run python examples/render.py svg pdf png    # other formats
```

The arguments for each example live in `render.py`. The test suite renders the same list, so every example stays valid.

| Input | Output | Shows | Arguments |
|-|-|-|-|
| `team.csv` | `team` | Basic CSV with `manager_id` and departments; a quoted value containing a comma. | |
| `acme.csv` | `acme` | An assistant, a dotted-line manager, a wrapped long title, and per-person colors. | |
| `acme.csv` | `acme-lr` | The same chart left to right, with stacked leaves. | `--orientation lr --stack-leaves 3` |
| `acme.json` | `acme-nested` | Nested JSON with `children`. | |
| `company.json` | `company` | Nested JSON with `reports` and generated ids. | |
| `flat.json` | `flat` | Flat JSON records with numeric ids. | |
| `nested-children.json` | `nested-children` | Long names and titles that wrap. | |
| `board.csv` | `board` | Three separate trees; headers with mixed case and spaces; a blank row. | |
| `support.csv` | `support` | Two leads with 6 and 7 reports in one wide row. | |
| `support.csv` | `support-stacked` | The same teams stacked in two columns. | `--stack-leaves 4` |
| `matrix.csv` | `matrix` | Assistants at two levels and four dotted-line relationships across teams. | |
| `growth.csv` | `growth` | 38 people: one deep engineering subtree beside small teams. | `--stack-leaves 4` |
| `hr-export.csv` | `hr-export` | An HR export whose headers are mapped to fields; unmapped columns are ignored. | `--column "Employee Number=id"` and 4 more |
| `legacy-cp1252.csv` | `legacy-cp1252` | A Windows-1252 file with CRLF line endings. Fails without `--encoding`. | `--encoding cp1252` |
| `international.json` | `international` | Chinese, Japanese, Korean, Cyrillic, Greek and Vietnamese text. | |

## Fonts

The SVG outputs name Helvetica/Arial, and the viewer substitutes a font for scripts those lack. PNG and PDF output have no such fallback. Render `international.json` to either with a font that covers the scripts:

```bash
# macOS path; on Linux, e.g. a Noto Sans CJK or DejaVu file
orgchart examples/international.json -o intl.pdf --font "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
```

## Selected outputs

`matrix`: assistants and dotted lines routed around boxes.

![matrix](output/matrix.svg)

`growth`: a large uneven org with stacked leaves.

![growth](output/growth.svg)

`acme-lr`: left-to-right orientation.

![acme-lr](output/acme-lr.svg)

`international`: non-Latin scripts.

![international](output/international.svg)
