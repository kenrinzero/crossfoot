import json
from collections import defaultdict

import pytest

from benchmark import export, fec_tables, text
from benchmark.html_export import HTML_FAMILIES, make_instruction
from benchmark.regions import PILOT_UNITS
from tools.sourcecheck import ROOT


TAILS = {
    "treasury-mts": text.DEFAULT_TAIL, "census-p60": text.DEFAULT_TAIL, "omb": text.DEFAULT_TAIL,
    "fec": text.FEC_TAIL, "sec-10k": text.SEC_TAIL, "bls-cpi": text.BLS_TAIL,
}


def corpus():
    units = {}
    for path in sorted((ROOT / "tables").rglob("*.cells.json")):
        unit = json.loads(path.read_bytes())
        units[unit["table_id"]] = unit
    return units


UNITS = corpus()


def unit_instruction(unit):
    family = unit["table_id"].split("/", 1)[0]
    if unit["table_id"] in fec_tables.PAGES:
        return fec_tables.input_document(unit, ["p.png"])["instruction"]
    if family in HTML_FAMILIES:
        return make_instruction(unit, family)
    return text.instruction(unit["table_id"], TAILS[family])


def test_corpus_has_661_units_in_known_families():
    assert len(UNITS) == 661
    assert {table_id.split("/", 1)[0] for table_id in UNITS} == set(TAILS)


def test_instruction_carries_no_build_wording():
    for table_id, unit in UNITS.items():
        instruction = unit_instruction(unit)
        source = unit["source"]
        note = text.PART_NOTES.get(table_id, "")
        for field in ("table", "title", "period"):
            assert source[field], (table_id, field)
            # A part note may name a printed heading that equals a source field
            # (the Census year columns 2022 and 2023); nothing else may.
            assert source[field] not in instruction.replace(note, ""), (table_id, field)
            if source[field] in note:
                assert field == "period" and source[field] in {"2022", "2023"}, (table_id, field)
        if unit.get("unit_note"):
            assert unit["unit_note"] not in instruction, table_id


def test_instruction_is_lead_optional_note_and_family_tail():
    for table_id, unit in UNITS.items():
        tail = TAILS[table_id.split("/", 1)[0]]
        if table_id in fec_tables.PAGES:
            tail = fec_tables.ELECTORAL_TAIL if table_id == fec_tables.ELECTORAL else fec_tables.POPULAR_TAIL
        note = text.PART_NOTES.get(table_id)
        expected = f"{text.LEAD} {note} {tail}" if note else f"{text.LEAD} {tail}"
        assert unit_instruction(unit) == expected, table_id
    assert text.LEAD == "Transcribe the table shown in the images."


def test_every_part_note_names_a_corpus_unit_that_needs_one():
    # A note is written only where the unit's source page and labels equal another unit's.
    by_page_and_labels = defaultdict(set)
    for table_id, unit in UNITS.items():
        key = (unit["source"]["path"], unit["source"].get("page"),
               tuple(row["label"] for row in unit["rows"]), tuple(col["label"] for col in unit["columns"]))
        by_page_and_labels[key].add(table_id)
    twins = {table_id: ids - {table_id} for ids in by_page_and_labels.values() if len(ids) > 1
             for table_id in ids}
    assert text.PART_NOTES
    for table_id, note in text.PART_NOTES.items():
        assert table_id in UNITS, table_id
        assert table_id in twins, table_id
        assert note.strip() == note and note.endswith(".")
        # The note tells the unit apart from at least one unit with the same page and labels.
        assert any(text.PART_NOTES.get(other) != note for other in twins[table_id]), table_id


def test_the_exported_twins_have_part_notes():
    # Identical images and labels in the exported bundles: these units need a note, and no other unit has one.
    twins = [("a1-2022", "a1-2023"), ("a6-ft-2022", "a6-ft-2023"), ("a6-people-2022", "a6-people-2023"),
             ("b1-2022", "b1-2023")]
    assert set(text.PART_NOTES) == {f"census-p60/2023-income-{name}" for pair in twins for name in pair}
    for first, second in twins:
        notes = [text.PART_NOTES[f"census-p60/2023-income-{name}"] for name in (first, second)]
        assert notes[0] != notes[1]
        assert [note.endswith(f"heading {name[-4:]}.") for note, name in zip(notes, (first, second))] == [True, True]


def test_every_label_override_occurs_in_the_corpus():
    labels = {item["label"] for unit in UNITS.values() for kind in ("rows", "columns") for item in unit[kind]}
    assert text.LABEL_OVERRIDES
    for old, new in text.LABEL_OVERRIDES.items():
        assert old in labels, f"stale override {old!r}"
        assert new and new != old


