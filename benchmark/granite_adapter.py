"""Place Granite-Docling OTSL output on a unit's published rows and columns.

The baseline model returns one OTSL table per image and receives no row or
column labels. This adapter reads the model-facing ``input.json`` and the raw
text saved for each image. It matches decoded row labels to the requested labels
in order and assigns each matched row's cells to published column indices. It
reads no source document, manifest or reference value.

Run with docling-core==2.109.0 (the ``baseline`` dependency group).
"""

import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from importlib.metadata import version
from pathlib import Path

from docling_core.types.doc.utils import parse_otsl_table_content


DOCLING_CORE = "2.109.0"
MIN_SIMILARITY = 0.72
CELL_TOKEN = re.compile(r"<(?:fcel|ecel|ched|rhed|srow|lcel|ucel|xcel)>")
EMPTY = re.compile(r"(?:[\s.·…\-−–—]+|\(\*\*\))?")
FORMAT_TAGS = re.compile(r"</?(?:b|i|u|strong|em|sup|sub)>")
MONTH_NAMES = "January February March April May June July August September October November December".lower().split()
MONTHS = {label: i for i, name in enumerate(MONTH_NAMES, 1) for label in (name, name[:3])}
MONTHS["sept"] = 9
UNSIGNED = r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?"
NUMBER = re.compile(rf"(?:[+-]?{UNSIGNED}|\({UNSIGNED}\))")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def words(text):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold()))


