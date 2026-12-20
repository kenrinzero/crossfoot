"""Synthetic OTSL cases for the Granite-Docling alignment adapter."""

import json
from pathlib import Path

import pytest

pytest.importorskip("docling_core")

import benchmark.granite_adapter as granite_adapter  # noqa: E402
from benchmark.granite_adapter import ADAPTER_REVISION, MIN_SIMILARITY, adapt, similarity, words  # noqa: E402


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


# ---------------------------------------------------------------- revision 6 rules

def labelled_spec(rows, columns, images=("page.png",)):
    return {
        "table_id": "test/unit", "images": list(images), "instruction": "Transcribe this table.",
        "rows": [{"index": n+1, "label": s} for n, s in enumerate(rows)],
        "columns": [{"index": n+1, "label": s} for n, s in enumerate(columns)],
    }


def heading_line(label, width):
    return "<srow>" + label + "<lcel>" * (width - 1) + "<nl>"


HEADER_ABC = "<ched>Item<ched>A<ched>B<nl>"


def test_alignment_record_carries_the_revision(tmp_path):
    _, diag = run_case(tmp_path, plain_spec(["First"], 2), [body("First", ["1", "2"])], HEADER_ABC)
    assert ADAPTER_REVISION == 6 and diag["adapter_revision"] == 6


def test_path_labels_match_rows_under_a_printed_heading_at_any_distance(tmp_path):
    unit = plain_spec(["FY 1 / March", "FY 1 / April", "FY 1 / Total",
                       "FY 2 / March", "FY 2 / April", "Top / Middle: Leaf"], 2)
    rows = [heading_line("FY 1", 3), body("March", ["1", "2"]), body("April", ["3", "4"]), body("Total", ["5", "6"]),
            heading_line("FY 2", 3), body("March", ["7", "8"]), body("April", ["9", "10"]),
            heading_line("Top", 3), heading_line("Middle:", 3), body("Unrequested", ["0", "0"]),
            body("Leaf", ["11", "12"])]
    pred, diag = run_case(tmp_path, unit, rows, HEADER_ABC)
    assert [p["label_evidence"] for p in diag["placements"]] == ["heading path"] * 6
    assert [pred[r, 1] for r in range(1, 7)] == ["1", "3", "5", "7", "9", "11"]
    # Without the printed heading a bare leaf is no evidence for a " / " path label.
    unit = plain_spec(["Section / March"], 2)
    pred, diag = run_case(tmp_path, unit, [body("March", ["1", "2"])], HEADER_ABC)
    assert pred == {} and diag["matched_rows"] == 0


def test_parenthesized_row_takes_the_label_of_the_row_it_qualifies(tmp_path):
    unit = plain_spec(["Receipts / Total Receipts", "Receipts / Total Receipts (On-Budget)",
                       "Receipts / Total Receipts (Off-Budget)", "Surplus or Deficit (On-Budget)"], 2)
    rows = [heading_line("Receipts", 3), body("Total Receipts", ["10", "20"]), body("(On-Budget)", ["7", "14"]),
            body("(Off-Budget)", ["3", "6"]), body("Surplus or Deficit", ["1", "2"]), body("(On-Budget)", ["4", "5"])]
    pred, diag = run_case(tmp_path, unit, rows, HEADER_ABC)
    assert pred == {(1, 1): "10", (1, 2): "20", (2, 1): "7", (2, 2): "14",
                    (3, 1): "3", (3, 2): "6", (4, 1): "4", (4, 2): "5"}
    assert diag["placements"][3]["model_label"] == "(On-Budget)"


def test_rows_listed_out_of_printed_order_match_in_a_later_pass(tmp_path):
    # The unit lists the continued section (second image) first.
    unit = plain_spec(["Forest Service: National Forest System", "Forest Service: Other", "Total--Agency",
                       "Research Service", "Extension Activities", "Other Programs"], 2)
    unit["images"] = ["first.png", "second.png"]
    first = (HEADER_ABC + body("Research Service", ["1", "2"]) + body("Extension Activities", ["3", "4"])
             + body("Other Programs", ["5", "6"]))
    second = (HEADER_ABC + heading_line("Forest Service:", 3) + body("National Forest System", ["7", "8"])
              + body("Other", ["9", "10"]) + body("Total--Agency", ["11", "12"]))
    pred, diag = run_case(tmp_path, unit, [], pages={"first": first, "second": second})
    assert diag["matched_rows"] == 6
    assert [pred[r, 1] for r in range(1, 7)] == ["7", "9", "11", "1", "3", "5"]
    passes = {p["image"]: p["row_match"] for p in diag["placements"]}
    assert sorted(passes.values()) == ["pass 2 over leftover rows", "printed order"]


