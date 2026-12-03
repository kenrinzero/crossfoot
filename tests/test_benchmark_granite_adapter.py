"""Synthetic OTSL cases for the Granite-Docling alignment adapter."""

import json

import pytest

pytest.importorskip("docling_core")

from benchmark.granite_adapter import MIN_SIMILARITY, adapt, similarity, words  # noqa: E402


MONTHS = "October November December January February March April May June July August September".split()
SHORT = "Oct. Nov. Dec. Jan. Feb. March April May June July Aug. Sept.".split()
COMPLETE = "complete row in published order"
BY_HEADER = "decoded month headers"
BY_SLOT = "decoded physical order"


def month_spec(labels, months=4):
    columns = MONTHS[:months] + ["Year to Date", "Comparable Period Prior F.Y."]
    return {
        "table_id": "test/unit", "images": ["page.png"],
        "instruction": f"Transcribe this table, {MONTHS[months-1]} FY2026.",
        "rows": [{"index": 2*n+1, "label": s} for n, s in enumerate(labels)],
        "columns": [{"index": 3*n+1, "label": s} for n, s in enumerate(columns)],
    }


def plain_spec(labels, columns=3):
    return {
        "table_id": "test/unit", "images": ["page.png"], "instruction": "Transcribe this table.",
        "rows": [{"index": n+1, "label": s} for n, s in enumerate(labels)],
        "columns": [{"index": n+1, "label": f"Column {n+1}"} for n in range(columns)],
    }


def heading(months=SHORT, prior="Com- parable Period Prior F.Y.", trailing=0):
    cols = ["Classification", *months, "Fiscal Year to Date", prior]
    return "".join("<ched>" + s for s in cols) + "<lcel>" * trailing + "<nl>"


def body(label, cells):
    row = "<fcel>" + label
    for cell in cells:
        row += cell if cell in ("<lcel>", "<ecel>") else "<fcel>" + cell
    return row + "<nl>"


def month_cells(n, blanks, pair=("105", "(76)"), width=14):
    cells = [str(i) for i in range(1, n + 1)] + ["<ecel>"] * blanks + list(pair)
    return cells + ["<ecel>"] * (width - len(cells))


def run_case(tmp_path, unit, rows, header=None, pages=None):
    input_path = tmp_path / "input.json"
    input_path.write_text(json.dumps(unit), encoding="utf-8")
    if pages is None:
        pages = {"page": (heading() if header is None else header) + "".join(rows)}
    for stem, text in pages.items():
        (tmp_path / f"{stem}.txt").write_text("<otsl>" + text + "</otsl>", encoding="utf-8")
    adapt(input_path, tmp_path, tmp_path)
    entries = json.loads((tmp_path / "predictions/test/unit.json").read_bytes())
    diag = json.loads((tmp_path / "alignment/test/unit.json").read_bytes())
    pred = {(e["row"], e["col"]): e["value"] for e in entries}
    assert len(pred) == len(entries), "duplicate coordinate"
    return pred, diag


def rules(diag):
    return [p["column_placement"]["rule"] for p in diag["placements"]]


@pytest.mark.parametrize("n", [8, 9, 10, 11, 12])
def test_complete_rows_keep_published_order_whatever_blank_columns_survive(tmp_path, n):
    labels = ["First", "Other", "Second", "Other", "Third"]
    unit = month_spec(labels, n)
    # Each row keeps a different number of the blank future months.
    kept = [k % (13 - n) for k in range(len(labels))]
    rows = [body(label, month_cells(n, blanks, (str(105 + k), "(76)")))
            for k, (label, blanks) in enumerate(zip(labels, kept))]
    pred, diag = run_case(tmp_path, unit, rows)
    assert rules(diag) == [COMPLETE] * len(labels)
    assert len(pred) == (n + 2) * len(labels)
    for k, row in enumerate(unit["rows"]):
        assert [pred[row["index"], c["index"]] for c in unit["columns"]] == (
            [str(i) for i in range(1, n + 1)] + [str(105 + k), "(76)"])


