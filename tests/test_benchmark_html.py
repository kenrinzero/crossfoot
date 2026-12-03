import hashlib
import json

import pytest

from benchmark.html_export import (
    DEFAULT_UNIT,
    HTML_FAMILIES,
    PINNED_BROWSER_VERSION,
    ROOT,
    audit_html_table,
    build_offline_excerpt,
    check_all_html_units,
    check_answer_leakage,
    export,
    find_browser,
    make_instruction,
    source_from_ledger,
)


def test_html_ledger_resolves_all_19_units_with_valid_urls_and_hashes():
    seen = set()
    for family in HTML_FAMILIES:
        for path in sorted((ROOT / "tables" / family).glob("*.cells.json")):
            unit = json.loads(path.read_bytes())
            src_path = unit["source"]["path"]
            entry = source_from_ledger(src_path)
            assert entry["path"] == src_path
            assert entry["url"].startswith(("https://sec.gov/", "https://bls.gov/"))
            assert len(entry["sha256"]) == 64
            seen.add(src_path)
    assert len(seen) == 13


def test_all_19_html_units_header_and_row_coverage():
    reports = check_all_html_units()
    assert len(reports) == 19
    by_id = {r["table_id"]: r for r in reports}

    for tid, report in by_id.items():
        assert report["header_mismatches"] == [], f"{tid}: header mismatch"
        assert report["mismatches"] == [], f"{tid}: position mismatch"
        if tid == "sec-10k/aapl-fy2023-shareholders-equity":
            assert report["resolved_rows"] == 29
            assert report["requested_rows"] == 31
            assert [u["row"] for u in report["unresolved_rows"]] == [12, 22]
        else:
            assert report["unresolved_rows"] == [], f"{tid}: unexpected unresolved rows"
            assert report["resolved_rows"] == report["requested_rows"]

    assert by_id["bls-cpi/relative-importance-2024-special-aggregates"]["reanchored_rows"] == 8


def test_offline_excerpt_is_self_contained_for_sec_and_bls():
    for tid, expected_mode in [
        ("sec-10k/msft-fy2025-balance-sheet", "whole_html_table"),
        ("bls-cpi/relative-importance-2024-housing", "header_and_unit_rows"),
        ("bls-cpi/relative-importance-2024-special-aggregates", "header_and_unit_rows"),
    ]:
        family = tid.split("/", 1)[0]
        unit = json.loads((ROOT / "tables" / f"{tid}.cells.json").read_bytes())
        raw = (ROOT / unit["source"]["path"]).read_text(encoding="utf-8", errors="replace")
        table, audit = audit_html_table(unit, raw, family)
        doc, mode, tr_indices = build_offline_excerpt(table, audit, family)
        assert mode == expected_mode
        assert "<script" not in doc.lower()
        assert "<link" not in doc.lower()
        assert "<img" not in doc.lower()
        if family == "bls-cpi":
            assert len(tr_indices) == len(audit["header_tr_indices"]) + audit["resolved_rows"]


def test_answer_leakage_guard_allows_only_documented_apple_overlap():
    for family in HTML_FAMILIES:
        for path in sorted((ROOT / "tables" / family).glob("*.cells.json")):
            unit = json.loads(path.read_bytes())
            overlaps = check_answer_leakage(unit, make_instruction(unit, family))
            if unit["table_id"] == "sec-10k/aapl-fy2023-balance-sheet":
                assert overlaps == ["15550061", "15943425"]
            else:
                assert overlaps == []

    synthetic = {
        "table_id": "sec-10k/synthetic",
        "rows": [{"index": 1, "label": "Revenue 98765"}],
        "columns": [{"index": 1, "label": "FY25"}],
        "cells": [{"row": 1, "col": 1, "value": "98765"}],
    }
    with pytest.raises(ValueError, match="98765"):
        check_answer_leakage(synthetic, "Transcribe synthetic table.")


def test_synthetic_html_audit_reports_header_mismatch_and_unresolved_row():
    html = (
        '<table class="report"><tr><th>Item</th><th>2025</th><th>2024</th></tr>'
        '<tr><td>Alpha</td><td>$ 100</td><td>(50)</td></tr>'
        '<tr><td>Beta</td><td>200</td><td>-</td></tr></table>'
    )
    unit = {
        "table_id": "sec-10k/synthetic",
        "columns": [{"index": 1, "label": "2025"}, {"index": 2, "label": "2023"}],
        "rows": [
            {"index": 1, "label": "Alpha"},
            {"index": 2, "label": "Missing row"},
        ],
        "cells": [
            {"row": 1, "col": 1, "value": "100"},
            {"row": 1, "col": 2, "value": "-50"},
            {"row": 2, "col": 1, "value": "999"},
        ],
    }
    _, audit = audit_html_table(unit, html, "sec-10k")
    assert len(audit["header_mismatches"]) == 1
    assert audit["header_mismatches"][0]["col"] == 2
    assert audit["resolved_rows"] == 1
    assert [u["row"] for u in audit["unresolved_rows"]] == [2]
    assert audit["matched_numbers"] == 2
    assert audit["matched_blanks"] == 0


def test_pinned_browser_export_is_deterministic_for_sec_and_bls(tmp_path):
    pytest.importorskip("PIL")
    try:
        browser = find_browser()
    except FileNotFoundError:
        pytest.skip("Pinned headless Chromium binary not installed")

    for tid in (DEFAULT_UNIT, "bls-cpi/relative-importance-2024-housing"):
        out1 = tmp_path / (tid.replace("/", "_") + "_1")
        out2 = tmp_path / (tid.replace("/", "_") + "_2")
        audit1 = export(out1, tid, browser=browser)
        export(out2, tid, browser=browser)

        assert audit1["header_mismatches"] == []
        assert audit1["unresolved_rows"] == []
        assert audit1["mismatches"] == []

        m1 = json.loads((out1 / "manifest.json").read_bytes())
        assert m1["renderer"]["version"] == PINNED_BROWSER_VERSION
        reg = m1["units"][0]["regions"][0]
        img1 = out1 / "inputs" / tid / reg["image"]
        img2 = out2 / "inputs" / tid / reg["image"]
        assert hashlib.sha256(img1.read_bytes()).hexdigest() == reg["sha256"]
        assert img1.read_bytes() == img2.read_bytes()
        assert (out1 / "inputs" / tid / "input.json").read_bytes() == (
            out2 / "inputs" / tid / "input.json"
        ).read_bytes()
        assert (out1 / "source-audit.json").read_bytes() == (out2 / "source-audit.json").read_bytes()