def test_two_equally_good_decoded_rows_leave_the_requested_row_empty(tmp_path):
    unit = plain_spec(["Alpha", "Other", "Beta"], 2)
    rows = [body("Alpha", ["1", "2"]), body("Other", ["3", "4"]), body("Other", ["5", "6"]),
            body("Beta", ["7", "8"])]
    pred, diag = run_case(tmp_path, unit, rows, HEADER_ABC)
    assert pred == {(1, 1): "1", (1, 2): "2", (3, 1): "7", (3, 2): "8"}
    [record] = diag["ambiguous_rows"]
    assert record["row_index"] == 2 and len(record["equal_candidates"]) == 1
    # Ordering still separates repeated labels when every one has its own row.
    unit = plain_spec(["Alpha", "Other", "Gamma", "Other", "Beta"], 2)
    rows.insert(2, body("Gamma", ["9", "9"]))
    pred, diag = run_case(tmp_path, unit, rows, HEADER_ABC)
    assert pred[2, 1] == "3" and pred[4, 1] == "5" and diag["ambiguous_rows"] == []


@pytest.mark.parametrize("omitted, expected_other", [
    ((), (7, 10)),
    ((7,), (10,)),
    ((10,), (7,)),
    ((7, 8, 3, 9), ()),
    ((8, 3, 9, 10), ()),
])
def test_transportation_other_rows_need_context(tmp_path, omitted, expected_other):
    # August Table 5, pp. 16–17. Use the actual labels and printed order, with
    # synthetic values that identify the source row independently of its label.
    path = "tables/treasury-mts/2026-08-outlays-transportation-departmental.cells.json"
    unit = plain_spec([], 2)
    unit["rows"] = json.loads((Path(__file__).resolve().parents[1] / path).read_bytes())["rows"]
    labels = {r["index"]: r["label"] for r in unit["rows"]}
    printed = {"p16": [4], "p17": [1, 2, 5, 6, 7, 8, 3, 9, 10, 11, 12, 13, 14]}
    unit["images"] = [f"{page}.png" for page in printed]
    pages = {}
    for page, indices in printed.items():
        rows = [body(labels[i], [str(i), str(100 + i)]) for i in indices if i not in omitted]
        pages[page] = HEADER_ABC + "".join(rows)
    pred, diag = run_case(tmp_path, unit, [], pages=pages)

    # Losing one Other is safe while the intervening rows remain. Losing
    # those rows too leaves one candidate for two equally good targets.
    assert {key: value for key, value in pred.items() if key[0] in (7, 10)} == {
        (i, col): str(i + offset) for i in expected_other for col, offset in ((1, 0), (2, 100))
    }
    if not expected_other:
        conflict, = diag["ambiguous_rows"]
        assert {conflict["row_index"], *conflict["equal_requested_rows"]} == {7, 10}
    else:
        assert not diag["ambiguous_rows"]


def test_two_requested_rows_for_one_decoded_row_leave_both_empty(tmp_path):
    unit = plain_spec(["Alpha", "Other", "Other", "Beta"], 2)
    rows = [body("Alpha", ["1", "2"]), body("Other", ["3", "4"]), body("Beta", ["7", "8"])]
    pred, diag = run_case(tmp_path, unit, rows, HEADER_ABC)
    assert pred == {(1, 1): "1", (1, 2): "2", (4, 1): "7", (4, 2): "8"}
    assert [a["row_index"] for a in diag["ambiguous_rows"]] == [2]
    assert diag["ambiguous_rows"][0]["equal_requested_rows"] == [3]


GROUPED = ("<ched>Item<ched>This Month<lcel><ched>Securities Held<lcel><nl>"
           "<ecel><ched>Receipts<ched>Outlays<ched>Beginning of This Year<ched>Close of This Month<nl>")


