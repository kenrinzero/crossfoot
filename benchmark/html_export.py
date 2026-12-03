"""Export held-out HTML units (SEC 10-K and BLS CPI) with a pinned browser."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path

from .pilot import ROOT, provenance, write_json


HTML_FAMILIES = ("sec-10k", "bls-cpi")
DEFAULT_UNIT = "sec-10k/msft-fy2025-balance-sheet"
DEFAULT_BROWSER_BUILD = "chromium_headless_shell-1255"
PINNED_BROWSER_VERSION = "Google Chrome for Testing 159.0.8154.6"
VIEWPORT_CSS_PX = (1280, 6000)
DEVICE_SCALE_FACTOR = 2
CROP_PADDING_PX = 24

# Documented in plans/archive/crossfoot-huggingface.md (AI Notes): the printed
# Apple common-stock label states the two share counts stored as reference cells.
KNOWN_FOUR_DIGIT_LABEL_OVERLAPS = {
    "sec-10k/aapl-fy2023-balance-sheet": frozenset({"15550061", "15943425"}),
}

# Neutral offline stylesheet recorded verbatim in manifest.json. The vendored
# SEC and BLS files reference external stylesheets that are not vendored.
NEUTRAL_STYLESHEET = (
    "html, body { background: #ffffff; color: #111111; margin: 0; padding: 16px; "
    "font-family: Arial, Helvetica, sans-serif; font-size: 13px; line-height: 1.35; }\n"
    "table { border-collapse: collapse; width: auto !important; }\n"
    "caption { text-align: left; font-weight: bold; margin-bottom: 8px; }\n"
    "th, td { border: 1px solid #cbd5e1 !important; padding: 4px 10px; vertical-align: top; }\n"
    "th:not([scope=\"row\"]) { background: #f8fafc; font-weight: bold; text-align: center; }\n"
    "th[scope=\"row\"], tbody tr > td:first-child { text-align: left; font-weight: normal; }\n"
    "tbody td:not(:first-child) { text-align: right; white-space: nowrap; }\n"
    "th p, td p { margin: 0; }\n"
    "a { color: inherit; text-decoration: none; }\n"
    "tr.greenbar { background: #f8fafc; }\n"
)

_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_CELL_SCAN = re.compile(
    r"^\s*\$?\s*\(\s*\$?\s*(?P<paren>" + _NUMBER + r")\s*\)\s*$"
    r"|^\s*\$?\s*(?P<plain>-?" + _NUMBER + r")\s*$"
)
_TRANSLATE = str.maketrans({
    "\u2212": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u00a0": " ",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
})
_ACCESSION_URL_RE = re.compile(r"(sec\.gov/Archives/edgar/data/\d+/(\d+)/)R\d+\.htm")
_ACCESSION_REF_RE = re.compile(r"(?:\((\d{10}-\d{2}-\d{6})\))?,\s*(R\d+\.htm)")
_BARE_URL_RE = re.compile(r"((?:sec\.gov|bls\.gov|www\d*\.[^\s)]+)/[^\s)]+)")


def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    return digest_bytes(Path(path).read_bytes())


def norm_text(text):
    return " ".join(text.translate(_TRANSLATE).split())


def norm_label(text):
    return norm_text(text).lower()


def parse_cell_value(raw):
    """Parse one printed HTML cell into a normalized decimal string, None, or ('UNPARSED', text)."""
    cleaned = norm_text(raw)
    if not cleaned or cleaned in ("-", "--", "---", "N/A"):
        return None
    match = _CELL_SCAN.match(cleaned)
    if not match:
        return ("UNPARSED", cleaned)
    if match.group("paren") is not None:
        return "-" + match.group("paren").replace(",", "")
    return match.group("plain").replace(",", "")


def source_from_ledger(path):
    """Resolve URL and verify byte size + SHA-256 against sources/SOURCES.md."""
    ledger_lines = (ROOT / "sources/SOURCES.md").read_text(encoding="utf-8").splitlines()
    accession_bases = {}
    filing_bases = {}
    target_row = None
    prefix = f"| `{path}` |"
    for line in ledger_lines:
        if not line.startswith("| `sources/"):
            continue
        parts = line.split("|")
        if len(parts) < 6:
            continue
        row_path = parts[1].strip(" `")
        origin = parts[3].strip()
        m_acc = _ACCESSION_URL_RE.search(origin)
        if m_acc:
            accession_bases[m_acc.group(2)] = m_acc.group(1)
            filing_key = "-".join(Path(row_path).name.split("-")[:2])
            filing_bases[filing_key] = m_acc.group(1)
        if line.startswith(prefix):
            target_row = parts
    if target_row is None:
        raise ValueError(f"Source missing from ledger: {path}")
    size = int(target_row[2].strip())
    origin = target_row[3].strip()
    expected_sha = target_row[4].strip(" `")
    data = (ROOT / path).read_bytes()
    actual_sha = digest_bytes(data)
    if len(data) != size or actual_sha != expected_sha:
        raise ValueError(f"Source differs from ledger: {path}")

    m_url = _BARE_URL_RE.search(origin)
    if m_url:
        url = "https://" + m_url.group(1)
    else:
        m_ref = _ACCESSION_REF_RE.search(origin)
        if not m_ref or "same accession" not in origin:
            raise ValueError(f"Cannot resolve public URL from ledger origin: {origin}")
        if m_ref.group(1):
            base = accession_bases.get(m_ref.group(1).replace("-", ""))
        else:
            filing_key = "-".join(Path(path).name.split("-")[:2])
            base = filing_bases.get(filing_key)
        if not base:
            raise ValueError(f"Cannot resolve EDGAR base URL in ledger for: {path}")
        url = "https://" + base + m_ref.group(2)
    return {"path": path, "url": url, "sha256": actual_sha}


class _HtmlTableParser(HTMLParser):
    """Parse top-level <table> elements while recording verbatim <tr>/<caption> spans."""

    def __init__(self, raw):
        super().__init__(convert_charrefs=True)
        self._raw = raw
        self._line_offsets = [0]
        for line in raw.splitlines(keepends=True):
            self._line_offsets.append(self._line_offsets[-1] + len(line))
        self.tables = []
        self._stack = []
        self._row = None
        self._cell = None
        self._caption_start = None

    def _offset(self):
        lineno, col = self.getpos()
        return self._line_offsets[lineno - 1] + col

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        ad = dict(attrs)
        off = self._offset()
        if t == "table":
            tbl = {
                "attrs": ad,
                "start": off,
                "open_end": off + len(self.get_starttag_text() or ""),
                "end": None,
                "caption_html": None,
                "rows": [],
            }
            self._stack.append(tbl)
            if len(self._stack) == 1:
                self.tables.append(tbl)
        elif len(self._stack) == 1:
            if t == "caption":
                self._caption_start = off
            elif t == "tr":
                self._row = {"attrs": ad, "start": off, "end": None, "cells": []}
                self._stack[-1]["rows"].append(self._row)
            elif t in ("th", "td") and self._row is not None:
                self._cell = {
                    "tag": t,
                    "attrs": ad,
                    "colspan": int(ad.get("colspan", 1) or 1),
                    "rowspan": int(ad.get("rowspan", 1) or 1),
                    "parts": [],
                }
                self._row["cells"].append(self._cell)
            elif t == "br" and self._cell is not None:
                self._cell["parts"].append(" ")

    def handle_endtag(self, tag):
        t = tag.lower()
        off = self._offset()
        close_end = self._raw.find(">", off)
        close_end = close_end + 1 if close_end != -1 else off
        if len(self._stack) == 1:
            if t in ("th", "td") and self._cell is not None:
                self._cell["text"] = norm_text("".join(self._cell["parts"]))
                del self._cell["parts"]
                self._cell = None
            elif t == "tr" and self._row is not None:
                self._row["end"] = close_end
                self._row["html"] = self._raw[self._row["start"]:close_end]
                self._row = None
            elif t == "caption" and self._caption_start is not None:
                self._stack[-1]["caption_html"] = self._raw[self._caption_start:close_end]
                self._caption_start = None
        if t == "table" and self._stack:
            tbl = self._stack.pop()
            if not self._stack:
                tbl["end"] = close_end
                tbl["html"] = self._raw[tbl["start"]:close_end]

    def handle_data(self, data):
        if self._cell is not None:
            self._cell["parts"].append(data)


def select_source_table(raw, family):
    """Locate the unique target data table in a vendored SEC 10-K or BLS CPI HTML file."""
    parser = _HtmlTableParser(raw)
    parser.feed(raw)
    want_class = "report" if family == "sec-10k" else "regular"
    matches = [t for t in parser.tables if want_class in t["attrs"].get("class", "").split()]
    if len(matches) != 1:
        raise ValueError(f"Expected 1 table.{want_class} in {family} HTML source, found {len(matches)}")
    table = matches[0]
    table_id = table["attrs"].get("id")
    selector = f"table.{want_class}#{table_id}" if table_id else f"table.{want_class}"
    return table, selector


def expand_headers(header_rows):
    """Expand colspan/rowspan across leading <th> rows into per-column leaf & stacked labels."""
    grid = []
    for r_idx, row in enumerate(header_rows):
        while len(grid) <= r_idx:
            grid.append([])
        col = 0
        for cell in row["cells"]:
            while col < len(grid[r_idx]) and grid[r_idx][col] is not None:
                col += 1
            for dr in range(cell["rowspan"]):
                while len(grid) <= r_idx + dr:
                    grid.append([])
                for dc in range(cell["colspan"]):
                    while len(grid[r_idx + dr]) <= col + dc:
                        grid[r_idx + dr].append(None)
                    grid[r_idx + dr][col + dc] = cell["text"]
            col += cell["colspan"]
    if not grid:
        return [], []
    width = max(len(r) for r in grid)
    leaves, stacked = [], []
    for c in range(width):
        col_texts = [grid[r][c] for r in range(len(grid)) if c < len(grid[r]) and grid[r][c]]
        dedup = []
        for text in col_texts:
            if not dedup or dedup[-1] != text:
                dedup.append(text)
        leaves.append(dedup[-1] if dedup else "")
        stacked.append(" / ".join(dedup))
    return leaves, stacked


def audit_html_table(unit, raw, family):
    """Check header coverage, row coverage, cell values, and unresolved placements."""
    table, selector = select_source_table(raw, family)
    header_tr_indices = []
    for idx, row in enumerate(table["rows"]):
        if row["cells"] and all(c["tag"] == "th" for c in row["cells"]):
            header_tr_indices.append(idx)
        else:
            break
    if not header_tr_indices:
        raise ValueError(f"{unit['table_id']}: no leading <th> header rows found in {selector}")

    header_rows = [table["rows"][i] for i in header_tr_indices]
    leaf_headers, stacked_headers = expand_headers(header_rows)
    printed_data_leaves = leaf_headers[1:]
    printed_data_stacked = stacked_headers[1:]
    requested_columns = [c["label"] for c in unit["columns"]]

    header_mismatches = []
    if len(printed_data_leaves) != len(requested_columns):
        header_mismatches.append({
            "reason": "column_count_mismatch",
            "printed_count": len(printed_data_leaves),
            "requested_count": len(requested_columns),
        })
    else:
        for col_obj, leaf, stack in zip(unit["columns"], printed_data_leaves, printed_data_stacked):
            req = col_obj["label"]
            if norm_label(req) not in (norm_label(leaf), norm_label(stack)):
                header_mismatches.append({
                    "col": col_obj["index"],
                    "requested": req,
                    "printed_leaf": leaf,
                    "printed_stacked": stack,
                })

    ncols = len(unit["columns"])
    expected_by_row = {}
    for cell in unit["cells"]:
        expected_by_row.setdefault(cell["row"], {})[cell["col"]] = cell["value"]

    hdr_count = len(header_tr_indices)
    parsed_body = []
    for tr_idx in range(hdr_count, len(table["rows"])):
        row = table["rows"][tr_idx]
        if len(row["cells"]) != ncols + 1:
            parsed_body.append((tr_idx, None, None, None))
            continue
        src_label = row["cells"][0]["text"]
        raw_vals = {ci: row["cells"][ci]["text"] for ci in range(1, ncols + 1)}
        parsed_vals = {ci: parse_cell_value(raw_vals[ci]) for ci in range(1, ncols + 1)}
        parsed_body.append((tr_idx, src_label, raw_vals, parsed_vals))

    matched = {}
    unresolved = []
    used_trs = set()
    cursor_tr = hdr_count - 1

    # Pass 1: resolve numeric rows in reading order; allow unique re-anchored fallback.
    for r in unit["rows"]:
        ridx = r["index"]
        rlbl = r["label"]
        expected = expected_by_row.get(ridx)
        if not expected:
            continue

        def _matches_values(parsed_vals):
            if parsed_vals is None:
                return False
            return all(
                (expected.get(ci) is None and parsed_vals[ci] is None)
                or (expected.get(ci) is not None and parsed_vals[ci] == expected.get(ci))
                for ci in range(1, ncols + 1)
            )

        cands_all = [item for item in parsed_body if item[0] not in used_trs and _matches_values(item[3])]
        cands_fwd = [item for item in cands_all if item[0] > cursor_tr]

        chosen = None
        reanchored = False
        exact_fwd = [item for item in cands_fwd if norm_label(item[1]) == norm_label(rlbl)]
        if exact_fwd:
            chosen = exact_fwd[0]
        elif cands_fwd:
            sub_fwd = [
                item for item in cands_fwd
                if norm_label(item[1]) in norm_label(rlbl) or norm_label(rlbl) in norm_label(item[1])
            ]
            if sub_fwd:
                chosen = sub_fwd[0]
            elif len(cands_fwd) == 1:
                chosen = cands_fwd[0]
            else:
                unresolved.append({
                    "row": ridx,
                    "unit_label": rlbl,
                    "reason": "ambiguous_forward_value_matches",
                    "candidate_tr_indices": [item[0] for item in cands_fwd],
                })
                continue
        else:
            exact_any = [item for item in cands_all if norm_label(item[1]) == norm_label(rlbl)]
            if len(exact_any) == 1:
                chosen = exact_any[0]
                reanchored = True
            else:
                unresolved.append({
                    "row": ridx,
                    "unit_label": rlbl,
                    "reason": "no_unique_value_match",
                    "candidate_tr_indices": [item[0] for item in cands_all],
                })
                continue

        tr_idx, src_label, raw_vals, parsed_vals = chosen
        used_trs.add(tr_idx)
        if not reanchored:
            cursor_tr = tr_idx
        matched[ridx] = {
            "row": ridx,
            "unit_label": rlbl,
            "source_tr_index": tr_idx,
            "source_label": src_label,
            "label_exact": norm_label(src_label) == norm_label(rlbl),
            "label_only": False,
            "reanchored": reanchored,
            "_raw_vals": raw_vals,
            "_parsed_vals": parsed_vals,
        }

    # Pass 2: resolve label-only rows strictly between surrounding non-reanchored rows.
    ordered_ids = [r["index"] for r in unit["rows"]]
    for pos, r in enumerate(unit["rows"]):
        ridx = r["index"]
        if ridx in matched or any(item["row"] == ridx for item in unresolved):
            continue
        rlbl = r["label"]
        prev_tr = hdr_count - 1
        for k in range(pos - 1, -1, -1):
            m_prev = matched.get(ordered_ids[k])
            if m_prev and not m_prev["reanchored"]:
                prev_tr = m_prev["source_tr_index"]
                break
        next_tr = len(table["rows"])
        for k in range(pos + 1, len(ordered_ids)):
            m_next = matched.get(ordered_ids[k])
            if m_next and not m_next["reanchored"]:
                next_tr = m_next["source_tr_index"]
                break
        between = [
            item for item in parsed_body
            if prev_tr < item[0] < next_tr
            and item[0] not in used_trs
            and item[3] is not None
            and all(v is None for v in item[3].values())
            and norm_label(item[1]) == norm_label(rlbl)
        ]
        if len(between) == 1:
            tr_idx, src_label, raw_vals, parsed_vals = between[0]
            used_trs.add(tr_idx)
            matched[ridx] = {
                "row": ridx,
                "unit_label": rlbl,
                "source_tr_index": tr_idx,
                "source_label": src_label,
                "label_exact": True,
                "label_only": True,
                "reanchored": False,
                "_raw_vals": raw_vals,
                "_parsed_vals": parsed_vals,
            }
        else:
            unresolved.append({
                "row": ridx,
                "unit_label": rlbl,
                "reason": f"label_only_not_unique_between_tr_{prev_tr}_and_{next_tr}",
                "candidate_tr_indices": [item[0] for item in between],
            })

    # Position-by-position audit across every resolved row (occupied + blank).
    positions_checked = matched_numbers = matched_blanks = 0
    position_mismatches = []
    row_records = []
    label_differences = []
    for r in unit["rows"]:
        ridx = r["index"]
        rec = matched.get(ridx)
        if rec is None:
            continue
        expected = expected_by_row.get(ridx, {})
        raw_vals = rec.pop("_raw_vals")
        parsed_vals = rec.pop("_parsed_vals")
        for ci in range(1, ncols + 1):
            positions_checked += 1
            exp_v = expected.get(ci)
            got_v = parsed_vals[ci]
            if exp_v is None and got_v is None:
                matched_blanks += 1
            elif exp_v is not None and got_v == exp_v:
                matched_numbers += 1
            else:
                position_mismatches.append({
                    "row": ridx,
                    "col": ci,
                    "printed": raw_vals[ci],
                    "reference": exp_v,
                })
        row_records.append(rec)
        if not rec["label_exact"]:
            label_differences.append({
                "row": ridx,
                "source_tr_index": rec["source_tr_index"],
                "unit_label": rec["unit_label"],
                "source_label": rec["source_label"],
            })

    audit = {
        "table_id": unit["table_id"],
        "family": family,
        "selector": selector,
        "header_tr_indices": header_tr_indices,
        "stub_header": leaf_headers[0] if leaf_headers else "",
        "printed_column_headers": printed_data_leaves,
        "printed_column_headers_stacked": printed_data_stacked,
        "requested_column_headers": requested_columns,
        "header_mismatches": header_mismatches,
        "requested_rows": len(unit["rows"]),
        "resolved_rows": len(row_records),
        "reanchored_rows": sum(1 for r in row_records if r["reanchored"]),
        "label_only_rows": sum(1 for r in row_records if r["label_only"]),
        "rows": row_records,
        "label_differences": label_differences,
        "unresolved_rows": unresolved,
        "positions_checked": positions_checked,
        "matched_numbers": matched_numbers,
        "matched_blanks": matched_blanks,
        "mismatches": position_mismatches,
    }
    return table, audit


def build_offline_excerpt(table, audit, family):
    """Build a self-contained offline HTML document from the verbatim vendored table."""
    if family == "sec-10k":
        mode = "whole_html_table"
        rendered_tr_indices = list(range(len(table["rows"])))
        table_html = table["html"]
    elif family == "bls-cpi":
        mode = "header_and_unit_rows"
        header_trs = audit["header_tr_indices"]
        body_trs = sorted({r["source_tr_index"] for r in audit["rows"]})
        rendered_tr_indices = header_trs + body_trs
        open_tag = table["html"][: table["open_end"] - table["start"]]
        caption_html = table["caption_html"] or ""
        thead_html = "<thead>" + "".join(table["rows"][i]["html"] for i in header_trs) + "</thead>"
        tbody_html = "<tbody>" + "".join(table["rows"][i]["html"] for i in body_trs) + "</tbody>"
        table_html = f"{open_tag}{caption_html}{thead_html}{tbody_html}</table>"
    else:
        raise ValueError(f"Unsupported HTML family: {family}")

    if re.search(r"(?i)<(?:script|link|iframe|img)\b", table_html):
        raise ValueError(f"{audit['table_id']}: unexpected active or external tag inside vendored table")

    document = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<style>\n{NEUTRAL_STYLESHEET}</style></head>"
        f"<body>\n{table_html}\n</body></html>\n"
    )
    return document, mode, rendered_tr_indices


def check_answer_leakage(unit, instruction):
    """Reject unexpected 4+-digit reference cell values in model-facing text."""
    cell_vals = {
        c["value"] for c in unit["cells"] if len(re.sub(r"[^0-9]", "", c["value"])) >= 4
    }
    model_text = " ".join(
        [instruction]
        + [r["label"] for r in unit["rows"]]
        + [c["label"] for c in unit["columns"]]
    )
    found = set(re.findall(r"\d{4,}", model_text.replace(",", ""))) & cell_vals
    allowed = KNOWN_FOUR_DIGIT_LABEL_OVERLAPS.get(unit["table_id"], frozenset())
    unexpected = sorted(found - allowed)
    if unexpected:
        raise ValueError(
            f"{unit['table_id']}: unexpected 4+-digit reference figures in model input: {unexpected}"
        )
    return sorted(found)


def find_browser(explicit=None):
    """Locate the pinned headless Chromium binary."""
    if explicit is not None:
        path = Path(explicit)
        if not path.is_file():
            raise FileNotFoundError(f"Browser binary not found: {path}")
        return path
    env_path = os.environ.get("CROSSFOOT_HTML_BROWSER")
    if env_path:
        path = Path(env_path)
        if not path.is_file():
            raise FileNotFoundError(f"CROSSFOOT_HTML_BROWSER not found: {path}")
        return path
    candidates = []
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(
            Path(local_app) / "ms-playwright" / DEFAULT_BROWSER_BUILD
            / "chrome-headless-shell-win64" / "chrome-headless-shell.exe"
        )
    home = Path.home()
    candidates.extend([
        home / ".cache/ms-playwright" / DEFAULT_BROWSER_BUILD / "chrome-headless-shell-linux64/chrome-headless-shell",
        home / "Library/Caches/ms-playwright" / DEFAULT_BROWSER_BUILD / "chrome-headless-shell-mac-arm64/chrome-headless-shell",
    ])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        f"Pinned browser {DEFAULT_BROWSER_BUILD} not found; pass --browser PATH or set CROSSFOOT_HTML_BROWSER"
    )


def browser_metadata(browser_path, require_pinned_version=True):
    """Read and optionally pin the browser executable's exact version and hash."""
    out = subprocess.check_output([str(browser_path), "--version"], text=True, stderr=subprocess.STDOUT).strip()
    if require_pinned_version and out != PINNED_BROWSER_VERSION:
        raise ValueError(
            f"Browser version mismatch: expected {PINNED_BROWSER_VERSION!r}, got {out!r}"
        )
    return {
        "build": DEFAULT_BROWSER_BUILD,
        "version": out,
        "binary_name": browser_path.name,
        "binary_sha256": digest(browser_path),
    }