def test_complete_row_needs_no_peer_and_no_readable_header(tmp_path):
    unit = month_spec(["Sales"], 8)
    row = body("Sales", month_cells(8, 3, width=18))
    wanted = [str(i) for i in range(1, 9)] + ["105", "(76)"]
    clipped = heading(prior="Parable Period Prior F.Y.", trailing=4)
    for header in (clipped, "", heading() + heading()):
        pred, diag = run_case(tmp_path, unit, [row], header)
        assert "decoded_month_layout" not in diag["pages"][0]["tables"][0]
        assert rules(diag) == [COMPLETE]
        assert [pred[1, c["index"]] for c in unit["columns"]] == wanted


def test_incomplete_row_keeps_its_decoded_slots(tmp_path):
    unit = month_spec(["First", "Dropped", "No totals"], 10)
    dropped = [str(i) for i in range(1, 10)] + ["1,197", "1,718"] + ["<ecel>"] * 3
    no_totals = [str(i) for i in range(1, 11)] + ["<ecel>"] * 4
    rows = [body("First", month_cells(10, 1)), body("Dropped", dropped), body("No totals", no_totals)]
    pred, diag = run_case(tmp_path, unit, rows)
    assert rules(diag) == [COMPLETE, BY_HEADER, BY_HEADER]
    # The eleventh decoded slot is August, which was not requested.
    assert diag["placements"][1]["column_placement"]["unexpected_slots"] == [11]
    last = unit["columns"][-1]["index"]
    assert pred[3, 28] == "1,197" and pred[3, last + 11] == "1,718"
    assert (3, 31) not in pred and (3, 34) not in pred
    assert [pred[5, 3*i + 1] for i in range(10)] == [str(i) for i in range(1, 11)]
    assert (5, 31) not in pred and (5, 34) not in pred
    # Without a readable header the same row falls back to slot order.
    pred, diag = run_case(tmp_path, unit, rows, "")
    assert rules(diag) == [COMPLETE, BY_SLOT, BY_SLOT]
    assert pred[3, 31] == "1,718" and (3, 34) not in pred


def test_decoded_headers_place_summaries_on_an_uncollapsed_incomplete_row(tmp_path):
    unit = month_spec(["Sales"], 4)
    cells = ["3", "<ecel>", "4", "5", *(["<ecel>"] * 8), "12", "13"]
    pred, diag = run_case(tmp_path, unit, [body("Sales", cells)])
    assert rules(diag) == [BY_HEADER]
    assert pred == {(1, 1): "3", (1, 7): "4", (1, 10): "5", (1, 13): "12", (1, 16): "13"}
    assert diag["placements"][0]["column_placement"]["unexpected_slots"] == []


def test_printed_blank_markers_claim_a_column_and_literal_empties_do_not(tmp_path):
    unit = plain_spec(["Dots", "Stars", "Empties", "Shifted", "Wide"])
    rows = [
        body("Dots", [".....", "5", "....."]),
        body("Stars", ["(**)", "(**)", "-7"]),
        body("Empties", ["<ecel>", "5", "<ecel>"]),
        body("Shifted", ["1", "<ecel>", "2", "3"]),      # the model added an empty column
        body("Wide", ["1", "2", "3", "4"]),              # more numbers than requested columns
    ]
    pred, diag = run_case(tmp_path, unit, rows, "<ched>Item<ched>A<ched>B<ched>C<ecel><nl>")
    assert rules(diag) == [COMPLETE, COMPLETE, BY_SLOT, COMPLETE, BY_SLOT]
    assert pred == {
        (1, 2): "5", (2, 3): "-7", (3, 2): "5",
        (4, 1): "1", (4, 2): "2", (4, 3): "3",
        (5, 1): "1", (5, 2): "2", (5, 3): "3", (5, 7): "4",
    }
    assert diag["placements"][4]["column_placement"]["unexpected_slots"] == [4]