def test_decoded_sub_headings_select_a_run_of_columns(tmp_path):
    unit = labelled_spec(["Fund A", "Fund B"], ["Beginning of This Year", "Close of This Month"])
    rows = [body("Fund A", ["1", "2", "30", "40"]), body("Fund B", ["5", "6", "70", "....."])]
    pred, diag = run_case(tmp_path, unit, rows, GROUPED)
    assert diag["pages"][0]["tables"][0]["decoded_column_block"]["slots"] == [3, 4]
    assert rules(diag) == ["decoded column headings"] * 2
    assert pred == {(1, 1): "30", (1, 2): "40", (2, 1): "70"}
    assert diag["placements"][0]["column_placement"]["unrequested_slots"] == [1, 2]


def test_leading_run_drops_figures_of_unrequested_columns(tmp_path):
    unit = labelled_spec(["Fund"], ["This Month / Receipts", "This Month / Outlays"])
    header = ("<ched>Item<ched>This Month<lcel><ched>Year to Date<lcel><nl>"
              "<ecel><ched>Receipts<ched>Outlays<ched>Receipts<ched>Outlays<nl>")
    pred, diag = run_case(tmp_path, unit, [body("Fund", ["1", "2", "3", "4"])], header)
    block = diag["pages"][0]["tables"][0]["decoded_column_block"]
    # Two runs fit; the group heading "This Month" singles out the first.
    assert block["fitting_runs_first_slot"] == [1, 3] and block["slots"] == [1, 2]
    assert block["group_heading_support"] == {"1": 2, "3": 0}
    assert pred == {(1, 1): "1", (1, 2): "2"}
    # Without sub-headings the same row keeps revision 5's physical order with extras.
    pred, diag = run_case(tmp_path, unit, [body("Fund", ["1", "2", "3", "4"])], "<ched>Item<nl>")
    assert rules(diag) == [BY_SLOT] and pred == {(1, 1): "1", (1, 2): "2", (1, 5): "3", (1, 6): "4"}


def test_several_fitting_runs_that_group_headings_do_not_separate_take_no_run(tmp_path):
    unit = labelled_spec(["Fund"], ["Current / Gross", "Current / Net"])
    header = ("<ched>Item<ched>Opening<lcel><ched>Federal<lcel><ched>Public<lcel><nl>"
              "<ecel><ched>Balance<ched>Change<ched>Gross<ched>Net<ched>Gross<ched>Net<nl>")
    pred, diag = run_case(tmp_path, unit, [body("Fund", ["1", "2", "3", "4", "5", "6"])], header)
    block = diag["pages"][0]["tables"][0]["decoded_column_block"]
    assert block["fitting_runs_first_slot"] == [3, 5] and "slots" not in block
    assert block["group_heading_support"] == {"3": 0, "5": 0}
    assert block["reason"] == "several runs fit and their group headings do not single one out"
    assert pred == {} and rules(diag) == ["left empty: decoded headings contradict physical order"]


def test_group_headings_choose_a_later_run_over_the_leading_one(tmp_path):
    # Reviewer case 6a: the same sub-headings under two groups; the second group is requested.
    unit = labelled_spec(["Fund", "Other Fund"], ["Fiscal Year to Date / Receipts", "Fiscal Year to Date / Outlays",
                                                  "Fiscal Year to Date / Excess"])
    rows = [body("Fund", ["1", "2", "3", "4", "5", "6"]), body("Other Fund", ["7", "8", "9", "10", "11", "12"])]
    pred, diag = run_case(tmp_path, unit, rows, TWO_GROUPS)
    block = diag["pages"][0]["tables"][0]["decoded_column_block"]
    assert block["fitting_runs_first_slot"] == [1, 4] and block["slots"] == [4, 5, 6]
    assert pred == {(1, 1): "4", (1, 2): "5", (1, 3): "6", (2, 1): "10", (2, 2): "11", (2, 3): "12"}


TWO_GROUPS = ("<ched>Item<ched>This Month<lcel><lcel><ched>Fiscal Year to Date<lcel><lcel><nl>"
              "<ecel><ched>Receipts<ched>Outlays<ched>Excess<ched>Receipts<ched>Outlays<ched>Excess<nl>")