def test_overrides_keep_indices_order_count_and_add_no_duplicate():
    changed = 0
    for table_id, unit in UNITS.items():
        for kind in ("rows", "columns"):
            before = unit[kind]
            after = text.relabel(before)
            assert [list(item) for item in after] == [list(item) for item in before], (table_id, kind)
            assert [item["index"] for item in after] == [item["index"] for item in before], (table_id, kind)
            old_labels = [item["label"] for item in before]
            new_labels = [item["label"] for item in after]
            assert len(set(new_labels)) == len(set(old_labels)), (table_id, kind)
            for old, new in zip(old_labels, new_labels):
                assert new == text.LABEL_OVERRIDES.get(old, old)
                changed += old != new
            assert all(item.keys() == {"index", "label"} for item in after)
            # The unit itself is never changed.
            assert [item["label"] for item in unit[kind]] == old_labels
    assert changed > 0


def test_model_input_applies_overrides_and_instruction():
    rows = [{"index": 1, "label": "Total Federal Funds (re-anchored)"}, {"index": 2, "label": "Grand Total"}]
    columns = [{"index": 6, "label": "Close of This Month — end (Account Balance)"}]
    document = text.model_input("treasury-mts/2026-05-probe", ["a.png"], rows, columns)
    assert document == {
        "table_id": "treasury-mts/2026-05-probe", "images": ["a.png"],
        "instruction": f"{text.LEAD} {text.DEFAULT_TAIL}",
        "rows": [{"index": 1, "label": "Total Federal Funds"}, {"index": 2, "label": "Grand Total"}],
        "columns": [{"index": 6, "label": "Close of This Month (Account Balance)"}],
    }
    assert rows[0]["label"] == "Total Federal Funds (re-anchored)"


def write_input(bundle, table_id, instruction, image=b"same image"):
    folder = bundle / "inputs" / table_id
    folder.mkdir(parents=True)
    (folder / "p1.png").write_bytes(image)
    document = {"table_id": table_id, "images": ["p1.png"], "instruction": instruction,
                "rows": [{"index": 1, "label": "Total"}], "columns": [{"index": 1, "label": "2022"}]}
    (folder / "input.json").write_text(json.dumps(document), encoding="utf-8")


def test_distinguishability_check_fails_on_a_twin_and_passes_once_a_note_differs(tmp_path, monkeypatch):
    first, second = tmp_path / "one", tmp_path / "two"
    write_input(first, "census-p60/probe-2022", text.instruction("census-p60/probe-2022"))
    write_input(second, "census-p60/probe-2023", text.instruction("census-p60/probe-2023"))
    write_input(second, "census-p60/probe-other", text.instruction("census-p60/probe-other"), b"other image")
    assert text.indistinguishable([first, second]) == [["census-p60/probe-2022", "census-p60/probe-2023"]]
    assert text.indistinguishable([first]) == [] and text.indistinguishable([second]) == []
    assert text.main([str(first), str(second)]) == 1

    monkeypatch.setitem(text.PART_NOTES, "census-p60/probe-2023", "Transcribe only the columns under the heading 2023.")
    (second / "inputs/census-p60/probe-2023/input.json").unlink()
    (second / "inputs/census-p60/probe-2023/p1.png").unlink()
    (second / "inputs/census-p60/probe-2023").rmdir()
    write_input(second, "census-p60/probe-2023", text.instruction("census-p60/probe-2023"))
    assert text.indistinguishable([first, second]) == []
    assert text.main([str(first), str(second)]) == 0


def test_export_records_indistinguishable_units_and_fails(tmp_path, monkeypatch):
    def twin(table_id, layout, bundle, **kwargs):
        write_input(bundle, table_id, text.instruction("treasury-mts/2026-06-probe"))
        return {"table_id": table_id, "layout": layout.name, "regions": []}

    monkeypatch.setattr(export, "export_unit", twin)
    layout = export.Layout("probe", PILOT_UNITS.__contains__, None, None, "test")
    manifest = export.export_bundle(tmp_path / "out", list(PILOT_UNITS), layouts={"probe": layout},
                                    log=lambda _: None)
    assert manifest["indistinguishable_units"] == [sorted(PILOT_UNITS)]
    written = json.loads((tmp_path / "out/manifest.json").read_bytes())
    assert written["indistinguishable_units"] == [sorted(PILOT_UNITS)]

    monkeypatch.setattr(export, "export_bundle", lambda *args, **kwargs: manifest)
    assert export.main([str(tmp_path / "again"), "--units", *PILOT_UNITS]) == 1
    manifest["indistinguishable_units"] = []
    assert export.main([str(tmp_path / "again"), "--units", *PILOT_UNITS]) == 0


