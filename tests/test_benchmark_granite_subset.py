"""Synthetic OTSL only. The published adapter and earlier predictions remain untouched."""

from itertools import product
import json
from pathlib import Path

import pytest

pytest.importorskip("docling_core")

from benchmark import granite_adapter as frozen, granite_subset as subset  # noqa: E402
from benchmark.scorer import score_unit  # noqa: E402


HEADINGS = ["Amber", "Blue", "Coral", "Dune", "Elm", "Frost"]
INDICES = [10, 20, 50]


def spec(labels, columns, name="example"):
    return {
        "table_id": f"example/{name}", "images": ["page.png"],
        "rows": [{"index": 2 * k + 1, "label": label} for k, label in enumerate(labels)],
        "columns": [{"index": i, "label": c} for i, c in zip(INDICES, columns)],
    }


def header(names=HEADINGS):
    return "<ched>Region" + "".join("<ched>" + s for s in names) + "<nl>"


def body(label, cells):
    return "<fcel>" + label + "".join("<ecel>" if s is None else "<fcel>" + s for s in cells) + "<nl>"


def otsl(data, top=None):
    return "<otsl>" + (header() if top is None else top) + data + "</otsl>"


def coords(prediction):
    result = {(p["row"], p["col"]): p["value"] for p in prediction}
    assert len(result) == len(prediction)
    return result


