"""Tests of the dataset acceptance checks (benchmark/dataset/checks.py).

Small hand-made units and bundles show that each check passes on good input and
fails on bad input. The corpus-wide tests pin the plan's exact control numbers.
Tests on the real export bundles skip when those folders are not on this machine.
"""

import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from benchmark import scorer
from benchmark.dataset import checks, common


ROOT = common.ROOT
TEST_EXPORT = ROOT / "scratchpad" / "granite-test-2026-12-09" / "export"
SEPTEMBER = ROOT / "scratchpad" / "granite-september-2026-12-09" / "export"
DEVELOPMENT = ROOT / "scratchpad" / "hub-2026-12-10" / "C" / "development"

DEV_ID = "treasury-mts/2026-05-tiny"
VAL_ID = "treasury-mts/2026-09-tiny"


# --------------------------------------------------------------------------
# hand-made units and bundles
# --------------------------------------------------------------------------


def tiny_unit(table_id, rows=("Alpha", "Beta", "Total"), values=("1200", "34", "1234"), **extra):
    cells = [{"id": f"r{i + 1}c1", "row": i + 1, "col": 1, "value": v, "role": "data"} for i, v in enumerate(values)]
    unit = {
        "table_id": table_id,
        "source": {"path": "sources/treasury-mts/mts-202605.pdf", "table": "T", "page": 1, "title": "T", "period": "P"},
        "rows": [{"index": i + 1, "label": label} for i, label in enumerate(rows)],
        "columns": [{"index": 1, "label": "This Month"}],
        "cells": cells,
        "relations": [{"type": "sum", "sources": ["r1c1", "r2c1"], "target": "r3c1"}],
        "unit_note": "USD millions, a note long enough to count.",
    }
    unit.update(extra)
    return unit


def use_corpus(monkeypatch, *units):
    corpus = {unit["table_id"]: unit for unit in units}
    monkeypatch.setattr(checks, "_corpus", lambda: corpus)
    return corpus


def write_bundle(folder: Path, units, *, row_boxes=None, instruction=None, image_bytes=None, labels=None):
    """A benchmark.export-shaped bundle with one image per unit."""
    entries = []
    for n, unit in enumerate(units):
        tid = unit["table_id"]
        target = folder / "inputs" / tid
        target.mkdir(parents=True)
        image = tid.split("/")[1] + "-p1.png"
        data = image_bytes[n] if image_bytes else f"png of {tid}".encode()
        (target / image).write_bytes(data)
        rows = [{"index": r["index"], "label": (labels or {}).get(r["index"], r["label"])} for r in unit["rows"]]
        document = {"table_id": tid, "images": [image],
                    "instruction": instruction or "Transcribe the table shown in the images.",
                    "rows": rows, "columns": unit["columns"]}
        (target / "input.json").write_text(json.dumps(document), encoding="utf-8")
        boxes = row_boxes if row_boxes is not None else {
            str(r["index"]): [[20, 100 + 10 * r["index"], 590, 107 + 10 * r["index"]]] for r in unit["rows"]}
        entries.append({
            "table_id": tid, "layout": "table5", "input": f"inputs/{tid}/input.json",
            "regions": [{"page": 1, "image": image, "mode": "section", "sha256": common.sha256(data),
                         "source_boxes": [[0, 90, 612, 200]], "page_size_pt": [612, 792],
                         "row_indices": [r["index"] for r in unit["rows"]], "row_boxes_pt": boxes}],
        })
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {"split": "x", "dpi": 150, "layouts": {}, "units": entries, "failed_units": []}
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


# --------------------------------------------------------------------------
# 1. manifest
# --------------------------------------------------------------------------


def test_manifest_real_corpus():
    result = checks.check_manifest()
    assert result["passed"], result["problems"]
    assert result["units"] == 661
    assert result["splits"] == {"development": 325, "validation": 80, "test": 256}


def test_manifest_fails_on_a_small_corpus(monkeypatch):
    use_corpus(monkeypatch, tiny_unit(DEV_ID))
    result = checks.check_manifest()
    assert not result["passed"]
    assert any("661" in p for p in result["problems"])


def test_manifest_fails_when_one_document_feeds_two_splits(monkeypatch):
    # Both units cite the May statement, but one of them is a September unit.
    use_corpus(monkeypatch, tiny_unit(DEV_ID), tiny_unit(VAL_ID))
    result = checks.check_manifest()
    assert any("several splits" in p for p in result["problems"])