@pytest.mark.parametrize("old", sorted(text.LABEL_OVERRIDES))
def test_override_keys_match_corpus_bytes(old):
    # A key with a non-ASCII character (the em dash) must equal the corpus bytes,
    # which hold it either escaped or as UTF-8.
    forms = {json.dumps(old).encode("ascii"), json.dumps(old, ensure_ascii=False).encode("utf-8")}
    hits = [path for path in (ROOT / "tables").rglob("*.cells.json")
            if any(form in path.read_bytes() for form in forms)]
    assert hits, old


# --------------------------------------------------------------------------
# literal text, distinguishability key, per-unit overrides
# --------------------------------------------------------------------------


def test_lead_and_tails_are_pinned():
    assert text.LEAD == "Transcribe the table shown in the images."
    assert text.DEFAULT_TAIL == (
        "Return each number with its published row and column index. "
        "Remove thousands separators and write parenthesized amounts as negatives. "
        "Leave dots, dashes and (**) empty.")
    assert text.FEC_TAIL == (
        "Join the five printed blocks by state and column heading. "
        "Return vote counts at the requested row and column indices. Leave empty cells blank.")
    assert fec_tables.ELECTORAL_TAIL == (
        "Return electoral votes at the requested row and column indices. "
        "Put the number on the line below the table in the first column of the last row. "
        "Leave empty cells blank.")
    assert fec_tables.POPULAR_TAIL == (
        "Use only the requested column headings. Return numbers at the requested row and column indices. "
        "Remove thousands separators. Keep percentages as printed without the percent sign. "
        "Leave empty cells blank.")
    assert text.SEC_TAIL == (
        "Return each number at its requested row and column index. "
        "Remove dollar signs and thousands separators, write parenthesized amounts as negatives, "
        "and leave blank or dash cells empty.")
    assert text.BLS_TAIL == (
        "Return each relative importance figure at its requested row and column index. "
        "Leave empty cells blank.")


def write_document(bundle, table_id, rows=("Total",), columns=("2022",)):
    folder = bundle / "inputs" / table_id
    folder.mkdir(parents=True)
    (folder / "p1.png").write_bytes(b"same image")
    document = {"table_id": table_id, "images": ["p1.png"], "instruction": text.instruction(table_id),
                "rows": [{"index": i, "label": label} for i, label in enumerate(rows, 1)],
                "columns": [{"index": i, "label": label} for i, label in enumerate(columns, 1)]}
    (folder / "input.json").write_text(json.dumps(document), encoding="utf-8")


def test_units_differing_only_in_row_or_column_labels_are_distinct(tmp_path):
    write_document(tmp_path / "base", "omb/probe-a")
    write_document(tmp_path / "base", "omb/probe-b")
    assert text.indistinguishable([tmp_path / "base"]) == [["omb/probe-a", "omb/probe-b"]]
    write_document(tmp_path / "rows", "omb/probe-a")
    write_document(tmp_path / "rows", "omb/probe-b", rows=("Grand total",))
    assert text.indistinguishable([tmp_path / "rows"]) == []
    write_document(tmp_path / "columns", "omb/probe-a")
    write_document(tmp_path / "columns", "omb/probe-b", columns=("2023",))
    assert text.indistinguishable([tmp_path / "columns"]) == []


def test_unit_label_overrides_name_existing_labels_and_add_no_duplicate():
    assert text.UNIT_LABEL_OVERRIDES
    for table_id, overrides in text.UNIT_LABEL_OVERRIDES.items():
        assert table_id in UNITS, table_id
        unit = UNITS[table_id]
        for old, new in overrides.items():
            assert new and new != old
            assert any(item["label"] == old for kind in ("rows", "columns") for item in unit[kind]), (table_id, old)
        for kind in ("rows", "columns"):
            before = [item["label"] for item in unit[kind]]
            after = text.relabel(unit[kind], table_id)
            assert [item["index"] for item in after] == [item["index"] for item in unit[kind]]
            assert len({item["label"] for item in after}) == len(set(before)), (table_id, kind)


def test_may_table8_column_matches_june_to_october():
    may = "treasury-mts/2026-05-table8-investments"
    assert [c["label"] for c in text.relabel(UNITS[may]["columns"], may)] == [
        "Beginning of This Year", "Beginning of This Month", "Close of This Month"]
    for month in ("06", "07", "08", "09", "10"):
        table_id = f"treasury-mts/2026-{month}-table8-investments"
        assert [c["label"] for c in text.relabel(UNITS[table_id]["columns"], table_id)] == [
            "Beginning of This Year", "Beginning of This Month", "Close of This Month"], table_id
    # Without the unit's id the per-unit table does not apply.
    assert [c["label"] for c in text.relabel(UNITS[may]["columns"])][1] == "Close of Prior Month"


# --------------------------------------------------------------------------
# what each builder writes
# --------------------------------------------------------------------------

