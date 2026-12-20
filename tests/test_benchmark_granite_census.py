"""Synthetic OTSL checks for the opt-in P60 symbol rules."""

import json
from pathlib import Path

import pytest

pytest.importorskip("docling_core")

from benchmark import granite_adapter as frozen, granite_census as census  # noqa: E402
from benchmark.scorer import score_unit  # noqa: E402


TID = "census-p60/2023-income-example"
HEADER = "<ched>Series<ched>First<ched>Second<ched>Third<nl>"


def grid(stub="Example", values="<fcel>N<fcel>*–1.50<fcel>Z"):
    return "<otsl>" + HEADER + f"<fcel>{stub}{values}<nl></otsl>"


def inputs(tmp_path, pages, labels=("Example",), tid=TID):
    root, raw = tmp_path / "inputs", tmp_path / "raw"
    images = [f"page-{n}.png" for n in range(len(pages))]
    doc = {"table_id": tid, "images": images,
           "rows": [{"index": 10 + i, "label": label} for i, label in enumerate(labels)],
           "columns": [{"index": 2, "label": "First"}, {"index": 4, "label": "Second"},
                       {"index": 9, "label": "Third"}]}
    frozen.save(root / "input.json", doc)
    raw.mkdir()
    for name, page in zip(images, pages):
        (raw / Path(name).with_suffix(".txt")).write_text(page, encoding="utf-8")
    return ["--inputs", str(root), "--raw-dir", str(raw), "--bundle", str(tmp_path / "run")]


def read_run(tmp_path, folder):
    rel = TID + ".json"
    return tuple(json.loads((tmp_path / folder / key / rel).read_bytes())
                 for key in ("predictions", "alignment"))


def compare(tmp_path, *pages, labels=("Example",)):
    args = inputs(tmp_path, pages, labels)
    frozen.adapt(Path(args[1]) / "input.json", Path(args[3]), tmp_path / "old")
    old, info = read_run(tmp_path, "old")
    assert census.main(args) == 0
    new, audit = read_run(tmp_path, "run")
    assert audit["placements"] == info["placements"]
    assert audit["base_adapter_sha256"] == info["adapter_sha256"]
    assert audit["base_adapter_revision"] == 6
    assert audit["adapter_revision"] == "census-symbols-1"
    assert audit["predicted_entries"] == len(new or [])
    assert (old, info) == read_run(tmp_path, "old")
    return old, new, audit


def test_symbols_preserve_sparse_columns_and_scale(tmp_path):
    old, new, audit = compare(tmp_path, grid())
    assert [e["value"] for e in old] == ["N", "*–1.50", "Z"]
    assert new == [{"row": 10, "col": 4, "value": "-1.50"}, {"row": 10, "col": 9, "value": "0"}]
    assert [c["raw"] for c in audit["symbol_changes"]] == ["N", "*–1.50", "Z"]
    assert [c["after"] for c in audit["symbol_changes"]] == [None, "-1.50", "0"]
    unit = {"cells": [dict(e, id=f"r10c{e['col']}", role="standalone") for e in new], "relations": []}
    assert score_unit(unit, old)["matches"] == 0
    assert score_unit(unit, new)["matches"] == 2


def test_multiple_pages_and_trailing_padding(tmp_path):
    old, new, audit = compare(tmp_path, grid(values="<fcel>0<fcel>12<fcel>-4"),
                              grid("Another.", "<fcel>X<fcel>*−1,234.50<fcel>3<ecel><ecel>"),
                              labels=("Example", "Another"))
    assert new[:3] == old[:3]
    assert new[3:] == [{"row": 11, "col": 4, "value": "-1,234.50"}, {"row": 11, "col": 9, "value": "3"}]
    assert audit["symbol_changes"][1]["raw"] == "*−1,234.50"


@pytest.mark.parametrize("value", ["*", "**1.2", "*1,23", "*1%", "*1 2", "*N", "NZ", "(X)", "Z.", "n", "−3.4"])
def test_other_text_keeps_its_original_interpretation(tmp_path, value):
    old, new, audit = compare(tmp_path, grid(values=f"<fcel>1<fcel>{value}<fcel>3"))
    assert old == new and not audit["symbol_changes"]