def render_html_document(html_document, output_png, browser_path, viewport=VIEWPORT_CSS_PX, scale=DEVICE_SCALE_FACTOR):
    """Render an offline HTML document with the pinned headless browser and tight-crop."""
    from PIL import Image, ImageChops

    flags = [
        "--disable-gpu",
        "--hide-scrollbars",
        f"--force-device-scale-factor={scale}",
        f"--window-size={viewport[0]},{viewport[1]}",
    ]
    with tempfile.TemporaryDirectory(dir=output_png.parent) as tmp:
        tmp_dir = Path(tmp)
        html_file = tmp_dir / "excerpt.html"
        raw_png = tmp_dir / "raw.png"
        html_file.write_text(html_document, encoding="utf-8", newline="\n")
        cmd = [str(browser_path), *flags, f"--screenshot={raw_png}", html_file.resolve().as_uri()]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0 or not raw_png.is_file():
            raise RuntimeError(
                f"Browser screenshot failed (exit {result.returncode}): {result.stderr.strip()}"
            )
        im = Image.open(raw_png).convert("RGB")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bbox = ImageChops.difference(im, bg).getbbox()
        if bbox is None:
            raise ValueError("Rendered HTML screenshot is completely blank")
        if bbox[2] >= im.size[0] - 8 or bbox[3] >= im.size[1] - 8:
            raise ValueError(
                f"Rendered table clipped against viewport {im.size} (content bbox={bbox}); increase viewport"
            )
        crop_box = (
            max(0, bbox[0] - CROP_PADDING_PX),
            max(0, bbox[1] - CROP_PADDING_PX),
            min(im.size[0], bbox[2] + CROP_PADDING_PX),
            min(im.size[1], bbox[3] + CROP_PADDING_PX),
        )
        cropped = im.crop(crop_box)
        cropped.save(output_png)
        size = list(cropped.size)
    return {
        "flags": flags,
        "viewport_css_px": list(viewport),
        "device_scale_factor": scale,
        "content_bbox_px": list(bbox),
        "crop_box_px": list(crop_box),
        "crop_padding_px": CROP_PADDING_PX,
        "image_size_px": size,
        "sha256": digest(output_png),
    }


