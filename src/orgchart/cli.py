"""Command-line interface: ``orgchart INPUT -o OUTPUT``."""

from __future__ import annotations

import argparse
import sys
import warnings
from collections.abc import Sequence
from pathlib import Path

from orgchart import __version__
from orgchart.layout import Style, layout
from orgchart.model import OrgChartError, load
from orgchart.render import FORMATS, save


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="orgchart", description="Render an org chart from a .json or .csv file."
    )
    parser.add_argument("input", type=Path, help=".json or .csv definition")
    parser.add_argument(
        "-o", "--output", type=Path, help="output file (default: INPUT with the --format suffix)"
    )
    parser.add_argument(
        "-f", "--format", choices=FORMATS, help="output format (default: from --output, else svg)"
    )
    parser.add_argument(
        "--scale", type=float, default=2.0, help="PNG pixels per point (default: 2)"
    )
    parser.add_argument(
        "--orientation",
        choices=("tb", "lr"),
        default="tb",
        help="tb: top to bottom (default); lr: left to right",
    )
    parser.add_argument(
        "--max-width",
        type=float,
        default=Style.max_width,
        help=f"wrap text to keep boxes this wide in points; 0 disables (default: {Style.max_width:g})",
    )
    parser.add_argument(
        "--stack-leaves",
        type=int,
        default=0,
        metavar="N",
        help="stack a manager's reports in two columns when all are leaves and there are N or more",
    )
    parser.add_argument("--font", help="TrueType/OpenType file; embedded in PDF (needs fontTools)")
    parser.add_argument("--bold-font", help="bold face for names (default: --font)")
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    fmt = args.format or (args.output.suffix.lstrip(".").lower() if args.output else "svg")
    output = args.output or args.input.with_suffix(f".{fmt}")
    if args.scale <= 0:
        parser.error("--scale must be positive")
    if args.stack_leaves < 0 or args.max_width < 0:
        parser.error("--stack-leaves and --max-width must not be negative")
    if args.bold_font and not args.font:
        parser.error("--bold-font requires --font")
    style = Style(
        orientation=args.orientation,
        max_width=args.max_width,
        stack_leaves=args.stack_leaves,
        font=args.font,
        bold_font=args.bold_font,
    )
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            save(layout(load(args.input), style), output, fmt, args.scale)
        for w in caught:
            print(f"orgchart: warning: {w.message}", file=sys.stderr)
    except (OSError, OrgChartError, ValueError, ImportError) as e:
        print(f"orgchart: error: {e}", file=sys.stderr)
        return 1
    return 0
