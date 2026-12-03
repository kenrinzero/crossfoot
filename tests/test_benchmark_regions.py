import hashlib
import json
from pathlib import Path

import pytest

from benchmark.regions import PILOT_UNITS, _page_bands, render_unit
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]


def test_missing_header_and_ambiguous_line_use_whole_page():
    line = sourcecheck.Line(1, 10, "Other 20", {}, [], (0, 10, 20, 15))
    for matches in [[line], [line, line]]:
        mode, reason, boxes = _page_bands(
            [line], {1: matches}, {"table": "Table 5", "title": "Agency"}, 612, 792, False
        )
        assert mode == "whole_page"
        assert reason
        assert boxes == [[0, 0, 612, 792]]


def test_pilot_renders_cover_every_row_and_preserve_section_context(tmp_path):
    pytest.importorskip("pdfplumber")
    pytest.importorskip("pypdfium2")
    sources = sourcecheck.Sources()
    rendered = {}
    for unit_id in PILOT_UNITS:
        unit = ROOT / "tables" / f"{unit_id}.cells.json"
        records = render_unit(unit, tmp_path, dpi=72, sources=sources)
        grid = json.loads(unit.read_bytes())
        assert [row for record in records for row in record["row_indices"]] == [
            row["index"] for row in grid["rows"]
        ]
        for record in records:
            assert record["fallback_reason"] is None
            assert record["sha256"] == hashlib.sha256((tmp_path / record["image"]).read_bytes()).hexdigest()
            for matches in record["row_boxes_pt"].values():
                (x0, top, x1, bottom), = matches
                assert any(
                    left <= x0 and start <= top and right >= x1 and end >= bottom
                    for left, start, right, end in record["source_boxes"]
                )
            rendered[record["page"]] = record

    assert sorted(rendered) == [19, 31, 32]
    pages = sources.pages(ROOT / "sources/treasury-mts/mts-202606.pdf")

    def line_visible(page, starts_with):
        line = next(line for line in pages[page - 1] if line.text.startswith(starts_with))
        return any(top <= line.box[1] and bottom >= line.box[3]
                   for _, top, _, bottom in rendered[page]["source_boxes"])

    assert rendered[19]["mode"] == "header_and_section"
    assert line_visible(19, "Classification")
    assert line_visible(19, "Environmental Protection Agency:")
    assert not line_visible(19, "Total--Other Defense Civil Programs")
    assert not line_visible(19, "Executive Office of the President:")
    assert line_visible(31, "International Assistance Programs:")
    assert line_visible(32, "Guaranteed Loan Financing Activity:")
    assert line_visible(32, "Net Activity, Guaranteed Loan Financing")
    assert not line_visible(32, "Direct Loan Financing Activity:")
