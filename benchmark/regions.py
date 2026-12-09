"""Locate and render the two Treasury development fixtures from the June 2026 MTS.

The machinery lives in benchmark/core.py; this module keeps the pilot's entry points.
"""

from __future__ import annotations

from pathlib import Path

from tools import sourcecheck

from . import core


PILOT_UNITS = (
    "treasury-mts/2026-06-outlays-epa",
    "treasury-mts/2026-06-table6-schedule-e-guaranteed",
)


def _locate_rows(unit, pages):
    """Keep row/column-compatible matches in reading order, retaining ambiguities."""
    ctx = core.UnitContext(unit.name, unit.path, None, unit, pages)
    return core.locate_rows(ctx)


def _page_bands(lines, row_lines, source, width, height, continues):
    """Return full-width source bands, bounded halfway across neighbouring line gaps."""
    return tuple(core.header_and_section_bands(
        lines, row_lines, core.default_section_names(source), width, height, continues
    ))


def render_unit(unit_path: Path, output_dir: Path, *, dpi: int = 150, sources=None) -> list[dict]:
    """Write one PNG per source page in reading order; return geometry and render provenance.

    Source boxes use PDF points from the top left. Source and output pixel boxes
    use the same origin with exclusive right/bottom edges. When two bands are
    needed, retain their order and original scale, with a white separator.
    """
    unit = sourcecheck.Unit.load(unit_path)
    if unit.name not in PILOT_UNITS:
        raise ValueError(f"Outside the two-unit Treasury development pilot: {unit.name}")
    if isinstance(dpi, bool) or not isinstance(dpi, int) or dpi < 1:
        raise ValueError("dpi must be a positive integer")
    ctx = core.UnitContext.load(unit.name, sources)
    ctx.path = Path(unit_path)
    ctx.located = core.locate_rows(ctx)
    core.check_located(ctx, ctx.located)
    return core.render_pages(ctx, output_dir, core.pilot_bands, dpi=dpi)