def test_blank_marker_in_a_future_month_blocks_the_complete_rule(tmp_path):
    unit = month_spec(["Sales"], 9)
    cells = month_cells(9, 3)
    cells[9] = "(**)"
    pred, diag = run_case(tmp_path, unit, [body("Sales", cells)])
    assert rules(diag) == [BY_HEADER]
    assert pred[1, 28] == "105" and pred[1, 31] == "(76)"
    assert len(pred) == 11


def test_spanned_run_of_numbers_is_read_as_adjacent_cells(tmp_path):
    unit = month_spec(["Business income"])
    row = body("Business income", ["1,234 -5 (6) 7.00", "<lcel>", "<lcel>", "<lcel>"] + ["<lcel>"] * 10)
    pred, diag = run_case(tmp_path, unit, [row])
    assert pred == {(1, 1): "1,234", (1, 4): "-5", (1, 7): "(6)", (1, 10): "7.00"}
    assert diag["placements"][0]["column_placement"]["decoded_slots"] == [1, 2, 3, 4]
    # Six numbers under a full-width span: months, then the two summaries in order.
    row = body("Business income", ["1 2 3 4 10 20"] + ["<lcel>"] * 13)
    pred, diag = run_case(tmp_path, unit, [row])
    assert rules(diag) == [COMPLETE]
    assert [pred[1, c["index"]] for c in unit["columns"]] == ["1", "2", "3", "4", "10", "20"]
    # Five numbers cannot be completed. The fifth sits in an unrequested month.
    row = body("Business income", ["1 2 3 4 9"] + ["<lcel>"] * 13)
    pred, diag = run_case(tmp_path, unit, [row])
    assert rules(diag) == [BY_HEADER]
    assert pred == {(1, 1): "1", (1, 4): "2", (1, 7): "3", (1, 10): "4", (1, 16 + 5): "9"}


@pytest.mark.parametrize("cells", [
    ["10 20 30 40", "<lcel>", "<lcel>"],             # the span covers only three slots
    ["10 20 xx 40", "<lcel>", "<lcel>", "<lcel>"],   # malformed number
    ["10 20 30 40"],                                 # no span at all
])
def test_unsupported_multi_number_text_stays_at_its_origin(tmp_path, cells):
    pred, _ = run_case(tmp_path, month_spec(["Sales"]), [body("Sales", cells)])
    assert pred == {(1, 1): cells[0]}


def test_vertical_header_link_resolves_only_the_same_column(tmp_path):
    unit = month_spec(["Taxes"])
    row = body("Taxes", ["1", "2", "3", "<ecel>"] + ["<ecel>"] * 8 + ["10", "20"])
    prior = "Comparable Period Prior F.Y."
    row_two = heading().rsplit("<ched>", 1)[0]
    top = "<ecel>" * 14 + "<ched>" + prior + "<nl>"
    pred, diag = run_case(tmp_path, unit, [row], top + row_two + "<ucel><nl>")
    table = diag["pages"][0]["tables"][0]
    assert table["leading_header_rows"][1]["vertical_links"] == [{"col": 14, "origin_row": 0, "text": prior}]
    assert table["decoded_month_layout"] == {"header_row": 1, "months": 4}
    assert pred == {(1, 1): "1", (1, 4): "2", (1, 7): "3", (1, 13): "10", (1, 16): "20"}
    for header in (
        top + row_two + "<ecel><nl>",  # same text directly above, no link
        "<ecel>" * 13 + "<ched>" + prior + "<ecel><nl>" + row_two + "<ucel><nl>",
        "<ecel>" * 14 + "<fcel>" + prior + "<nl>" + row_two + "<ucel><nl>",
    ):
        _, diag = run_case(tmp_path, unit, [row], header)
        assert "decoded_month_layout" not in diag["pages"][0]["tables"][0]
        assert rules(diag) == [BY_SLOT]


