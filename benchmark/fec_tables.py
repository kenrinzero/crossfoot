"""Export one or all seven single-page FEC test units, separate from the frozen composites."""

import argparse
import json
import re
import tempfile
from pathlib import Path

from . import fec, text
from .pilot import ROOT, june_source as source_from_ledger, provenance, write_json


PREFIX = "fec/2024-presidential-general-"
ELECTORAL = PREFIX + "electoral"
PAGES = {
    ELECTORAL: 1,
    PREFIX + "popular-block-1": 2,
    PREFIX + "popular-block-2": 3,
    PREFIX + "popular-block-3a": 4,
    PREFIX + "popular-block-3b": 4,
    PREFIX + "popular-block-4": 5,
    PREFIX + "popular-block-5": 6,
}
SOURCE = "sources/fec/2024presgeresults.pdf"
COUNT = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)")
PERCENT = re.compile(r"[0-9]+\.[0-9]{2}%")

# The published edition fingerprints text.py and fec.py. Keep single-page instructions here.
ELECTORAL_TAIL = (
    "Return electoral votes at the requested row and column indices. "
    "Put the number on the line below the table in the first column of the last row. "
    "Leave empty cells blank."
)
POPULAR_TAIL = (
    "Use only the requested column headings. Return numbers at the requested row and column indices. "
    "Remove thousands separators. Keep percentages as printed without the percent sign. "
    "Leave empty cells blank."
)


def _columns(header, unit):
    """Match printed headings before reading amounts. Printed slots start at 1 after STATE."""
    names = [" ".join((s or "").split()) for s in header[1:]]
    if not all(names) or len(set(names)) != len(names):
        raise ValueError(f"Missing or duplicate FEC heading in {names}")
    slots = list(range(1, len(header)))
    tid = unit["table_id"]
    if PAGES[tid] == 4:
        if len(slots) != 6:
            raise ValueError("Page 4 must have six candidate columns")
        slots = slots[:3] if tid.endswith("3a") else slots[3:]
    selected = [names[i - 1] for i in slots]
    if selected != [c["label"] for c in unit["columns"]]:
        raise ValueError(f"{tid}: unexpected printed columns {selected}")
    return slots, selected


def _threshold(page, bottom, row):
    """The free-standing electoral threshold belongs to column 1, outside the ruled grid."""
    pattern = re.compile(re.escape(row["label"]) + r" = ([0-9]+)")
    matches = []
    for line in page.extract_text_lines(return_chars=False):
        match = pattern.fullmatch(line["text"])
        if match and line["top"] > bottom:
            matches.append((line, match.group(1)))
    if len(matches) != 1:
        raise ValueError("Expected one electoral threshold below the STATE table")
    line, value = matches[0]
    box = [line[k] for k in ("x0", "top", "x1", "bottom")]
    return {"row": row["index"], "label": row["label"], "box_pt": box, "label_only_in_block": False,
            "free_standing_column": 1}, value


def _audit(unit, observed, percentage_row):
    """Check every physical slot, including blanks, and require every reference cell to be seen."""
    expected = {(c["row"], c["col"]): c["value"] for c in unit["cells"]}
    missing = expected.keys() - observed.keys()
    if missing or len(expected) != len(unit["cells"]):
        raise ValueError(f"{unit['table_id']}: duplicate or unplaced reference cells {sorted(missing)}")
    for pos, raw in observed.items():
        value = expected.get(pos)
        if raw == "" and value is None:
            continue
        pattern = PERCENT if pos[0] == percentage_row else COUNT
        if not pattern.fullmatch(raw) or raw.replace(",", "").removesuffix("%") != value:
            raise ValueError(f"{unit['table_id']} {pos}: printed {raw!r}, expected {value!r}")
    return {"positions_checked": len(observed), "matched_numbers": len(expected),
            "matched_blanks": len(observed) - len(expected), "mismatches": []}


