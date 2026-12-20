"""Opt-in Granite-Docling adapter for one flat table with a subset of its columns.

Only the model input and the decoded OTSL are used. The published adapter
still handles the original benchmark. This command writes a separate run.
"""

import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import tempfile

from . import granite_adapter as frozen


ADAPTER_REVISION = "subset-1"
TABLE_ID = re.compile(r"[a-z0-9-]+/[A-Za-z0-9][A-Za-z0-9._-]*")
LINKS = {"<lcel>", "<ucel>", "<xcel>"}


def _key(label):
    return " ".join(label.casefold().split())


def _select(columns, table, rows, tags):
    """Require one intact heading row with a unique, ordered run of exact labels."""
    # Digit-bearing headings such as "Area 1" can be classified as body rows.
    # Trust explicit header tags only up to the start of the actual body.
    leading = [(h["row"], h["cells"]) for h in table["leading_header_rows"]]
    for row in rows:
        if "<ched>" not in tags[row.offset][1:]:
            break
        leading.append((row.offset, row.cells))
    width = table["columns"]
    headers = []
    for offset, cells in leading:
        if not any(cells[1:]):  # Leading stub-only row, e.g. a state with no votes.
            continue
        tokens = tags[offset]
        if len(tokens) == width and tokens[1:] == ["<ched>"] + ["<lcel>"] * (width - 2):
            continue  # One title spanning all data columns.
        headers.append((offset, cells))
    if len(headers) != 1:
        raise ValueError("expected one flat row of column headings")
    (offset, cells), = headers
    tokens = tags[offset]
    if len(tokens) != width or LINKS.intersection(tokens):
        raise ValueError("incomplete or merged column headings")
    names = [_key(s) for s in cells[1:]]
    wanted = [_key(c["label"]) for c in columns]
    if any(not name or frozen.MARKUP.fullmatch(name) for name in names) or len(set(names)) != len(names):
        raise ValueError("missing or duplicate column heading")
    if not 0 < len(wanted) < len(names):
        raise ValueError("expected a proper subset of the decoded columns")
    starts = [i for i in range(len(names) - len(wanted) + 1) if names[i:i + len(wanted)] == wanted]
    if len(starts) != 1:
        raise ValueError("requested headings do not form a unique consecutive run")
    first = starts[0] + 1  # slot zero is the row label
    return offset, cells, list(range(first, first + len(wanted)))


def _grid_end(header, headings, rows, tags):
    """A later header can change the grid, even when tagged as ordinary cells."""
    body = {row.offset: row.cells for row in rows}
    names = {_key(c) for c in headings[1:]}
    for offset in range(header + 1, len(tags)):
        data = tags[offset][1:]
        if "<ched>" in data or (offset not in body and "<fcel>" in data):
            return offset
        # A reordered set of numbered headings may have parsed as a body row.
        cells = body.get(offset)
        if cells and _key(cells[0]) == _key(headings[0]) and {_key(c) for c in cells[1:]} == names:
            return offset
    return len(tags)


def _row_issue(row, target, tokens, width, end):
    if row.offset >= end:
        return "another heading interrupts the grid"
    if not row.cells[0] or _key(row.cells[0]).rstrip(":") != _key(target["label"]).rstrip(":"):
        return "missing or conflicting row label"
    # Docling pads short rows to table width. Only explicit cells establish
    # physical slots, even if the remaining numbers look like a complete row.
    if len(tokens) != width:
        return "row width differs from header"
    if LINKS.intersection(tokens) or any(span != (1, 1) for span in row.spans.values()):
        return "merged or linked cells"
    if any(frozen.MARKUP.fullmatch(cell) for cell in row.cells):
        return "markup in a decoded cell"
    return None