def test_contradictory_second_month_strip_defeats_the_layout(tmp_path):
    swapped = heading([SHORT[1], SHORT[0], *SHORT[2:]])
    wrong_summary = heading().replace("Fiscal Year to Date", "Previous Year")
    row = body("Taxes", ["1", "2", "3"])
    for conflict in (swapped, wrong_summary):
        for header in (heading() + conflict, conflict + heading()):
            _, diag = run_case(tmp_path, month_spec(["Taxes"]), [row], header)
            assert "decoded_month_layout" not in diag["pages"][0]["tables"][0]
    unit = month_spec(["Taxes"])
    unit["columns"][1]["label"] = "April"  # requested months are not consecutive
    _, diag = run_case(tmp_path, unit, [row])
    assert "decoded_month_layout" not in diag["pages"][0]["tables"][0]


def test_rows_match_by_label_in_order_across_pages(tmp_path):
    unit = plain_spec(["Agriculture: Other", "Defense: Procurement", "Defense: Other",
                       "Department of Energy", "Total--All Agencies"], 2)
    unit["images"] = ["first.png", "second.png"]
    header = "<ched>Classification<ched>This Month<ched>Year to Date<nl>"
    first = (header + body("Department of Agriculture:", ["<ecel>", "<ecel>"]) + body("Other", ["1", "2"])
             + body("Unrequested Bureau", ["3", "4"])
             + body("Department of Defense:", ["<ecel>", "<ecel>"]) + body("Procurement", ["5", "6"]))
    second = (header + body("Other", ["7", "8"]) + body("Department of Enerqy", ["9", "10"])
              + body("Grand total", ["11", "12"]))
    pred, diag = run_case(tmp_path, unit, [], pages={"first": first, "second": second})
    assert pred == {(1, 1): "1", (1, 2): "2", (2, 1): "5", (2, 2): "6",
                    (3, 1): "7", (3, 2): "8", (4, 1): "9", (4, 2): "10"}
    assert [p["image"] for p in diag["placements"]] == ["first.png", "first.png", "second.png", "second.png"]
    assert diag["unmatched_target_rows"] == [unit["rows"][4]]
    assert [r["label"] for r in diag["unmatched_source_rows"]] == ["Unrequested Bureau", "Grand total"]


def test_label_similarity_tolerates_a_misread_only_in_a_longer_label():
    assert similarity(words("Health Education Assitance Loans"),
                      words("Health Education Assistance Loans")) >= MIN_SIMILARITY
    # A one-word label has no second word to anchor it, and "Other" never matches loosely.
    assert similarity(words("Enerqy"), words("Energy")) < MIN_SIMILARITY
    assert similarity(words("Other"), words("Other Retirement")) == 0.0
    assert similarity(words("Other"), words("other")) == 1.0


def test_truncated_and_unparseable_output(tmp_path):
    unit = plain_spec(["First", "Second"], 2)
    input_path = tmp_path / "input.json"
    input_path.write_text(json.dumps(unit), encoding="utf-8")
    raw = tmp_path / "page.txt"
    raw.write_text("<otsl><ched>Item<ched>A<ched>B<nl>" + body("First", ["1", "2"]) + "<fcel>Second<fcel>3",
                   encoding="utf-8")
    adapt(input_path, tmp_path, tmp_path)
    prediction = tmp_path / "predictions/test/unit.json"
    assert json.loads(prediction.read_bytes()) == [
        {"row": 1, "col": 1, "value": "1"}, {"row": 1, "col": 2, "value": "2"}]
    assert b"\r" not in prediction.read_bytes()
    issues = json.loads((tmp_path / "alignment/test/unit.json").read_bytes())["pages"][0]["issues"]
    assert issues == ["table 0: missing end tag; kept complete rows only"]
    for text in ("The image shows a table.", None):
        raw.unlink()
        if text is not None:
            raw.write_text(text, encoding="utf-8")
        adapt(input_path, tmp_path, tmp_path)
        assert json.loads(prediction.read_bytes()) is None
        raw.touch()
