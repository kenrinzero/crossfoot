"""Export one held-out FEC popular-vote composite from the five printed blocks."""

import argparse
import hashlib
import json
import re
import tempfile
from pathlib import Path

from .pilot import ROOT, june_source as source_from_ledger, provenance, write_json


PAGES = range(2, 7)
DPI = 150
PREFIX = "fec/2024-presidential-general-popular-capstone-"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_block(page, unit):
    """Address cells by the printed STATE stub and ruled candidate columns."""
    tables = [t for t in page.find_tables() if t.extract()[0][0] == "STATE"]
    if len(tables) != 1:
        raise ValueError(f"Page {page.page_number}: cannot identify a unique STATE table")
    table, = tables
    header, *body = table.extract()
    columns = {c["label"]: c["index"] for c in unit["columns"]}
    names = [" ".join((s or "").split()) for s in header[1:]]
    if any(name not in columns for name in names):
        raise ValueError(f"Page {page.page_number}: unrecognized candidate or summary header in {names}")
    indices = [columns[name] for name in names]
    wanted = {r["label"]: r["index"] for r in unit["rows"]}
    observed_rows, observed = [], {}
    for physical_row, fields in enumerate(body, 1):
        state = fields[0]
        if state not in wanted:
            continue
        if len(fields) != len(indices) + 1 or any(s is None for s in fields):
            raise ValueError(f"Page {page.page_number}: incomplete ruled grid for {state}")
        values = fields[1:]
        observed_rows.append({"row": wanted[state], "label": state,
                              "box_pt": list(table.rows[physical_row].bbox),
                              "label_only_in_block": all(s == "" for s in values)})
        for col, value in zip(indices, values):
            observed[wanted[state], col] = value
    if [r["row"] for r in observed_rows] != [r["index"] for r in unit["rows"]]:
        raise ValueError(f"Page {page.page_number}: requested row labels are missing, repeated or out of order")
    return {"page": page.page_number, "header_box_pt": list(table.rows[0].bbox),
            "columns": indices, "column_labels": names, "rows": observed_rows}, observed


def audit_positions(unit, observed):
    expected = {(c["row"], c["col"]): c["value"] for c in unit["cells"]}
    numeric = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)")
    mismatches = []
    matched_numbers = matched_blanks = 0
    for pos, raw in sorted(observed.items()):
        value = expected.get(pos)
        if raw == "" and value is None:
            matched_blanks += 1
        elif numeric.fullmatch(raw) and raw.replace(",", "") == value:
            matched_numbers += 1
        else:
            mismatches.append({"row": pos[0], "col": pos[1], "printed": raw, "reference": value})
    return {"positions_checked": len(observed), "matched_numbers": matched_numbers,
            "matched_blanks": matched_blanks, "mismatches": mismatches}


def render_page(page, metadata, input_dir, stem):
    width, height = page.get_size()
    bitmap = page.render(scale=DPI / 72)
    try:
        image = bitmap.to_pil().convert("RGB")
        name = f"{stem}-p{metadata['page']}.png"
        image.save(input_dir / name)
        size = list(image.size)
    finally:
        bitmap.close()
    return {"page": metadata["page"], "image": name, "mode": "whole_composite_block",
            "coordinate_origin": "top_left", "dpi": DPI, "source_page_rotation_degrees": page.get_rotation(),
            "page_size_pt": [width, height], "source_boxes": [[0, 0, width, height]],
            "image_size_px": size, "pixel_boxes": [[0, 0, *size]], "sha256": digest(input_dir / name),
            "column_indices": metadata["columns"]}


def export(destination, part="a"):
    import pdfplumber
    import pypdfium2

    if part not in ("a", "b", "c", "d"):
        raise ValueError("Choose FEC composite part a, b, c or d")
    table_id = PREFIX + part
    manifest = provenance()
    ref = ROOT / "tables" / f"{table_id}.cells.json"
    unit = json.loads(ref.read_bytes())
    source = unit["source"]
    ledger = source_from_ledger(source["path"])
    pdf = ROOT / source["path"]
    dest = destination.resolve()
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        bundle = Path(tmp) / "bundle"
        input_dir = bundle / "inputs" / table_id
        input_dir.mkdir(parents=True)
        blocks, regions, observed = [], [], {}
        with pdfplumber.open(pdf) as text_pdf, pypdfium2.PdfDocument(pdf) as raster_pdf:
            for number in PAGES:
                page = text_pdf.pages[number - 1]
                block, positions = read_block(page, unit)
                blocks.append(block)
                observed.update(positions)
                raster_page = raster_pdf[number - 1]
                try:
                    if raster_page.get_size() != (page.width, page.height) or raster_page.get_rotation() != 0:
                        raise ValueError(f"Page {number}: unexpected source geometry")
                    regions.append(render_page(raster_page, block, input_dir, Path(table_id).name))
                finally:
                    raster_page.close()
        if [c for b in blocks for c in b["columns"]] != [c["index"] for c in unit["columns"]]:
            raise ValueError("The five printed blocks do not cover the requested columns once in order")
        audit = audit_positions(unit, observed)
        write_json(bundle / "source-audit.json", {"table_id": table_id, "blocks": blocks, **audit})
        input_file = input_dir / "input.json"
        write_json(input_file, {
            "table_id": table_id, "images": [r["image"] for r in regions],
            "instruction": (f"Transcribe {source['table']}, {source['period']}. "
                            "Join the five printed blocks by state and column heading. "
                            "Return vote counts at the requested row and column indices. Leave empty cells blank."),
            "rows": unit["rows"], "columns": unit["columns"],
        })
        reference = bundle / "references" / f"{table_id}.cells.json"
        reference.parent.mkdir(parents=True)
        reference.write_bytes(ref.read_bytes())
        manifest.update(split="test", family="fec", dpi=DPI, exporter_sha256=digest(Path(__file__)),
                        region_rule="One full page per printed STATE block, pages 2 through 6 in source order.",
                        units=[{"table_id": table_id, "source": ledger,
                                "input": input_file.relative_to(bundle).as_posix(), "input_sha256": digest(input_file),
                                "reference": reference.relative_to(bundle).as_posix(),
                                "reference_sha256": digest(reference), "regions": regions}])
        write_json(bundle / "manifest.json", manifest)
        bundle.rename(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--part", choices=("a", "b", "c", "d"), default="a")
    args = parser.parse_args()
    export(args.destination, args.part)


if __name__ == "__main__":
    main()
