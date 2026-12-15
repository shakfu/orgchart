"""Render every example input to examples/output/.

Usage: uv run python examples/render.py [FORMAT ...]   (default: svg)

The test suite renders the same table, so every example stays valid.
"""

from __future__ import annotations

import sys
from pathlib import Path

from orgchart.cli import main as orgchart

HERE = Path(__file__).parent
OUTPUT = HERE / "output"

HR_COLUMNS = [
    "Employee Number=id",
    "Full Name=name",
    "Job Title=title",
    "Reports To=manager",
    "Org Unit=department",
]

# (input, output name, extra CLI arguments)
EXAMPLES: list[tuple[str, str, list[str]]] = [
    ("team.csv", "team", []),
    ("acme.csv", "acme", []),
    ("acme.csv", "acme-lr", ["--orientation", "lr", "--stack-leaves", "3"]),
    ("acme.json", "acme-nested", []),
    ("company.json", "company", []),
    ("flat.json", "flat", []),
    ("nested-children.json", "nested-children", []),
    ("board.csv", "board", []),
    ("support.csv", "support", []),
    ("support.csv", "support-stacked", ["--stack-leaves", "4"]),
    ("matrix.csv", "matrix", []),
    ("growth.csv", "growth", ["--stack-leaves", "4"]),
    ("hr-export.csv", "hr-export", [f"--column={c}" for c in HR_COLUMNS]),
    ("legacy-cp1252.csv", "legacy-cp1252", ["--encoding", "cp1252"]),
    ("international.json", "international", []),
]


def render(output_dir: Path = OUTPUT, formats: tuple[str, ...] = ("svg",)) -> int:
    """Render every example; return the number of failures."""
    output_dir.mkdir(parents=True, exist_ok=True)
    failures = 0
    for src, name, args in EXAMPLES:
        for fmt in formats:
            out = output_dir / f"{name}.{fmt}"
            failures += orgchart([str(HERE / src), "-o", str(out), *args]) != 0
    return failures


if __name__ == "__main__":
    sys.exit(render(formats=tuple(sys.argv[1:]) or ("svg",)))