@pytest.mark.parametrize("page", [
    grid(values="<fcel>2<fcel>*1<sup>2</sup>3<fcel>Z<sup>1</sup>7"),
    grid(values="<fcel>*2<lcel><fcel>1"),
    grid(values="<fcel>*2<ecel><fcel>1"),
    grid(values="<fcel>*2<fcel>3<fcel>4<fcel>5"),
    grid().replace("</otsl>", ""),
    grid() + grid(),
    grid() + "<fcel>extra",
    "no table",
])
def test_unproven_raw_cells_are_untouched(tmp_path, page):
    old, new, audit = compare(tmp_path, page)
    assert old == new and not audit["symbol_changes"]


@pytest.mark.parametrize("qualifier", ["legacy", "redesigned", "updated processing"])
def test_no_qualified_or_repeated_year_or_footnote_repair(tmp_path, qualifier):
    name = f"2017 ({qualifier})"
    old, new, audit = compare(tmp_path, grid(name), grid("2017"), grid("2019¹"),
                              labels=(name, "2017", "2019"))
    assert old and old == new and not audit["symbol_changes"]


def test_explicit_blank_separator_keeps_raw_offset(tmp_path):
    page = grid().replace(HEADER, HEADER + "<nl>")
    _, new, audit = compare(tmp_path, page)
    assert new[-1]["value"] == "0" and len(audit["symbol_changes"]) == 3


@pytest.mark.parametrize("linked", [
    "<fcel>Second<fcel>4<ucel><fcel>6",
    "<nl><ucel><fcel>4<fcel>2<fcel>6",
    "<fcel>Second<fcel>4<xcel><fcel>6",
])
def test_link_from_next_row_keeps_original_tokens(tmp_path, linked):
    old, new, audit = compare(tmp_path, grid().replace("</otsl>", linked + "<nl></otsl>"))
    assert old == new and not audit["symbol_changes"]


@pytest.mark.parametrize("second", ["2018", "2018¹", "2018 (legacy)", "2018<sup>2</sup>"])
def test_year_has_a_rival_on_another_page(tmp_path, second):
    page = grid("2018").replace("</otsl>", "<fcel>2019<fcel>1<fcel>2<fcel>3<nl></otsl>")
    old, new, audit = compare(tmp_path, page, grid(second), labels=("2018", "2019"))
    assert old and old == new and not audit["symbol_changes"]


def test_later_column_group_overrides_apparent_completeness(tmp_path):
    top = HEADER.replace("Series", "Series<ched>Other<ched>Other<ched>Other")
    page = grid().replace(HEADER, top).replace("Z<nl>", "Z<ecel><ecel><ecel><nl>")
    old, new, audit = compare(tmp_path, page)
    assert audit["pages"][0]["tables"][0]["decoded_column_block"]["slots"] == [4, 5, 6]
    assert old and old == new and not audit["symbol_changes"]


@pytest.mark.parametrize("top", [
    "<ched>Series<ched>Second<ched>First<ched>Third<nl>",
    HEADER + "<fcel>Earlier<fcel>4<fcel>5<fcel>6<nl><fcel>Series<fcel>Third<fcel>Second<fcel>First<nl>",
])
def test_reordered_columns_do_not_turn_markers_into_numbers(tmp_path, top):
    old, new, audit = compare(tmp_path, grid().replace(HEADER, top))
    assert old and old == new and not audit["symbol_changes"]


def test_single_requested_label_but_repeated_in_the_output(tmp_path):
    page = grid().replace("</otsl>", "<fcel>Next<fcel>1<fcel>2<fcel>3<nl></otsl>")
    old, new, audit = compare(tmp_path, page, grid("Example."), labels=("Example", "Next"))
    assert old and old == new and not audit["symbol_changes"]


def test_input_family_and_fresh_output(tmp_path):
    args = inputs(tmp_path, [grid()], tid="treasury-mts/2026-05-table1")
    with pytest.raises(ValueError):
        census.main(args)
    assert not (tmp_path / "run").exists()
    (tmp_path / "run").mkdir()
    with pytest.raises(FileExistsError):
        census.main(args)