@pytest.mark.parametrize("start", [0, 3])
def test_every_six_column_mask_including_the_complete_row_trap(start):
    masks = list(product([False, True], repeat=6))
    labels = [chr(65 + n // 26) + chr(65 + n % 26) for n in range(64)]
    raw = otsl("".join(body(label, [str(k + 11) if used else None for k, used in enumerate(mask)])
                       for label, mask in zip(labels, masks)))
    unit = spec(labels, HEADINGS[start:start+3])
    expected = {(2 * i + 1, index): str(11 + slot)
                for i, mask in enumerate(masks)
                for index, slot in zip(INDICES, range(start, start + 3)) if mask[slot]}

    # Revision 6 finds the right headings but maps all three claims even when
    # some or all of them belong to the unrequested half.
    part, = frozen.chunks(raw)
    rows, table = frozen.parse_table(part[0], "page.png", 0)
    block, _ = frozen.column_block(HEADINGS[start:start+3], table)
    assert block["slots"] == list(range(start + 1, start + 4))
    errors = 0
    for i, row in enumerate(rows, 1):
        placed, _ = frozen.place(row, INDICES, None, block)
        if placed != [(c, expected[2*i+1, c]) for c in INDICES if (2*i+1, c) in expected]:
            assert sum(masks[i]) == 3
            errors += 1
    assert errors == 19

    result, info = subset.align(unit, raw)
    assert coords(result) == expected
    assert len(expected) == 96
    assert info["selected_slots"] == block["slots"]
    assert info["predicted_entries"] == 96


def test_sparse_row_uses_named_slots_even_when_some_claims_are_blank_markers():
    unit = spec(["AA", "BB", "CC"], HEADINGS[3:])
    raw = otsl(body("AA", [None, "92", None, None, "95", "96"])
               + body("BB", ["13", None, None, "-", "0", None])
               + body("CC", ["41", "42", "43", None, None, None]))
    result, info = subset.align(unit, raw)
    assert coords(result) == {(1, 20): "95", (1, 50): "96", (3, 20): "0"}
    assert info["placements"][0]["ignored_slots"] == [2]
    assert info["placements"][2]["ignored_slots"] == [1, 2, 3]


def test_short_and_merged_rows_abstain_without_losing_a_valid_neighbor():
    raw = otsl(body("AA", ["12", "13", "14"])
               + "<fcel>BB<ecel><ecel><ecel><fcel>41 42<lcel><fcel>43<nl>"
               + body("CC", [None, None, None, "25", "26", "27"]))
    result, info = subset.align(spec(["AA", "BB", "CC"], HEADINGS[3:]), raw)
    assert coords(result) == {(5, 10): "25", (5, 20): "26", (5, 50): "27"}
    assert [r["row_index"] for r in info["abstained_rows"]] == [1, 3]
    assert "width" in info["abstained_rows"][0]["reason"]


@pytest.mark.parametrize("top", [
    "", header(HEADINGS[3:] * 2), header(HEADINGS[:-1] + ["Fog"]),
    header(HEADINGS[:3] + ["Dune", "Frost", "Elm"]), header() + header(),
    header().replace("<ched>Blue", "<ecel>"), header().replace("<ched>Blue", "<lcel>"), header().replace("Blue", ""),
])
def test_incomplete_ambiguous_or_damaged_header_never_falls_back_to_count(top):
    result, info = subset.align(spec(["AA"], HEADINGS[3:]), otsl(body("AA", ["1", "2", "3", None, None, None]), top))
    assert result == [] and info["issues"]


def test_missing_stub_cannot_borrow_a_previous_blank_rows_label():
    raw = otsl(body("AA", [None] * 6) + "<ecel><ecel><ecel><ecel><fcel>41<ecel><ecel><nl>"
               + body("CC", [None] * 5 + ["46"]))
    result, info = subset.align(spec(["AA", "BB", "CC"], HEADINGS[3:]), raw)
    assert coords(result) == {(5, 50): "46"}
    assert info["abstained_rows"][0]["row_index"] == 1


@pytest.mark.parametrize("tag", ["<ched>", "<fcel>"])
def test_no_stale_column_map_below_another_header(tag):
    swapped = header([*HEADINGS[:3], "Elm", "Dune", "Frost"]).replace("<ched>", tag)
    raw = otsl(body("AA", [None] * 5 + ["17"]) + swapped + body("BB", [None] * 3 + ["35", None, None]))
    result, info = subset.align(spec(["AA", "BB"], HEADINGS[3:]), raw)
    assert coords(result) == {(1, 50): "17"}
    assert info["abstained_rows"][0]["row_index"] == 3


def test_empty_structural_rows_do_not_shift_width_checks():
    raw = otsl("<nl>" + body("AA", ["11", "12", "13"]) + "<nl><nl>" + body("BB", [None] * 5 + ["25"]))
    result, info = subset.align(spec(["AA", "BB"], HEADINGS[3:]), raw)
    assert coords(result) == {(3, 50): "25"}
    assert info["abstained_rows"][0]["row_index"] == 1


@pytest.mark.parametrize("title", [
    "", "<ched>Table 1<ched>Annual counts" + "<lcel>" * 5 + "<nl>",
    "<ched>Table 1 Annual counts" + "<lcel>" * 6 + "<nl>",
])
def test_explicit_numbered_headings_below_a_spanning_title(title):
    names = [f"Area {n}" for n in range(1, 7)]
    raw = otsl(body("AA", ["14", None, None, None, "18", "19"]), title + header(names))
    result, info = subset.align(spec(["AA"], names[3:]), raw)
    assert coords(result) == {(1, 20): "18", (1, 50): "19"}
    assert info["selected_slots"] == [4, 5, 6]


def test_repeated_group_subheadings_are_not_a_flat_header():
    top = ("<ched>Region<ched>Area 1<lcel><ched>Area 2<lcel><ched>Area 3<lcel><nl>"
           "<ucel>" + "<ched>North<ched>South" * 3 + "<nl>")
    raw = otsl(body("AA", ["14", None, None, None, "18", "19"]), top)
    result, info = subset.align(spec(["AA"], ["North", "South"]), raw)
    assert result == [] and info["issues"]


def test_reordered_numeric_header_tagged_as_ordinary_cells_ends_the_grid():
    names = [f"Area {n}" for n in range(1, 7)]
    changed = header(names[3:] + names[:3]).replace("<ched>", "<fcel>")
    raw = otsl(body("AA", [None] * 5 + ["8"]) + changed + body("BB", [None] * 5 + ["9"]), header(names))
    result, info = subset.align(spec(["AA", "BB"], names[3:]), raw)
    assert coords(result) == {(1, 50): "8"}
    assert info["abstained_rows"][0]["row_index"] == 3


def test_unrequested_slots_are_filtered_on_either_side_and_percentages_keep_scale():
    unit = spec(["AA", "Percentage:"], ["blue", "Coral", "Dune"])
    raw = otsl(body("AA", ["6", None, "1,002", None, "4", None])
               + body("Percentage:", [None, "0.00%", "0.42%", "1.25%", None, None]))
    result, info = subset.align(unit, raw)
    assert info["selected_slots"] == [2, 3, 4]
    expected = {(1, 20): "1,002", (3, 10): "0.00", (3, 20): "0.42", (3, 50): "1.25"}
    assert coords(result) == expected
    reference = {"cells": [{"id": f"r{r}c{c}", "row": r, "col": c, "value": v.replace(",", ""),
                             "role": "standalone"} for (r, c), v in expected.items()], "relations": []}
    assert score_unit(reference, result)["matches"] == 4


def test_terminal_partial_row_and_total_parse_failure():
    unit = spec(["AA", "BB"], HEADINGS[:3])
    raw = "<otsl>" + header() + body("AA", ["1", None, None, None, None, None]) + "<fcel>BB<fcel>2"
    result, info = subset.align(unit, raw)
    assert coords(result) == {(1, 10): "1"} and info["issues"]
    assert subset.align(unit, "no table")[0] is None
    assert subset.align(unit, raw + "<otsl>" + header() + "</otsl>")[0] == []


def test_cli_uses_only_model_inputs_and_raw_text_and_refuses_overwrite(tmp_path):
    folder, raw_dir, run = [tmp_path / name for name in ("inputs", "raw", "run")]
    raw_dir.mkdir()
    raw = raw_dir / "page.txt"
    raw.write_text(otsl(body("AA", [None, "12", None, None, "15", "16"])), encoding="utf-8")
    for name, headings in (("left", HEADINGS[:3]), ("right", HEADINGS[3:])):
        path = folder / "example" / name / "input.json"
        frozen.save(path, spec(["AA"], headings, name))
    args = ["--inputs", str(folder), "--raw-dir", str(raw_dir), "--bundle", str(run)]
    assert subset.main(args) == 0
    for name, expected in (("left", {(1, 20): "12"}), ("right", {(1, 20): "15", (1, 50): "16"})):
        relative = f"example/{name}.json"
        assert coords(json.loads((run / "predictions" / relative).read_bytes())) == expected
        audit = json.loads((run / "alignment" / relative).read_bytes())
        assert audit["adapter_revision"] != frozen.ADAPTER_REVISION == 6
        assert audit["base_adapter_sha256"] == frozen.sha(Path(frozen.__file__))
        assert audit["raw_sha256"] == frozen.sha(raw)
    with pytest.raises(FileExistsError):
        subset.main(args)


def test_batch_refuses_missing_raw_without_saving_partial_output(tmp_path):
    for i in ("a", "b"):
        unit = spec(["AA"], HEADINGS[:3], i)
        unit["images"] = [i + ".png"]
        frozen.save(tmp_path / "inputs" / i / "input.json", unit)
    (tmp_path / "a.txt").write_text(otsl(body("AA", ["11"] + [None] * 5)), encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        subset.main(["--inputs", str(tmp_path / "inputs"), "--raw-dir", str(tmp_path),
                     "--bundle", str(tmp_path / "run")])
    assert not (tmp_path / "run").exists()
