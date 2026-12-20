"""Opt-in Census P60 symbol handling on top of Granite-Docling revision 6.

Keep the original row matches and column placements. Only interpret markers
where the placed token can be checked against a complete, unmerged raw row.
"""

import argparse
from collections import Counter
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import tempfile
import unicodedata

from . import granite_adapter as frozen


ADAPTER_REVISION = "census-symbols-1"
TABLE_ID = re.compile(r"census-p60/2023-income-[a-z0-9-]+")
YEAR = re.compile(r"(?:19|20)[0-9]{2}")


def _symbol(token):
    if token in {"N", "X"}:
        return None
    if token == "Z":
        return "0"
    if token.startswith("*"):
        amount = token[1:].strip().replace("−", "-").replace("–", "-")
        if frozen.NUMBER.fullmatch(amount):
            return amount
    return token


def _lines(raw_dir, page):
    """Keep the original row offsets, including consecutive <nl> separators."""
    if "raw_sha256" not in page:
        return []
    data = (raw_dir / page["raw_file"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != page["raw_sha256"]:
        raise ValueError(f"Raw output changed during alignment: {page['raw_file']}")
    raw = data.decode("utf-8-sig")
    before, start, rest = raw.partition("<otsl>")
    body, end, after = rest.partition("</otsl>")
    if (not start or not end or raw.count("<otsl>") != 1 or raw.count("</otsl>") != 1
            or frozen.CELL_TOKEN.search(before) or frozen.CELL_TOKEN.search(after)):
        return []
    first = frozen.CELL_TOKEN.search(body)
    return body[first.start():].split("<nl>") if first else []


def _raw_rows(lines, years, stubs, columns):
    """Record raw stubs even on rejected rows, and detect links to the row above."""
    rows = {}
    previous = None
    active = True
    for offset, line in enumerate(lines):
        tags = frozen.CELL_TOKEN.findall(line)
        if not tags:
            continue
        prefix, stub, *values = frozen.CELL_TOKEN.split(line)
        plain = unicodedata.normalize("NFKC", frozen.FORMAT_TAGS.sub("", stub))
        years.update(set(YEAR.findall(plain)))
        stubs[_label(stub)] += 1
        if "<ucel>" in tags or "<xcel>" in tags:
            rows.pop(previous, None)
        # A reordered flat header may share words with the correct columns
        # and escape the baseline's check for a disjoint column group.
        if "<ched>" in tags or (values and all(_label(v) in columns for v in values)):
            if rows or any(_label(v) in columns and _label(v) != col for v, col in zip(values, columns)):
                active = False
        if active and not prefix.strip() and tags[0] in {"<fcel>", "<rhed>"} and "<ched>" not in tags:
            rows[offset] = (stub, tags[1:], values)
        previous = offset
    return rows


def _label(s):
    return s.strip().removesuffix(".").casefold()


def _direct_rows(spec, info, raw_dir):
    """Recover literal tokens only when each requested column occupies its own slot."""
    labels = Counter(_label(r["label"]) for r in spec["rows"])
    years = Counter(r["label"][:4] for r in spec["rows"] if YEAR.match(r["label"]))
    n = len(spec["columns"])
    slots = list(range(1, n + 1))
    decoded_years = Counter()
    stubs = Counter()
    columns = [_label(c["label"]) for c in spec["columns"]]
    rows = {}
    complete = True
    for page in info["pages"]:
        lines = _lines(raw_dir, page)
        if not lines or len(page["tables"]) != 1:
            complete = False
            continue
        page_rows = _raw_rows(lines, decoded_years, stubs, columns)
        block = page["tables"][0]["decoded_column_block"]
        if block.get("headings_contradict_physical_order") or block.get("slots", slots) != slots:
            continue
        if block["fitting_runs_first_slot"] not in ([], [1]):
            continue
        rows[page["image"]] = page_rows
    direct = {}
    for p in info["placements"]:
        label = p["label"]
        if YEAR.match(label) and (not complete or len(label) != 4 or years[label] != 1 or decoded_years[label] != 1):
            continue
        if labels[_label(label)] != 1 or stubs[_label(label)] != 1 or p["row_match"] != "printed order":
            continue
        placement = p["column_placement"]
        if placement["rule"] != "complete row in published order" or placement["decoded_slots"] != slots:
            continue
        row = rows.get(p["image"], {}).get(p["row"])
        if row is None or p["table"] != 0:
            continue
        stub, tags, values = row
        if (_label(stub) != _label(label) or tags[:n] != ["<fcel>"] * n
                or any(tag != "<ecel>" for tag in tags[n:]) or any(t.strip() for t in values[n:])):
            continue
        for col, value in zip(spec["columns"], values[:n], strict=True):
            direct[p["row_index"], col["index"]] = value.strip()
    return direct


def adapt(input_path, raw_dir, run):
    spec = json.loads(input_path.read_bytes())
    tid = spec["table_id"]
    if not TABLE_ID.fullmatch(tid):
        raise ValueError(f"Expected a 2023 Census P60 income table in {input_path}")
    rel = tid + ".json"
    pred_path, info_path = run / "predictions" / rel, run / "alignment" / rel
    if pred_path.exists() or info_path.exists():
        raise FileExistsError(f"Repeated table ID: {tid}")
    frozen.adapt(input_path, raw_dir, run)
    pred, info = json.loads(pred_path.read_bytes()), json.loads(info_path.read_bytes())
    direct = _direct_rows(spec, info, raw_dir)
    entries, changes = [], []
    for entry in pred or []:
        pos = entry["row"], entry["col"]
        raw = direct.get(pos)
        # Docling can discard digits after markup. An apparent '*1' from
        # '*1<sup>2</sup>3' must never become a valid numeric prediction.
        if raw is not None and raw.replace("−", "-") == entry["value"]:
            value = _symbol(entry["value"])
            if value != entry["value"]:
                changes.append({**entry, "raw": raw, "after": value})
                if value is None:
                    continue
                entry = {**entry, "value": value}
        entries.append(entry)
    info.update(base_adapter_revision=info["adapter_revision"], base_adapter_sha256=info["adapter_sha256"],
                adapter_revision=ADAPTER_REVISION, adapter_sha256=frozen.sha(Path(__file__)),
                symbol_changes=changes, predicted_entries=len(entries))
    frozen.save(pred_path, entries if pred is not None else None)
    frozen.save(info_path, info)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True, help="directory of Census model inputs")
    parser.add_argument("--raw-dir", type=Path, required=True, help="original OTSL files")
    parser.add_argument("--bundle", type=Path, required=True, help="new directory for predictions and alignment")
    args = parser.parse_args(argv)
    if version("docling-core") != frozen.DOCLING_CORE:
        raise RuntimeError(f"requires docling-core=={frozen.DOCLING_CORE}")
    dest = args.bundle.resolve()
    if dest.exists():
        raise FileExistsError(dest)
    paths = sorted(args.inputs.rglob("input.json"))
    if not paths:
        parser.error(f"no model-facing input.json under {args.inputs}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        run = Path(tmp) / "run"
        for path in paths:
            adapt(path, args.raw_dir, run)
        run.rename(dest)
    return 0


if __name__ == "__main__":
    main()