# --------------------------------------------------------------------------
# 2. synthetic controls
# --------------------------------------------------------------------------


def test_step_is_one_unit_in_the_last_stored_place():
    assert checks._step("12.5") == Decimal("0.1")
    assert checks._step("310") == Decimal("1")
    assert checks._step("-3.40") == Decimal("0.01")
    unit = tiny_unit(DEV_ID, values=("12.5", "-3.40", "9.10"))
    assert [v for _, v in checks.changes_of(unit)] == ["12.6", "12.4", "-3.39", "-3.41", "9.11", "9.09"]


@pytest.mark.parametrize("relations, cell, new, broken", [
    ([{"type": "sum", "sources": ["r1c1", "r2c1"], "target": "r3c1"}], "r1c1", "1201", True),
    ([{"type": "sum", "sources": ["r1c1", "r2c1"], "target": "r3c1", "tol": "1"}], "r1c1", "1201", False),
    ([{"type": "sum", "sources": ["r1c1", "r2c1"], "target": "r3c1", "tol": "1"}], "r3c1", "1232", True),
    ([{"type": "percent-closure", "sources": ["r1c1", "r2c1"], "total": "1234"}], "r2c1", "34.04", False),
    ([{"type": "percent-closure", "sources": ["r1c1", "r2c1"], "total": "1234"}], "r2c1", "34.06", True),
    ([{"type": "sum", "sources": ["r1c1", "r1c1"], "target": "r3c1", "tol": "1166"}], "r1c1", "1199.5", False),
    ([{"type": "sum", "sources": ["r1c1", "r1c1"], "target": "r3c1", "tol": "1166"}], "r1c1", "1201", True),
    ([], "r1c1", "1201", False),
])
def test_direct_evaluator_agrees_with_score_unit(relations, cell, new, broken):
    unit = tiny_unit(DEV_ID, relations=relations)
    evaluator = checks._UnitEvaluator(unit)
    old = next(c["value"] for c in unit["cells"] if c["id"] == cell)
    assert evaluator.breaks(cell, Fraction(Decimal(new)) - Fraction(Decimal(old))) is broken
    prediction = [{"row": c["row"], "col": c["col"], "value": new if c["id"] == cell else c["value"]}
                  for c in unit["cells"]]
    assert (scorer.score_unit(unit, prediction)["relations_violated"] > 0) is broken


def test_synthetic_controls_fail_on_a_small_corpus(monkeypatch):
    use_corpus(monkeypatch, tiny_unit(DEV_ID))
    result = checks.check_synthetic_controls(cross_check_sample=10)
    assert not result["passed"]
    assert result["control_c"]["changes"] == 6


def test_synthetic_controls_real_corpus():
    result = checks.check_synthetic_controls()
    assert result["passed"], result["problems"]
    assert result["control_a"]["matches"] == 63_212
    assert result["control_a"]["relations_passed"] == 12_438
    assert result["control_b"]["matches"] == 20
    assert result["control_b"]["sums_passed"] == 11_849
    assert result["control_b"]["percent_closures_violated"] == 589
    assert result["control_b_relation_pass_percent"] == 95.3
    assert result["control_c"] == {
        "changes": 126_424, "breaking": 83_462, "silent": 42_962, "silent_standalone": 23_510,
        "silent_within_tolerance": 19_452, "breaking_on_standalone": 0, "silent_non_standalone_in_no_relation": 0,
    }
    assert result["control_c_breaking_percent"] == 66.0
    assert result["cross_check"]["sampled"] >= 2000
    assert set(result["cross_check"]["by_family"]) == {"bls-cpi", "census-p60", "fec", "omb", "sec-10k", "treasury-mts"}
    assert result["cross_check"]["disagreements"] == 0


# --------------------------------------------------------------------------
# 3. leak list, 4. notes
# --------------------------------------------------------------------------


def test_leak_list_passes_clean_input_and_allowed_figures(monkeypatch, tmp_path):
    unit = tiny_unit(DEV_ID)
    use_corpus(monkeypatch, unit)
    bundle = write_bundle(tmp_path / "b", [unit])
    assert checks.check_leak_list([bundle])["passed"]
    leaky = write_bundle(tmp_path / "c", [unit], labels={1: "Alpha (1,234 shares)"})
    result = checks.check_leak_list([leaky], allowed={DEV_ID: frozenset({"1234"})})
    assert result["passed"] and result["figures_allowed"] == 1


