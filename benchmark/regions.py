"""Locate and render the two Treasury development fixtures from the June 2026 MTS."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from importlib.metadata import version
from pathlib import Path

from tools import sourcecheck


PILOT_UNITS = (
    "treasury-mts/2026-06-outlays-epa",
    "treasury-mts/2026-06-table6-schedule-e-guaranteed",
)


def _locate_rows(unit, pages):
    """Keep row/column-compatible matches in reading order, retaining ambiguities."""
    whole = [line for page in pages for line in page]
    near = [
        line for line in whole
        if unit.page - sourcecheck.NEAR_BEFORE <= line.page <= unit.page + sourcecheck.NEAR_AFTER
    ]
    choices = []
    by_key = {line.key: line for line in whole}
    for row in unit.labels:
        cells = unit.rows.get(row)
        if not cells:
            raise ValueError(f"{unit.name} r{row} requires a label-only row locator")
        result = sourcecheck.check_row([cell["value"] for cell in cells], [], near, whole)
        choices.append([
            line.key for line in result.lines if sourcecheck.embed(cells, line, {}) is not None
        ])

    by_page = defaultdict(dict)
    for row, keys in zip(unit.labels, sourcecheck.in_reading_order(choices)):
        if not keys or len({key[0] for key in keys}) != 1:
            raise ValueError(f"{unit.name} r{row}: cannot establish its source page")
        by_page[keys[0][0]][row] = [by_key[key] for key in keys]
    return by_page


def _section_name(text):
    return re.sub(r":(?:\s*-\s*continued)?\s*$", "", text.casefold()).strip()


def _page_bands(lines, row_lines, source, width, height, continues):
    """Return full-width source bands, bounded halfway across neighbouring line gaps."""
    full = [[0, 0, width, height]]
    if any(len(options) != 1 for options in row_lines.values()):
        return "whole_page", "ambiguous row lines on this page", full
    indices = {line.key: i for i, line in enumerate(lines)}
    matched = [indices[options[0].key] for options in row_lines.values()]
    # These Treasury layouts start their table body with a colon-terminated heading
    # after the multi-line Classification header. The table title supplies the section.
    classification = next((i for i, line in enumerate(lines) if "Classification" in line.text), None)
    headings = [
        i for i, line in enumerate(lines)
        if classification is not None and classification < i <= min(matched)
        and re.search(r":(?:\s*-\s*continued)?\s*$", line.text, re.IGNORECASE)
    ]
    names = {_section_name(source["title"]), _section_name(re.split(r"\s+[—–-]\s+", source["table"])[-1])}
    sections = [i for i in headings if _section_name(lines[i].text) in names]
    if not sections:
        return "whole_page", "could not locate both column headers and section heading", full

    def divider(index):
        return (lines[index - 1].box[3] + lines[index].box[1]) / 2

    # Include the rest of a continued page. Its trailing headings may describe
    # rows on the next page (International Assistance Programs on June p31).
    after = max(matched) + 1
    bottom = height if continues or after == len(lines) else divider(after)
    if sections[-1] == headings[0]:
        return "section", None, [[0, 0, width, bottom]]
    return "header_and_section", None, [
        [0, 0, width, divider(headings[0])],
        [0, divider(sections[-1]), width, bottom],
    ]


def render_unit(unit_path: Path, output_dir: Path, *, dpi: int = 150, sources=None) -> list[dict]:
    """Write one PNG per source page in reading order; return geometry and render provenance.

    Source boxes use PDF points from the top left. Source and output pixel boxes
    use the same origin with exclusive right/bottom edges. When two bands are
    needed, retain their order and original scale, with a white separator.
    """
    import pypdfium2
    from PIL import Image

    if isinstance(dpi, bool) or not isinstance(dpi, int) or dpi < 1:
        raise ValueError("dpi must be a positive integer")
    unit = sourcecheck.Unit.load(unit_path)
    if unit.name not in PILOT_UNITS:
        raise ValueError(f"Outside the two-unit Treasury development pilot: {unit.name}")
    source = json.loads(unit_path.read_bytes())["source"]
    pages = (sources or sourcecheck.Sources()).pages(unit.source)
    by_page = _locate_rows(unit, pages)
    scale = dpi / 72
    renderer = {name: version(name) for name in ("pypdfium2", "pillow", "pdfplumber")}
    output_dir.mkdir(parents=True, exist_ok=True)
    records = []
    with pypdfium2.PdfDocument(unit.source) as pdf:
        for number, row_lines in sorted(by_page.items()):
            page = pdf[number - 1]
            try:
                width, height = page.get_size()
                mode, reason, boxes = _page_bands(
                    pages[number - 1], row_lines, source, width, height, number + 1 in by_page
                )
                bitmap = page.render(scale=scale)
                try:
                    raster = bitmap.to_pil().convert("RGB")
                finally:
                    bitmap.close()
            finally:
                page.close()
            crops = [
                [0, math.floor(box[1] * scale), raster.width, min(raster.height, math.ceil(box[3] * scale))]
                for box in boxes
            ]
            gap = round(4 * scale)
            image = Image.new("RGB", (raster.width, sum(b - t for _, t, _, b in crops) + gap * (len(crops) - 1)), "white")
            top = 0
            pixel_boxes = []
            for crop in crops:
                band = raster.crop(tuple(crop))
                image.paste(band, (0, top))
                pixel_boxes.append([0, top, band.width, top + band.height])
                top += band.height + gap
            target = output_dir / f"{unit.path.name.removesuffix('.cells.json')}-p{number}.png"
            image.save(target)
            records.append({
                "page": number, "image": target.name, "mode": mode, "fallback_reason": reason,
                "dpi": dpi, "renderer": renderer, "page_size_pt": [width, height],
                "coordinate_origin": "top_left", "source_boxes": boxes, "source_pixel_boxes": crops,
                "pixel_boxes": pixel_boxes, "image_size_px": list(image.size),
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                "row_indices": list(row_lines),
                "row_boxes_pt": {
                    str(row): [list(line.box) for line in options] for row, options in row_lines.items()
                },
            })
    return records
