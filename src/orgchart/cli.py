"""Command-line interface: ``orgchart INPUT -o OUTPUT``."""

from __future__ import annotations

import argparse
import sys
import warnings
from collections.abc import Sequence
from pathlib import Path

from orgchart import __version__
from orgchart.layout import Style, layout
from orgchart.model import DEFAULT_ENCODING, FIELDS, OrgChartError, load, loads
from orgchart.render import FORMATS, render

INPUT_FORMATS = ("csv", "json")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="orgchart", description="Render an org chart from a .json or .csv file."
    )
    parser.add_argument("input", type=Path, help=".json or .csv definition; '-' reads stdin")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="output file; '-' writes stdout "
        "(default: INPUT with the --format suffix, or stdout when reading stdin)",
    )
    parser.add_argument(
        "-f", "--format", choices=FORMATS, help="output format (default: from --output, else svg)"
    )
    parser.add_argument(
        "-i",
        "--input-format",
        choices=INPUT_FORMATS,
        help="input format (default: from the INPUT suffix; required for stdin)",
    )
    parser.add_argument(
        "--column",
        action="append",
        default=[],
        metavar="SRC=FIELD",
        help="read input column SRC as FIELD, e.g. 'Reports To=manager'; repeatable. "
        f"Fields: {', '.join(FIELDS)}",
    )
    parser.add_argument(
        "--encoding",
        default=DEFAULT_ENCODING,
        help="input text encoding, e.g. cp1252 (default: UTF-8, with or without BOM)",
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

    from_stdin = str(args.input) == "-"
    if from_stdin and not args.input_format:
        parser.error("--input-format is required when reading stdin")
    given: Path | None = args.output or (Path("-") if from_stdin else None)
    to_stdout = str(given) == "-"
    if args.format:
        fmt = args.format
    elif given is not None and not to_stdout:
        fmt = given.suffix.lstrip(".").lower()
    else:
        fmt = "svg"
    output = given or args.input.with_suffix(f".{fmt}")
    if args.scale <= 0:
        parser.error("--scale must be positive")
    if args.stack_leaves < 0 or args.max_width < 0:
        parser.error("--stack-leaves and --max-width must not be negative")
    columns = {}
    for item in args.column:
        src, sep, dst = item.rpartition("=")
        if not (sep and src.strip() and dst.strip()):
            parser.error(f"--column expects SRC=FIELD, got {item!r}")
        columns[src] = dst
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
        if not (from_stdin or to_stdout) and _same_file(args.input, output):
            raise OrgChartError(f"refusing to overwrite the input file {args.input}")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            if from_stdin:
                data_in = sys.stdin.buffer.read()
                roots = loads(data_in, args.input_format, args.encoding, "<stdin>", columns)
            else:
                roots = load(args.input, args.input_format, args.encoding, columns)
            data = render(layout(roots, style), fmt, args.scale)
        if to_stdout:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
        else:
            output.write_bytes(data)
        for w in caught:
            print(f"orgchart: warning: {w.message}", file=sys.stderr)
    except (OSError, OrgChartError, ValueError, ImportError) as e:
        print(f"orgchart: error: {e}", file=sys.stderr)
        return 1
    return 0


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False