def test_leak_list_fails_on_a_new_figure(monkeypatch, tmp_path):
    unit = tiny_unit(DEV_ID)
    use_corpus(monkeypatch, unit)
    bundle = write_bundle(tmp_path / "b", [unit], labels={2: "Beta 1,200"})
    result = checks.check_leak_list([bundle], allowed={})
    assert not result["passed"]
    assert result["found"][0]["figure"] == "1200" and result["found"][0]["where"] == ["row 2 label"]


def test_leak_list_fails_on_a_stale_allowed_entry(monkeypatch, tmp_path):
    unit = tiny_unit(DEV_ID)
    use_corpus(monkeypatch, unit)
    bundle = write_bundle(tmp_path / "b", [unit])
    assert not checks.check_leak_list([bundle], allowed={DEV_ID: frozenset({"1234"})})["passed"]


def test_allowed_leaks_agree_with_the_html_exporter():
    from benchmark import html_export
    for tid, figures in html_export.KNOWN_FOUR_DIGIT_LABEL_OVERLAPS.items():
        assert checks.ALLOWED_LEAKS[tid] == figures


def test_notes_check_passes_and_fails(monkeypatch, tmp_path):
    unit = tiny_unit(DEV_ID)
    unit["cells"][0]["why"] = "Opening balance carried forward."
    unit["relations"][0]["note"] = "rounding"  # shorter than 12 characters: ignored
    use_corpus(monkeypatch, unit)
    clean = write_bundle(tmp_path / "a", [unit], labels={2: "Beta rounding"})
    result = checks.check_notes_not_quoted([clean])
    assert result["passed"] and result["short_notes_skipped"] == 1
    quoting = write_bundle(tmp_path / "b", [unit], instruction="Read it. Opening balance carried forward.")
    result = checks.check_notes_not_quoted([quoting])
    assert not result["passed"] and "cell r1c1 why" in result["problems"][0]


# --------------------------------------------------------------------------
# 5. distinguishable, 6. images across splits
# --------------------------------------------------------------------------


def test_distinguishable_passes_and_fails(monkeypatch, tmp_path):
    a, b = tiny_unit(DEV_ID), tiny_unit("treasury-mts/2026-06-tiny")
    use_corpus(monkeypatch, a, b)
    assert checks.check_distinguishable([write_bundle(tmp_path / "x", [a, b])])["passed"]
    same = write_bundle(tmp_path / "y", [a, b], image_bytes=[b"same", b"same"])
    result = checks.check_distinguishable([same])
    assert not result["passed"] and result["identical_groups"] == [[DEV_ID, "treasury-mts/2026-06-tiny"]]


def test_images_across_splits_passes_and_fails(monkeypatch, tmp_path):
    a, b, c = tiny_unit(DEV_ID), tiny_unit("treasury-mts/2026-06-tiny"), tiny_unit(VAL_ID)
    use_corpus(monkeypatch, a, b, c)
    inside = write_bundle(tmp_path / "x", [a, b, c], image_bytes=[b"one", b"one", b"two"])
    result = checks.check_images_across_splits([inside])
    assert result["passed"] and result["shared_inside_one_split"][0]["split"] == "development"
    across = write_bundle(tmp_path / "y", [a, c], image_bytes=[b"one", b"one"])
    assert not checks.check_images_across_splits([across])["passed"]


# --------------------------------------------------------------------------
# 7. rows inside regions
# --------------------------------------------------------------------------


def test_rows_in_regions_pdf_passes_and_fails(monkeypatch, tmp_path):
    unit = tiny_unit(DEV_ID)
    use_corpus(monkeypatch, unit)
    good = write_bundle(tmp_path / "a", [unit])
    result = checks.check_rows_in_regions([good])
    assert result["passed"] and result["pdf_bundles"]["inside"] == 3
    # 0.4 pt out is tolerated, 0.6 pt is not, and a box below the region is reported too.
    boxes = {"1": [[20, 89.6, 590, 95]], "2": [[20, 120, 612.6, 125]], "3": [[20, 300, 590, 305]]}
    bad = write_bundle(tmp_path / "b", [unit], row_boxes=boxes)
    result = checks.check_rows_in_regions([bad])
    assert not result["passed"]
    assert result["pdf_bundles"]["outside"] == 2
    assert result["pdf_vertically_inside_but_wider"] == 1
    missing = write_bundle(tmp_path / "c", [unit], row_boxes={"1": [[20, 100, 590, 105]]})
    result = checks.check_rows_in_regions([missing])
    assert not result["passed"] and result["pdf_bundles"]["rows_without_line_box"] == 2