PROBE_ROWS = [{"index": 1, "label": "Total Federal Funds (re-anchored)"},
              {"index": 2, "label": "Percentage: (share of national total popular vote)"}]
PROBE_COLUMNS = [{"index": 1, "label": "Close of This Month — end (Account Balance)"},
                 {"index": 2, "label": "Close of Prior Month"}]


def probe_unit(table_id):
    return {"table_id": table_id, "rows": PROBE_ROWS, "columns": PROBE_COLUMNS,
            "source": {"path": "x", "table": "Probe Table 99", "title": "probe title", "period": "Probe 1999"}}


def assert_builder_output(document, unit, images, tail):
    table_id = unit["table_id"]
    assert document == {
        "table_id": table_id, "images": images, "instruction": text.instruction(table_id, tail),
        "rows": text.relabel(unit["rows"], table_id), "columns": text.relabel(unit["columns"], table_id),
    }
    instruction = document["instruction"].replace(text.PART_NOTES.get(table_id, ""), "")
    for field in ("table", "title", "period"):
        assert unit["source"][field] not in instruction, (table_id, field)


def assert_probe_relabelled(document):
    assert [r["label"] for r in document["rows"]] == ["Total Federal Funds", "Percentage:"]
    assert [c["label"] for c in document["columns"]][0] == "Close of This Month (Account Balance)"


def test_core_builder_writes_the_fixed_instruction_and_overridden_labels():
    from benchmark import core

    def build(unit):
        ctx = core.UnitContext(unit["table_id"], ROOT, unit, None, [])
        return core.input_document(ctx, ["p1.png", "p2.png"])

    for table_id, unit in UNITS.items():
        if table_id.split("/", 1)[0] in ("treasury-mts", "census-p60", "omb"):
            assert_builder_output(build(unit), unit, ["p1.png", "p2.png"], text.DEFAULT_TAIL)
    probe = probe_unit("treasury-mts/2026-05-table8-investments")
    document = build(probe)
    assert_builder_output(document, probe, ["p1.png", "p2.png"], text.DEFAULT_TAIL)
    assert_probe_relabelled(document)
    assert document["columns"][1]["label"] == "Beginning of This Month"


def test_pilot_builder_writes_the_fixed_instruction_and_overridden_labels(tmp_path):
    from benchmark import pilot

    pilot.export_pilot(tmp_path / "out")
    for table_id in PILOT_UNITS:
        unit = UNITS[table_id]
        written = json.loads((tmp_path / "out/inputs" / table_id / "input.json").read_bytes())
        assert_builder_output(written, unit, written["images"], text.DEFAULT_TAIL)
        assert_builder_output(pilot.input_document(unit, ["p.png"]), unit, ["p.png"], text.DEFAULT_TAIL)
    probe = probe_unit("treasury-mts/2026-06-probe")
    document = pilot.input_document(probe, ["p.png"])
    assert_builder_output(document, probe, ["p.png"], text.DEFAULT_TAIL)
    assert_probe_relabelled(document)


def test_fec_export_writes_the_fixed_instruction_and_overridden_labels(tmp_path):
    pytest.importorskip("pdfplumber")
    from benchmark import fec

    fec.export(tmp_path / "out", "a")
    table_id = fec.PREFIX + "a"
    written = json.loads((tmp_path / "out/inputs" / table_id / "input.json").read_bytes())
    assert_builder_output(written, UNITS[table_id], written["images"], text.FEC_TAIL)
    assert len(written["images"]) == 5
    probe = probe_unit("fec/probe")
    document = fec.input_document(probe, ["p.png"])
    assert_builder_output(document, probe, ["p.png"], text.FEC_TAIL)
    assert_probe_relabelled(document)


def test_html_builder_writes_the_fixed_instruction_and_overridden_labels(tmp_path):
    from benchmark import html_export

    for table_id, unit in UNITS.items():
        family = table_id.split("/", 1)[0]
        if family in HTML_FAMILIES:
            images = [f"{table_id.split('/')[1]}.png"]
            assert_builder_output(html_export.input_document(unit, family, images), unit, images, TAILS[family])
    for family in HTML_FAMILIES:
        probe = probe_unit(f"{family}/probe")
        document = html_export.input_document(probe, family, ["p.png"])
        assert_builder_output(document, probe, ["p.png"], TAILS[family])
        assert_probe_relabelled(document)
    try:
        browser = html_export.find_browser()
    except FileNotFoundError:
        pytest.skip("Pinned headless Chromium binary not installed")
    table_id = html_export.DEFAULT_UNIT
    html_export.export(tmp_path / "out", table_id, browser=browser)
    written = json.loads((tmp_path / "out/inputs" / table_id / "input.json").read_bytes())
    assert_builder_output(written, UNITS[table_id], written["images"], text.SEC_TAIL)