def similarity(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    # A short label such as "Other" cannot be anchored by an arbitrary substring.
    if min(len(a), len(b)) < 6:
        return 0.0
    overlap = sum((Counter(a.split()) & Counter(b.split())).values())
    dice = 2 * overlap / (len(a.split()) + len(b.split()))
    return (dice + SequenceMatcher(None, a, b, autojunk=False).ratio()) / 2


def chunks(text):
    """Isolate complete tables. For a truncated table keep only terminated rows."""
    starts = list(re.finditer(r"<otsl>", text))
    parts = (
        [text[m.end():starts[i + 1].start() if i + 1 < len(starts) else len(text)]
         for i, m in enumerate(starts)] if starts else [text]
    )
    for part in parts:
        token = CELL_TOKEN.search(part)
        if token is None:
            continue
        part = part[token.start():]
        if "</otsl>" in part:
            yield part.split("</otsl>", 1)[0], False
        elif starts:
            yield part[:part.rfind("<nl>") + 4] if "<nl>" in part else "", True
        else:
            end = re.search(r"<(?:end_of_utterance|\|im_end\||/s)>", part)
            if end:
                yield part[:end.start()], False
            else:
                yield part[:part.rfind("<nl>") + 4] if "<nl>" in part else "", True


@dataclass
class Row:
    image: str
    table: int
    offset: int
    cells: list[str]
    variants: list[str]
    spans: dict[int, tuple[int, int]]

    def location(self):
        return {"image": self.image, "table": self.table, "row": self.offset}


def value_text(text):
    return FORMAT_TAGS.sub("", text).strip().replace("−", "-")


def has_body(cells):
    return any(s and (re.search(r"[0-9]", s) or EMPTY.fullmatch(s)) for s in cells[1:])


def vertical_header_links(offset, tags, grid, spans):
    """Resolve literal <ucel> links to single-column header origins in the same slot."""
    links = []
    for col, tag in enumerate(tags[offset]):
        if tag != "<ucel>" or grid[offset][col]:
            continue
        origin = offset - 1
        while origin >= 0 and col < len(tags[origin]) and tags[origin][col] == "<ucel>":
            origin -= 1
        if origin < 0 or col >= len(tags[origin]) or tags[origin][col] != "<ched>":
            continue
        height, width = spans[origin].get(col, (0, 0))
        if width == 1 and origin + height > offset:
            links.append({"col": col, "origin_row": origin, "text": grid[origin][col]})
    return links


def parse_table(source, image, table_no):
    table = parse_otsl_table_content(source)
    # Use the same nonempty structural rows as Docling's token grid; retain the
    # raw distinction between an up-link, an ordinary empty, and a 2-D join.
    tags = [cells for line in source.split("<nl>") if (cells := CELL_TOKEN.findall(line))]
    grid = [[""] * table.num_cols for _ in range(table.num_rows)]
    spans = [{} for _ in grid]
    for cell in table.table_cells:
        # A spanned number has a single origin. Filling its covered slots would
        # manufacture duplicate predictions. The same applies to label cells.
        grid[cell.start_row_offset_idx][cell.start_col_offset_idx] = value_text(cell.text)
        if cell.text.strip():
            spans[cell.start_row_offset_idx][cell.start_col_offset_idx] = (cell.row_span, cell.col_span)
    rows = []
    preceding = []
    top = []
    body_started = False
    for offset, cells in enumerate(grid):
        if not cells:
            continue
        label = cells[0]
        if has_body(cells):
            body_started = True
            variants = [label]
            for n in range(1, min(2, len(preceding)) + 1):
                variants.append(" ".join([*preceding[-n:], label]).strip())
            rows.append(Row(image, table_no, offset, cells, variants, spans[offset]))
            preceding = []
        else:
            if not body_started and any(cells):
                top.append({"row": offset, "cells": cells,
                            "vertical_links": vertical_header_links(offset, tags, grid, spans)})
            if label:
                preceding.append(label)
            else:
                preceding = []
    return rows, {
        "index": table_no, "rows": table.num_rows, "columns": table.num_cols,
        "candidate_body_rows": len(rows), "leading_header_rows": top,
    }


def read_page(path, image):
    diagnostics = {"image": image, "raw_file": path.name, "tables": [], "issues": []}
    if not path.is_file():
        diagnostics["issues"].append("missing raw output")
        return [], diagnostics
    diagnostics["raw_sha256"] = sha(path)
    rows = []
    for i, (part, truncated) in enumerate(chunks(path.read_text(encoding="utf-8-sig"))):
        if truncated:
            diagnostics["issues"].append(f"table {i}: missing end tag; kept complete rows only")
        if not part:
            continue
        try:
            parsed, info = parse_table(part, image, i)
        except (ValueError, IndexError, TypeError) as exc:
            diagnostics["issues"].append(f"table {i}: {type(exc).__name__}: {exc}")
            continue
        diagnostics["tables"].append(info)
        rows.extend(parsed)
    if not diagnostics["tables"]:
        diagnostics["issues"].append("no parseable OTSL table")
    return rows, diagnostics


def align(targets, candidates):
    """Global monotone partial assignment. Below-threshold pairs cannot match."""
    target_words = [
        {words(row["label"]), words(row["label"].rsplit(":", 1)[-1])} for row in targets
    ]
    variants = [set(map(words, c.variants)) for c in candidates]
    sizes = len(targets), len(candidates)
    scores = [[0.0] * (sizes[1] + 1) for _ in range(sizes[0] + 1)]
    steps = {}
    pair_scores = {}
    for i in range(1, sizes[0] + 1):
        for j in range(1, sizes[1] + 1):
            pair = max(similarity(a, b) for a in target_words[i-1] for b in variants[j-1])
            # On a tie keep the earliest eligible observed row.
            score, step = scores[i][j-1], "skip_source"
            if scores[i-1][j] > score:
                score, step = scores[i-1][j], "skip_target"
            if pair >= MIN_SIMILARITY and scores[i-1][j-1] + pair > score:
                score, step = scores[i-1][j-1] + pair, "match"
                pair_scores[i, j] = pair
            scores[i][j], steps[i, j] = score, step
    matches = {}
    i, j = sizes
    while i and j:
        step = steps[i, j]
        if step == "match":
            matches[i-1] = (j-1, pair_scores[i, j])
            i, j = i-1, j-1
        elif step == "skip_source":
            j -= 1
        else:
            i -= 1
    return matches


def month(label):
    return MONTHS.get(label.strip().rstrip(".").casefold())


def summary_key(label):
    key = re.sub(r"[^a-z]", "", label.casefold())
    if key in {"fiscalyeartodate", "yeartodate", "fytd", "ytd"}:
        return "ytd"
    if key in {"comparableperiodpriorfy", "comparableperiodpriorfiscalyear"}:
        return "prior"
    return None


def month_layout(spec, table):
    """Recognize a decoded fiscal-year strip of 12 months and two summaries.

    The requested columns must be consecutive months followed by the two
    summaries, and exactly one decoded header row must carry the full strip.
    """
    labels = [col["label"] for col in spec["columns"]]
    months = [month(label) for label in labels[:-2]]
    if not 3 <= len(months) <= 12 or not all(months):
        return None
    if [summary_key(label) for label in labels[-2:]] != ["ytd", "prior"]:
        return None
    expected = [(months[0] - 1 + i) % 12 + 1 for i in range(12)]
    if months != expected[:len(months)]:
        return None
    headers = []
    for row in table["leading_header_rows"]:
        cells = row["cells"].copy()
        for link in row["vertical_links"]:
            cells[link["col"]] = link["text"]
        if ([month(s) for s in cells[1:13]] == expected
                and [summary_key(s) for s in cells[13:15]] == ["ytd", "prior"]
                and not any(cells[15:])):
            headers.append(row)
    if len(headers) != 1:
        return None
    chosen = headers[0]
    origins = {(link["origin_row"], link["col"]) for link in chosen["vertical_links"]}
    # A second month strip, including one that disagrees about order or summary
    # headers, defeats the layout. Text that explicitly spans into the chosen
    # header belongs to the same strip.
    for row in table["leading_header_rows"]:
        if row["row"] != chosen["row"] and any(
            month(s) and (row["row"], col) not in origins for col, s in enumerate(row["cells"])
        ):
            return None
    return {"header_row": chosen["row"], "months": len(months)}


def column_claims(row):
    """List the cells after the label that occupy a printed column, in decoded order.

    A number or other text claims its slot and is emitted. Printed dots, dashes
    and (**) claim a slot and emit nothing. A literal empty cell claims nothing:
    the model keeps some blank columns and drops others, so an empty cell is not
    evidence of a printed position. One cell that spans k or more slots and
    holds k numbers is read as k adjacent cells.
    """
    claims = []
    for slot, text in enumerate(row.cells[1:], 1):
        if not text:
            continue
        if EMPTY.fullmatch(text):
            claims.append((slot, None))
            continue
        tokens = text.split()
        width = row.spans.get(slot, (1, 1))[1]
        if 1 < len(tokens) <= width and all(NUMBER.fullmatch(token) for token in tokens):
            claims.extend((slot + k, token) for k, token in enumerate(tokens))
        else:
            claims.append((slot, text))
    return claims


def place(row, cols, layout):
    """Return emitted (published column index, text) pairs and the rule that placed them."""
    claims = column_claims(row)
    slots = [slot for slot, _ in claims]
    if len(claims) == len(cols):
        # One claim per requested column leaves a single order-preserving
        # assignment, whichever blank columns the model kept or dropped.
        return ([(col, text) for col, (_, text) in zip(cols, claims) if text is not None],
                {"rule": "complete row in published order", "decoded_slots": slots})
    if layout is None:
        by_slot = dict(enumerate(cols, 1))
        rule = "decoded physical order"
    else:
        # The decoded header names twelve months and then the two summaries.
        by_slot = {**dict(enumerate(cols[:layout["months"]], 1)), 13: cols[-2], 14: cols[-1]}
        rule = "decoded month headers"
    emitted = [(slot, text) for slot, text in claims if text is not None]
    # A number at a slot with no requested column stays visible as an extra.
    return ([(by_slot.get(slot, max(cols) + slot), text) for slot, text in emitted],
            {"rule": rule, "decoded_slots": slots, "requested_columns": len(cols),
             "unexpected_slots": [slot for slot, _ in emitted if slot not in by_slot]})


def adapt(input_path, raw_dir, output_dir):
    spec = json.loads(input_path.read_bytes())
    cols = [c["index"] for c in spec["columns"]]
    candidates = []
    pages = []
    layouts = {}
    for image in spec["images"]:
        raw = raw_dir / (Path(image).stem + ".txt")
        rows, page = read_page(raw, image)
        for table in page["tables"]:
            layout = month_layout(spec, table)
            if layout is not None:
                table["decoded_month_layout"] = layout
                layouts[image, table["index"]] = layout
            if table["columns"] != 1 + len(cols):
                page["issues"].append(
                    f"table {table['index']}: {table['columns']} physical columns, "
                    f"published grid has {len(cols) + 1} including label stub"
                )
            if not table["leading_header_rows"]:
                page["issues"].append(f"table {table['index']}: no leading header row decoded")
        candidates.extend(rows)
        pages.append(page)
    matched = align(spec["rows"], candidates)
    entries, placements = [], []
    for i, target in enumerate(spec["rows"]):
        if i not in matched:
            continue
        j, score = matched[i]
        source = candidates[j]
        mapped, detail = place(source, cols, layouts.get((source.image, source.table)))
        placements.append({
            "row_index": target["index"], "label": target["label"], **source.location(),
            "model_label": source.cells[0], "label_candidates": source.variants,
            "similarity": round(score, 4), "column_placement": detail,
        })
        for col, value in mapped:
            entries.append({"row": target["index"], "col": col, "value": value})
    used = {j for j, _ in matched.values()}
    # If nonempty OTSL data could be parsed, a failure to align any label is
    # a valid empty prediction; a total parse failure is a structural failure.
    prediction = entries if any(p["tables"] for p in pages) else None
    rel = Path(spec["table_id"] + ".json")
    save(output_dir / "predictions" / rel, prediction)
    save(output_dir / "alignment" / rel, {
        "table_id": spec["table_id"], "input_sha256": sha(input_path),
        "adapter_sha256": sha(Path(__file__)), "docling_core": DOCLING_CORE,
        "threshold": MIN_SIMILARITY, "column_mapping": "see column_placement for each matched row",
        "pages": pages, "requested_rows": len(spec["rows"]), "matched_rows": len(matched),
        "placements": placements,
        "unmatched_target_rows": [row for i, row in enumerate(spec["rows"]) if i not in matched],
        "unmatched_source_rows": [{**r.location(), "label": r.cells[0]}
                                  for j, r in enumerate(candidates) if j not in used],
        "predicted_entries": len(entries),
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True, help="directory of model-facing inputs")
    parser.add_argument("--bundle", type=Path, required=True, help="directory for predictions and diagnostics")
    parser.add_argument("--raw-dir", type=Path, help="read raw text here; defaults to BUNDLE/raw")
    args = parser.parse_args()
    if version("docling-core") != DOCLING_CORE:
        raise RuntimeError(f"requires docling-core=={DOCLING_CORE}")
    inputs = sorted(args.inputs.rglob("input.json"))
    if not inputs:
        parser.error("no model-facing input.json found")
    for input_path in inputs:
        adapt(input_path, args.raw_dir or args.bundle / "raw", args.bundle)


if __name__ == "__main__":
    main()