@pytest.mark.parametrize("sub_headings, shifted", [
    # Reviewer case 6d: the first sub-heading cell is dropped and the rest shift left.
    ("<ched>Outlays<ched>Excess<ched>Receipts<ched>Outlays<ched>Excess<ecel>", [3]),
    # Reviewer case 6e: the first two sub-heading cells are merged into one.
    ("<ched>Receipts Outlays<lcel><ched>Excess<ched>Receipts<ched>Outlays<ched>Excess", [4]),
])
def test_a_damaged_header_does_not_move_the_figures(tmp_path, sub_headings, shifted):
    unit = labelled_spec(["Fund"], ["This Month / Receipts", "This Month / Outlays"])
    header = TWO_GROUPS.split("<nl>")[0] + "<nl><ecel>" + sub_headings + "<nl>"
    pred, diag = run_case(tmp_path, unit, [body("Fund", ["1", "2", "3", "4", "5", "6"])], header)
    block = diag["pages"][0]["tables"][0]["decoded_column_block"]
    assert block["runs_sharing_words_with_slots_1_to_n"] == shifted and "slots" not in block
    assert block["headings_contradict_physical_order"] is False
    assert rules(diag) == [BY_SLOT] and pred[1, 1] == "1" and pred[1, 2] == "2"


@pytest.mark.parametrize("header", [
    # Reviewer case 7a: the leading sub-headings paraphrase the requested labels.
    ("<ched>Item<ecel><ecel><ched>Fiscal Year<lcel><nl>"
     "<ecel><ched>Current Month<ched>Current FYTD<ched>Prior FYTD<ched>Budget<nl>"),
    # Reviewer case 7b: the leading sub-headings are misread.
    "<ched>Item<ched>Thls Month<ched>Fiscal Yr to Dote<ched>Month<ched>Budget<nl>",
])
def test_leading_sub_headings_sharing_a_word_with_a_label_keep_physical_order(tmp_path, header):
    unit = labelled_spec(["Taxes", "Duties"], ["This Month", "Current Fiscal Year to Date"])
    rows = [body("Taxes", ["10", "20", "30", "40"]), body("Duties", ["1", "2", "3", "4"])]
    pred, diag = run_case(tmp_path, unit, rows, header)
    assert diag["pages"][0]["tables"][0]["decoded_column_block"]["headings_contradict_physical_order"] is False
    assert {k: v for k, v in pred.items() if k[1] <= 2} == {(1, 1): "10", (1, 2): "20", (2, 1): "1", (2, 2): "2"}


def test_leaked_markup_is_not_read_as_a_sub_heading(tmp_path):
    unit = labelled_spec(["Fund"], ["A", "B"])
    # The second header line decodes as cells whose text is OTSL markup.
    header = "<ched>Item<ched>X<ched>Y<ched>A<ched>B<nl><ched><ched><ched><ched><ched><nl>"
    pred, diag = run_case(tmp_path, unit, [body("Fund", ["1", "2", "3", "4"])], header)
    table = diag["pages"][0]["tables"][0]
    assert "<ched>" in table["leading_header_rows"][1]["cells"]
    assert table["decoded_column_block"]["slots"] == [3, 4] and pred == {(1, 1): "3", (1, 2): "4"}


def test_a_title_over_every_column_is_not_a_column_heading(tmp_path):
    unit = labelled_spec(["Fund"], ["Gross Receipts", "Net Receipts"])
    header = "<ched>Item<ched>Receipts<lcel><lcel><nl>"
    pred, diag = run_case(tmp_path, unit, [body("Fund", ["1", "2", "3"])], header)
    block = diag["pages"][0]["tables"][0]["decoded_column_block"]
    assert block["fitting_runs_first_slot"] == [] and rules(diag) == [BY_SLOT]
    assert pred[1, 1] == "1" and pred[1, 2] == "2"


def test_headings_that_contradict_physical_order_leave_incomplete_rows_empty(tmp_path):
    unit = labelled_spec(["Taxes", "Duties"], ["This Month", "Prior Year"])
    header = ("<ched>Item<ched>This Month<lcel><ched>Prior Year<lcel><nl>"
              "<ecel><ched>Gross<ched>Net<ched>Gross<ched>Net<nl>")
    rows = [body("Taxes", ["10", "2", "8", "11"]), body("Duties", ["5", "1"])]
    pred, diag = run_case(tmp_path, unit, rows, header)
    block = diag["pages"][0]["tables"][0]["decoded_column_block"]
    assert block["headings_contradict_physical_order"] is True
    # The complete row keeps the complete-row rule; the wider row is left empty.
    assert rules(diag) == ["left empty: decoded headings contradict physical order", COMPLETE]
    assert pred == {(2, 1): "5", (2, 2): "1"}