def _fec_bundle(folder: Path, unit, box):
    folder = write_bundle(folder, [unit])
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest.pop("layouts")
    manifest["family"] = "fec"
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    audit = {"table_id": unit["table_id"], "blocks": [{"page": 1, "rows": [
        {"row": r["index"], "label": r["label"], "box_pt": box} for r in unit["rows"]]}]}
    (folder / "source-audit.json").write_text(json.dumps(audit), encoding="utf-8")
    return folder


def test_rows_in_regions_fec_passes_and_fails(monkeypatch, tmp_path):
    unit = tiny_unit("fec/2024-tiny")
    use_corpus(monkeypatch, unit)
    assert checks.check_rows_in_regions([_fec_bundle(tmp_path / "a", unit, [28, 100, 583, 114])])["passed"]
    assert not checks.check_rows_in_regions([_fec_bundle(tmp_path / "b", unit, [28, 790, 583, 804])])["passed"]


def _html_bundle(folder: Path, unit, rendered, unresolved):
    folder = write_bundle(folder, [unit])
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest.pop("layouts")
    manifest["family"] = "sec-10k"
    region = manifest["units"][0]["regions"][0]
    region["row_indices"], region["unresolved_row_indices"] = rendered, unresolved
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


def test_rows_in_regions_html_passes_and_fails(monkeypatch, tmp_path):
    unit = tiny_unit("sec-10k/tiny", rows=("Alpha", "Heading only", "Beta", "Total"), values=("1200", "34", "1234"))
    for cell, row in zip(unit["cells"], (1, 3, 4)):
        cell["row"], cell["id"] = row, f"r{row}c1"
    unit["relations"] = [{"type": "sum", "sources": ["r1c1", "r3c1"], "target": "r4c1"}]
    use_corpus(monkeypatch, unit)
    result = checks.check_rows_in_regions([_html_bundle(tmp_path / "a", unit, [1, 3, 4], [2])])
    assert result["passed"] and result["html_unresolved_rows"] == [{"table_id": "sec-10k/tiny", "row": 2, "reference_cells": 0}]
    assert not checks.check_rows_in_regions([_html_bundle(tmp_path / "b", unit, [1, 3], [2])])["passed"]
    assert not checks.check_rows_in_regions([_html_bundle(tmp_path / "c", unit, [1, 2, 4], [3])])["passed"]


# --------------------------------------------------------------------------
# 8. baseline inputs
# --------------------------------------------------------------------------


def _raw(results: Path, tid, image, digest):
    folder = results / "validation" / "raw"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "x.json").write_text(json.dumps({"table_id": tid, "image": image, "image_sha256": digest}),
                                   encoding="utf-8")


def test_baseline_inputs_pass_and_fail(monkeypatch, tmp_path):
    unit = tiny_unit(VAL_ID)
    use_corpus(monkeypatch, unit)
    bundle = write_bundle(tmp_path / "b", [unit], image_bytes=[b"image"])
    image = "2026-09-tiny-p1.png"
    _raw(tmp_path / "good", VAL_ID, image, common.sha256(b"image"))
    result = checks.check_baseline_inputs([bundle], tmp_path / "good", expected={"validation": 1})
    assert result["passed"] and result["matched"] == 1
    _raw(tmp_path / "bad", VAL_ID, image, common.sha256(b"another image"))
    assert not checks.check_baseline_inputs([bundle], tmp_path / "bad", expected={"validation": 1})["passed"]
    (tmp_path / "none" / "validation" / "raw").mkdir(parents=True)
    result = checks.check_baseline_inputs([bundle], tmp_path / "none", expected={"validation": 0})
    assert not result["passed"] and "no raw record" in result["problems"][0]


# --------------------------------------------------------------------------
# 9. repeats
# --------------------------------------------------------------------------