def make_instruction(unit, family):
    source = unit["source"]
    description = source["table"]
    if source["title"] not in description:
        description += f" ({source['title']})"
    if family == "sec-10k":
        return (
            f"Transcribe {description}, {source['period']}. "
            "Return each number at its requested row and column index. "
            "Remove dollar signs and thousands separators, write parenthesized amounts as negatives, "
            "and leave blank or dash cells empty."
        )
    return (
        f"Transcribe {description}, {source['period']}. "
        "Return each relative importance figure at its requested row and column index. "
        "Leave empty cells blank."
    )


def check_all_html_units():
    """Run header, row, and cell coverage audits across all 19 HTML units."""
    reports = []
    for family in HTML_FAMILIES:
        for path in sorted((ROOT / "tables" / family).glob("*.cells.json")):
            unit = json.loads(path.read_bytes())
            raw = (ROOT / unit["source"]["path"]).read_text(encoding="utf-8", errors="replace")
            _, audit = audit_html_table(unit, raw, family)
            reports.append(audit)
    return reports


def export(destination, table_id=DEFAULT_UNIT, browser=None, allow_browser_version=False):
    family = table_id.split("/", 1)[0]
    if family not in HTML_FAMILIES:
        raise ValueError(f"Not an HTML unit family: {table_id}")
    ref = ROOT / "tables" / f"{table_id}.cells.json"
    if not ref.is_file():
        raise FileNotFoundError(f"Unit file not found: {ref}")

    manifest = provenance()
    browser_path = find_browser(browser)
    browser_info = browser_metadata(browser_path, require_pinned_version=not allow_browser_version)

    unit = json.loads(ref.read_bytes())
    source = unit["source"]
    ledger = source_from_ledger(source["path"])
    raw_html = (ROOT / source["path"]).read_text(encoding="utf-8", errors="replace")

    table, audit = audit_html_table(unit, raw_html, family)
    if audit["header_mismatches"]:
        raise ValueError(f"{table_id}: header mismatch against vendored HTML: {audit['header_mismatches']}")
    if audit["mismatches"]:
        raise ValueError(f"{table_id}: cell value mismatch against vendored HTML: {audit['mismatches']}")

    document, mode, rendered_tr_indices = build_offline_excerpt(table, audit, family)
    instruction = make_instruction(unit, family)
    known_overlaps = check_answer_leakage(unit, instruction)

    dest = destination.resolve()
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        bundle = Path(tmp) / "bundle"
        input_dir = bundle / "inputs" / table_id
        input_dir.mkdir(parents=True)
        image_name = f"{Path(table_id).name}.png"
        image_path = input_dir / image_name
        snap = render_html_document(document, image_path, browser_path)

        write_json(bundle / "source-audit.json", audit)
        input_file = input_dir / "input.json"
        write_json(input_file, {
            "table_id": table_id,
            "images": [image_name],
            "instruction": instruction,
            "rows": unit["rows"],
            "columns": unit["columns"],
        })
        reference = bundle / "references" / f"{table_id}.cells.json"
        reference.parent.mkdir(parents=True)
        reference.write_bytes(ref.read_bytes())

        region = {
            "image": image_name,
            "mode": mode,
            "selector": audit["selector"],
            "header_tr_indices": audit["header_tr_indices"],
            "rendered_tr_indices": rendered_tr_indices,
            "row_indices": [r["row"] for r in audit["rows"]],
            "unresolved_row_indices": [r["row"] for r in audit["unresolved_rows"]],
            "column_indices": [c["index"] for c in unit["columns"]],
            "coordinate_origin": "top_left",
            "content_bbox_px": snap["content_bbox_px"],
            "crop_box_px": snap["crop_box_px"],
            "image_size_px": snap["image_size_px"],
            "sha256": snap["sha256"],
        }
        manifest.update(
            split="test",
            family=family,
            exporter_sha256=digest(Path(__file__)),
            region_rule=(
                "Verbatim vendored SEC <table class='report'> rendered offline in pinned headless Chromium."
                if family == "sec-10k"
                else "Verbatim vendored BLS <caption>, <thead>, and unit <tr> rows rendered offline in pinned headless Chromium."
            ),
            renderer={
                "kind": "pinned_headless_chromium",
                **browser_info,
                "snapshot_settings": {
                    "flags": snap["flags"],
                    "viewport_css_px": snap["viewport_css_px"],
                    "device_scale_factor": snap["device_scale_factor"],
                    "crop_padding_px": snap["crop_padding_px"],
                    "offline_stripped_external_assets": True,
                    "stylesheet": NEUTRAL_STYLESHEET,
                    "stylesheet_sha256": digest_bytes(NEUTRAL_STYLESHEET.encode("utf-8")),
                },
            },
            units=[{
                "table_id": table_id,
                "source": ledger,
                "input": input_file.relative_to(bundle).as_posix(),
                "input_sha256": digest(input_file),
                "reference": reference.relative_to(bundle).as_posix(),
                "reference_sha256": digest(reference),
                "known_four_digit_label_overlaps": known_overlaps,
                "regions": [region],
            }],
        )
        write_json(bundle / "manifest.json", manifest)
        bundle.rename(dest)
    return audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="new output directory for the exported bundle")
    parser.add_argument("--unit", default=DEFAULT_UNIT, help=f"HTML table_id (default: {DEFAULT_UNIT})")
    parser.add_argument("--browser", type=Path, default=None, help="path to pinned headless Chromium executable")
    parser.add_argument("--allow-browser-version", action="store_true", help="skip exact browser version pin check")
    args = parser.parse_args()
    audit = export(args.destination, args.unit, args.browser, args.allow_browser_version)
    print(
        f"{audit['table_id']}: headers={len(audit['requested_column_headers'])}/{len(audit['printed_column_headers'])}, "
        f"rows={audit['resolved_rows']}/{audit['requested_rows']} "
        f"(unresolved={len(audit['unresolved_rows'])}, reanchored={audit['reanchored_rows']}), "
        f"positions={audit['matched_numbers']} numbers + {audit['matched_blanks']} blanks / {audit['positions_checked']}"
    )


if __name__ == "__main__":
    main()