def test_broken_table_keeps_its_good_rows_and_a_broken_image_keeps_the_others(tmp_path, monkeypatch):
    unit = plain_spec(["First", "Second"], 1)
    unit["images"] = ["bad.png", "good.png"]
    # Docling reports three rows for this table although its cells occupy four.
    bad = "<ched>Item<ched>A<nl>" + body("First", ["1"]) + " <nl><ecel><nl>"
    pred, diag = run_case(tmp_path, unit, [], pages={"bad": bad, "good": HEADER_ABC + body("Second", ["2"])})
    assert pred == {(1, 1): "1", (2, 1): "2"}
    assert diag["pages"][0]["tables"][0]["rows"] == 4
    # An image whose processing fails outright is recorded and the other image still counts.
    original = granite_adapter.read_page

    def failing(path, image):
        if image == "bad.png":
            raise IndexError("list index out of range")
        return original(path, image)

    monkeypatch.setattr(granite_adapter, "read_page", failing)
    pred, diag = run_case(tmp_path, unit, [], pages={"bad": bad, "good": HEADER_ABC + body("Second", ["2"])})
    assert pred == {(2, 1): "2"}
    assert diag["pages"][0]["issues"] == ["image discarded: IndexError: list index out of range"]


# Reviewer cases 5a-5d: later passes and the parenthetical rule never guess.

def test_a_later_pass_does_not_take_a_merely_similar_row(tmp_path):
    # 5a: the requested row was dropped; an unrequested, similar row is printed earlier.
    unit = plain_spec(["Grants to States", "Federal Employees Retirement", "Total"], 2)
    rows = [body("Federal Employees Retirement Fund", ["10", "11"]), body("Salaries and expenses", ["20", "21"]),
            body("Grants to States", ["100", "101"]), body("Total", ["300", "301"])]
    pred, _ = run_case(tmp_path, unit, rows, HEADER_ABC)
    assert pred == {(1, 1): "100", (1, 2): "101", (3, 1): "300", (3, 2): "301"}


def test_a_later_pass_does_not_take_an_unrequested_continuation_row(tmp_path):
    # 5d: "Other" on the second image belongs to another section than the requested one.
    unit = plain_spec(["Forest Service: National Forest System", "Forest Service: Other", "Total--Forest Service",
                       "Rural Development: Rural Housing"], 2)
    unit["images"] = ["p1.png", "p2.png"]
    p1 = (HEADER_ABC + heading_line("Forest Service:", 3) + body("National Forest System", ["10", "11"])
          + body("Total--Forest Service", ["30", "31"]))
    p2 = (HEADER_ABC + heading_line("Rural Development:", 3) + body("Rural Housing", ["50", "51"])
          + body("Other", ["60", "61"]))
    pred, _ = run_case(tmp_path, unit, [], pages={"p1": p1, "p2": p2})
    assert pred == {(1, 1): "10", (1, 2): "11", (3, 1): "30", (3, 2): "31", (4, 1): "50", (4, 2): "51"}


def test_a_parenthesized_row_matches_only_its_exact_combined_name(tmp_path):
    # 5b: "(On-Budget)" was dropped; the "(Off-Budget)" row must not stand in for it.
    unit = plain_spec(["Total Receipts", "Total Receipts (On-Budget)", "Total Outlays"], 2)
    rows = [body("Total Receipts", ["100", "101"]), body("(Off-Budget)", ["30", "31"]),
            body("Total Outlays", ["500", "501"])]
    pred, _ = run_case(tmp_path, unit, rows, HEADER_ABC)
    assert pred == {(1, 1): "100", (1, 2): "101", (3, 1): "500", (3, 2): "501"}


def test_a_heading_line_ends_what_a_parenthesized_row_qualifies(tmp_path):
    # 5c: after the heading "Outlays", "(On-Budget)" no longer qualifies "Total Receipts".
    unit = plain_spec(["Total Receipts", "Total Receipts (On-Budget)", "Outlays (On-Budget)"], 2)
    rows = [body("Total Receipts", ["100", "101"]), heading_line("Outlays", 3), body("(On-Budget)", ["70", "71"])]
    pred, _ = run_case(tmp_path, unit, rows, HEADER_ABC)
    assert pred == {(1, 1): "100", (1, 2): "101", (3, 1): "70", (3, 2): "71"}