def test_repeat_counts_on_tiny_statements(monkeypatch):
    may = tiny_unit("treasury-mts/2026-05-tiny", values=("1200", "34", "1234"))
    sep = tiny_unit("treasury-mts/2026-09-tiny", values=("1200", "1234", "2434"))
    other = tiny_unit("treasury-mts/2026-09-other", values=("1200", "34", "1234"))
    use_corpus(monkeypatch, may, sep, other)
    # 4+-digit cells of September: 1200, 1234, 2434 (tiny) and 1200, 1234 (other).
    # Only tiny's 1200 (same slug, row Alpha) repeats; "Beta 1234" stood under Total in May.
    assert checks.repeat_counts("2026-09", ["2026-05"]) == (1, 5)
    assert checks.value_alone_counts("2026-09", ["2026-05"]) == (4, 5)


def test_repeats_real_corpus():
    result = checks.check_repeats()
    assert result["passed"], result["problems"]
    cells = result["readings"]["cells"]
    assert (cells["september_in_may_to_august"]["repeated"], cells["september_in_may_to_august"]["of"]) == (1275, 4542)
    assert (cells["october_in_may_to_august"]["repeated"], cells["october_in_may_to_august"]["of"]) == (138, 2415)
    assert (cells["october_in_may_to_september"]["repeated"], cells["october_in_may_to_september"]["of"]) == (456, 2415)
    assert result["epa_containment"]["cells_found"] == result["epa_containment"]["cells_of_part"] == 62
    assert result["units_with_repeated_row_labels"] == 21


def test_repeats_fail_when_the_numbers_move(monkeypatch):
    monkeypatch.setattr(checks, "EXPECTED_UNITS_WITH_REPEATED_ROW_LABELS", 20)
    monkeypatch.setattr(checks, "EXPECTED_REPEATS", dict(checks.EXPECTED_REPEATS, october_in_may_to_august=(139, 2415)))
    result = checks.check_repeats()
    assert not result["passed"] and len(result["problems"]) == 2


# --------------------------------------------------------------------------
# run_all and require
# --------------------------------------------------------------------------


def test_run_all_never_raises_and_require_stops(monkeypatch, tmp_path):
    monkeypatch.setattr(checks, "check_manifest", lambda: 1 / 0)
    unit = tiny_unit(DEV_ID)
    report = checks.run_all([write_bundle(tmp_path / "b", [unit])], log=lambda _: None)
    assert not report["passed"] and len(report["checks"]) == 9
    assert "ZeroDivisionError" in report["checks"][0]["problems"][0]
    with pytest.raises(SystemExit, match="ZeroDivisionError"):
        checks.require(report)
    checks.require({"passed": True, "checks": [{"name": "x", "passed": True, "problems": []}]})


# --------------------------------------------------------------------------
# the real export bundles (skipped when they are not on this machine)
# --------------------------------------------------------------------------


def real_bundles():
    needed = [SEPTEMBER, TEST_EXPORT / "october", TEST_EXPORT / "census", TEST_EXPORT / "omb",
              *(TEST_EXPORT / "fec" / f"capstone-{p}" for p in "abcd")]
    html = sorted(p for p in (TEST_EXPORT / "html").glob("*") if (p / "manifest.json").is_file())
    if not all((p / "manifest.json").is_file() for p in needed) or len(html) != 19:
        pytest.skip("the real validation and test export bundles are not on this machine")
    return ([DEVELOPMENT] if (DEVELOPMENT / "manifest.json").is_file() else []) + needed + html


def test_real_bundles_pass_checks_3_to_8():
    bundles = real_bundles()
    leak = checks.check_leak_list(bundles)
    assert leak["passed"], leak["problems"]
    assert sorted((f["table_id"], f["figure"]) for f in leak["found"]) == [
        ("census-p60/2023-income-a2-two-or-more-races-2023-2013", "2015"),
        ("sec-10k/aapl-fy2023-balance-sheet", "15550061"),
        ("sec-10k/aapl-fy2023-balance-sheet", "15943425"),
    ]
    for check in (checks.check_notes_not_quoted, checks.check_distinguishable, checks.check_images_across_splits,
                  checks.check_rows_in_regions, checks.check_baseline_inputs):
        result = check(bundles)
        assert result["passed"], (result["name"], result["problems"][:5])
    rows = checks.check_rows_in_regions(bundles)
    assert [(u["table_id"], u["row"]) for u in rows["html_unresolved_rows"]] == [
        ("sec-10k/aapl-fy2023-shareholders-equity", 12), ("sec-10k/aapl-fy2023-shareholders-equity", 22)]
    assert checks.check_baseline_inputs(bundles)["raw_records"] == {"validation": 100, "test": 317}
