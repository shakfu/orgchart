"""Generate org charts (SVG, PDF, PNG) from JSON or CSV definitions.

Example:
    >>> import orgchart
    >>> roots = orgchart.loads('[{"name": "Ada"}, {"name": "Bob", "manager": "Ada"}]', "json")
    >>> chart = orgchart.layout(roots)
    >>> orgchart.to_svg(chart).startswith("<svg")
    True
"""

from orgchart.layout import Chart, Style, layout
from orgchart.model import OrgChartError, Person, from_records, from_tree, load, loads
from orgchart.render import render, save, to_pdf, to_png, to_svg

__all__ = [
    "Chart",
    "OrgChartError",
    "Person",
    "Style",
    "from_records",
    "from_tree",
    "layout",
    "load",
    "loads",
    "render",
    "save",
    "to_pdf",
    "to_png",
    "to_svg",
]
__version__ = "0.1.0"