def read_page(page, unit):
    """Locate a complete ruled grid and audit the unit's columns at their printed positions."""
    tid = unit["table_id"]
    if page.page_number != PAGES[tid]:
        raise ValueError(f"{tid}: unexpected page {page.page_number}")
    grids = []
    for table in page.find_tables():
        grid = table.extract()
        if grid and grid[0] and grid[0][0] == "STATE":
            grids.append((table, grid))
    if len(grids) != 1:
        raise ValueError(f"{tid}: expected one ruled STATE table")
    table, grid = grids[0]
    header, *body = grid
    slots, labels = _columns(header, unit)
    columns = [c["index"] for c in unit["columns"]]
    rows = text.relabel(unit["rows"], tid)
    ruled = rows[:-1] if tid == ELECTORAL else rows
    if len(set(columns)) != len(columns) or len({r["index"] for r in rows}) != len(rows):
        raise ValueError(f"{tid}: duplicate row or column index")
    if len(body) != len(ruled) or any(len(fields) != len(header) or None in fields for fields in body):
        raise ValueError(f"{tid}: incomplete ruled grid")
    if [fields[0] for fields in body] != [row["label"] for row in ruled]:
        raise ValueError(f"{tid}: unexpected STATE row labels or order")

    observed, records = {}, []
    for n, (row, fields) in enumerate(zip(ruled, body), 1):
        for col, slot in zip(columns, slots):
            observed[row["index"], col] = fields[slot]
        records.append({"row": row["index"], "label": row["label"], "box_pt": list(table.rows[n].bbox),
                        "label_only_in_block": all(fields[i] == "" for i in slots)})
    if tid == ELECTORAL:
        record, value = _threshold(page, table.bbox[3], rows[-1])
        records.append(record)
        observed[record["row"], record["free_standing_column"]] = value
    block = {"page": page.page_number, "header_box_pt": list(table.rows[0].bbox),
             "columns": columns, "source_column_indices": slots, "column_labels": labels, "rows": records}
    return block, _audit(unit, observed, None if tid == ELECTORAL else rows[-1]["index"])


def input_document(unit, images):
    tid = unit["table_id"]
    tail = ELECTORAL_TAIL if tid == ELECTORAL else POPULAR_TAIL
    return text.model_input(tid, images, unit["rows"], unit["columns"], tail)


def _write_unit(bundle, tid, manifest, ledger, pdf, raster):
    original = (ROOT / "tables" / f"{tid}.cells.json").read_bytes()
    unit = json.loads(original)
    if unit["table_id"] != tid or unit["source"]["path"] != SOURCE:
        raise ValueError(f"{tid}: wrong FEC unit or source")
    number = PAGES[tid]
    page = pdf.pages[number - 1]
    block, audit = read_page(page, unit)
    folder = bundle / "inputs" / tid
    folder.mkdir(parents=True)
    raster_page = raster[number - 1]
    try:
        if raster_page.get_size() != (page.width, page.height) or raster_page.get_rotation() != 0:
            raise ValueError(f"Page {number}: unexpected source geometry")
        region = fec.render_page(raster_page, block, folder, Path(tid).name)
    finally:
        raster_page.close()
    region.update(mode="whole_page", source_column_indices=block["source_column_indices"])
    input_file = folder / "input.json"
    write_json(input_file, input_document(unit, [region["image"]]))
    write_json(bundle / "source-audit.json", {"table_id": tid, "blocks": [block], **audit})
    reference = bundle / "references" / f"{tid}.cells.json"
    reference.parent.mkdir(parents=True)
    reference.write_bytes(original)
    entry = {"table_id": tid, "source": ledger, "regions": [region],
             "input": input_file.relative_to(bundle).as_posix(), "input_sha256": fec.digest(input_file),
             "reference": reference.relative_to(bundle).as_posix(), "reference_sha256": fec.digest(reference)}
    write_json(bundle / "manifest.json", {**manifest, "units": [entry]})


def _export(destination, table_ids, *, batch):
    import pdfplumber
    import pypdfium2

    dest = Path(destination).resolve()
    if dest.exists():
        raise FileExistsError(dest)
    manifest = dict(provenance(), split="test", family="fec", dpi=fec.DPI,
                    exporter="benchmark.fec_tables", exporter_sha256=fec.digest(Path(__file__)),
                    renderer_sha256=fec.digest(Path(fec.__file__)),
                    region_rule="One full page per unit. Match only the requested headings in the STATE grid.")
    ledger = source_from_ledger(SOURCE)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        root = Path(tmp) / "export"
        with pdfplumber.open(ROOT / SOURCE) as pdf, pypdfium2.PdfDocument(ROOT / SOURCE) as raster:
            for tid in table_ids:
                bundle = root / tid.removeprefix(PREFIX) if batch else root
                _write_unit(bundle, tid, manifest, ledger, pdf, raster)
        root.rename(dest)


def export(destination, table_id):
    """Write one complete FEC bundle, refusing unrelated IDs before opening files."""
    if table_id not in PAGES:
        raise ValueError(f"Unknown single-page FEC unit {table_id!r}")
    _export(destination, [table_id], batch=False)


def export_all(destination):
    """Write all seven bundles into a new directory, or leave no partial batch."""
    _export(destination, PAGES, batch=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--unit", choices=PAGES, help="one full FEC table ID")
    group.add_argument("--all", action="store_true", help="one subdirectory per single-page unit")
    args = parser.parse_args(argv)
    if args.all:
        export_all(args.destination)
    else:
        export(args.destination, args.unit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