def _project(spec, rows, table, tags, info):
    try:
        header, headings, slots = _select(spec["columns"], table, rows, tags)
    except ValueError as exc:
        info["issues"].append(str(exc))
        return []
    info["selected_slots"] = slots
    info["header_row"] = header
    rows = [r for r in rows if r.offset > header]
    selected = {slot: col["index"] for slot, col in zip(slots, spec["columns"])}
    end = _grid_end(header, headings, rows, tags)
    if end < len(tags):
        info["issues"].append(f"possible new header at row {end}")
    targets = spec["rows"]
    matched, passes, ambiguous, _ = frozen.match_rows(targets, rows)
    info["ambiguous_rows"] = [targets[i]["index"] for i, *_ in ambiguous]
    info["unmatched_rows"] = [r["index"] for i, r in enumerate(targets) if i not in matched]
    entries = []
    for i, target in enumerate(targets):
        if i not in matched:
            continue
        row = rows[matched[i]]
        record = {"row_index": target["index"], "model_label": row.cells[0],
                  "row_match": passes[i], **row.location()}
        reason = _row_issue(row, target, tags[row.offset], table["columns"], end)
        if reason:
            info["abstained_rows"].append({**record, "reason": reason})
            continue
        claims = frozen.column_claims(row)
        info["placements"].append({**record, "decoded_slots": [k for k, _ in claims],
                                   "ignored_slots": [k for k, _ in claims if k not in selected]})
        for slot, value in claims:
            if slot not in selected or value is None:
                continue
            # The scorer takes decimal strings, in the printed percentage scale.
            if (frozen.words(target["label"]) == "percentage" and value.endswith("%")
                    and frozen.NUMBER.fullmatch(value[:-1])):
                value = value[:-1]
            entries.append({"row": target["index"], "col": selected[slot], "value": value})
    return entries


def align(spec, raw_text):
    """Return scorer entries and placement evidence. None denotes a parse failure."""
    image, = spec["images"]
    info = {"table_id": spec["table_id"], "image": image, "adapter_revision": ADAPTER_REVISION,
            "issues": [], "selected_slots": [], "placements": [], "abstained_rows": [],
            "predicted_entries": 0}
    parts = list(frozen.chunks(raw_text))
    if not parts:
        info["issues"].append("no parseable OTSL table")
        return None, info
    if len(parts) != 1:
        info["issues"].append("multiple tables on the page")
        return [], info
    part, truncated = parts[0]
    if truncated:
        info["issues"].append("missing end tag, kept only terminated rows")
    if not part:
        return None, info
    try:
        rows, table = frozen.parse_table(part, image, 0)
    except Exception as exc:
        info["issues"].append(f"table discarded: {type(exc).__name__}: {exc}")
        return None, info
    # Consecutive separators still advance Docling's physical row offset.
    tags = [frozen.CELL_TOKEN.findall(line) for line in part.split("<nl>")]
    info["table"] = table
    entries = _project(spec, rows, table, tags, info)
    info["predicted_entries"] = len(entries)
    return entries, info


def adapt(input_path, raw_dir, output_dir):
    """Write one unit in the scorer's predictions/ and alignment/ format."""
    data = input_path.read_bytes()
    spec = json.loads(data)
    tid = spec["table_id"]
    if not TABLE_ID.fullmatch(tid) or len(spec["images"]) != 1:
        raise ValueError(f"Expected a single-image table ID in {input_path}")
    raw = raw_dir / (Path(spec["images"][0]).stem + ".txt")
    source = raw.read_bytes()
    entries, info = align(spec, source.decode("utf-8-sig"))
    info.update(input_sha256=hashlib.sha256(data).hexdigest(),
                raw_file=raw.name, raw_sha256=hashlib.sha256(source).hexdigest(),
                adapter_sha256=frozen.sha(Path(__file__)), docling_core=frozen.DOCLING_CORE,
                base_adapter_revision=frozen.ADAPTER_REVISION,
                base_adapter_sha256=frozen.sha(Path(frozen.__file__)))
    rel = Path(tid + ".json")
    if (output_dir / "predictions" / rel).exists() or (output_dir / "alignment" / rel).exists():
        raise FileExistsError(f"Duplicate output for {tid}")
    frozen.save(output_dir / "predictions" / rel, entries)
    frozen.save(output_dir / "alignment" / rel, info)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, nargs="+", required=True, help="model-facing input directories")
    parser.add_argument("--raw-dir", type=Path, required=True, help="OTSL files named <image stem>.txt")
    parser.add_argument("--bundle", type=Path, required=True, help="new directory for predictions and alignment")
    args = parser.parse_args(argv)
    if version("docling-core") != frozen.DOCLING_CORE:
        raise RuntimeError(f"requires docling-core=={frozen.DOCLING_CORE}")
    dest = args.bundle.resolve()
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        run = Path(tmp) / "run"
        for root in args.inputs:
            paths = sorted(root.rglob("input.json"))
            if not paths:
                parser.error(f"no model-facing input.json under {root}")
            for path in paths:
                adapt(path, args.raw_dir, run)
        run.rename(dest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
