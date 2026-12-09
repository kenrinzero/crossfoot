"""Place Granite-Docling OTSL output on a unit's published rows and columns.

The baseline model returns one OTSL table per image and receives no row or
column labels. This adapter reads the model-facing ``input.json`` and the raw
text saved for each image. It matches decoded row labels to the requested labels
and assigns each matched row's cells to published column indices. It reads no
source document, manifest or reference value. Where the evidence for a placement
is ambiguous it leaves the position empty and records why.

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


ADAPTER_REVISION = 6
DOCLING_CORE = "2.109.0"
MIN_SIMILARITY = 0.72
# A row whose printed headings confirm a path label outranks an equally similar
# row without them. Results on the development set are the same for 0 to 0.2.
PATH_BONUS = 0.05
# Two scores closer than this are a tie (floating-point slack only; results on
# the development set are the same up to 0.05).
TIE = 1e-9
CELL_TOKEN = re.compile(r"<(?:fcel|ecel|ched|rhed|srow|lcel|ucel|xcel)>")
EMPTY = re.compile(r"(?:[\s.·…\-−–—]+|\(\*\*\))?")
FORMAT_TAGS = re.compile(r"</?(?:b|i|u|strong|em|sup|sub)>")
PATH_SEPARATOR = re.compile(r"\s+/\s+|:")
PARENTHETICAL = re.compile(r"\(.*\)")
MARKUP = re.compile(r"(?:\s*<[a-z_/|]+>\s*)+")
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
    # For a wholly parenthesized label: the label joined to the body row it
    # qualifies. It only ever matches exactly.
    qualified: str | None = None
    # Label-only lines printed above the row in the same table, in order.
    headings: tuple[str, ...] = ()

    def location(self):
        return {"image": self.image, "table": self.table, "row": self.offset}


def value_text(text):
    return FORMAT_TAGS.sub("", text).strip().replace("−", "-")


def has_body(cells):
    return any(s and (re.search(r"[0-9]", s) or EMPTY.fullmatch(s)) for s in cells[1:])


def vertical_header_links(offset, tags, grid, spans):
    """Resolve literal <ucel> links to single-column header origins in the same slot."""
    links = []
    if offset >= len(tags):
        return links
    for col, tag in enumerate(tags[offset]):
        if tag != "<ucel>" or col >= len(grid[offset]) or grid[offset][col]:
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
    # Docling can report fewer rows than its cells occupy on degenerate output;
    # size the grid by the cells so no cell falls outside it.
    num_rows = max([table.num_rows] + [cell.end_row_offset_idx for cell in table.table_cells])
    num_cols = max([table.num_cols] + [cell.end_col_offset_idx for cell in table.table_cells])
    grid = [[""] * num_cols for _ in range(num_rows)]
    spans = [{} for _ in grid]
    for cell in table.table_cells:
        # A spanned number has a single origin. Filling its covered slots would
        # manufacture duplicate predictions. The same applies to label cells.
        grid[cell.start_row_offset_idx][cell.start_col_offset_idx] = value_text(cell.text)
        if cell.text.strip():
            spans[cell.start_row_offset_idx][cell.start_col_offset_idx] = (cell.row_span, cell.col_span)
    rows = []
    preceding = []
    headings = []
    top = []
    body_started = False
    last_body_label = None
    for offset, cells in enumerate(grid):
        if not cells:
            continue
        label = cells[0]
        if has_body(cells):
            body_started = True
            variants = [label]
            for n in range(1, min(2, len(preceding)) + 1):
                variants.append(" ".join([*preceding[-n:], label]).strip())
            qualified = None
            if PARENTHETICAL.fullmatch(label) and last_body_label:
                # A wholly parenthesized label printed under a row, with no
                # heading line between them, qualifies that row.
                qualified = f"{last_body_label} {label}"
            else:
                last_body_label = label
            rows.append(Row(image, table_no, offset, cells, variants, spans[offset], qualified,
                            tuple(words(h) for h in headings)))
            preceding = []
        else:
            if not body_started and any(cells):
                top.append({"row": offset, "cells": cells,
                            "spans": [[col, width] for col, (_, width) in sorted(spans[offset].items())],
                            "vertical_links": vertical_header_links(offset, tags, grid, spans)})
            if label:
                preceding.append(label)
                headings.append(label)
                last_body_label = None
            else:
                preceding = []
    return rows, {
        "index": table_no, "rows": num_rows, "columns": num_cols,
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
        except Exception as exc:  # one malformed table must not cost the unit its other tables
            diagnostics["issues"].append(f"table {i}: {type(exc).__name__}: {exc}")
            continue
        diagnostics["tables"].append(info)
        rows.extend(parsed)
    if not diagnostics["tables"]:
        diagnostics["issues"].append("no parseable OTSL table")
    return rows, diagnostics


# ---------------------------------------------------------------- row matching

class Matcher:
    """Score requested rows against decoded rows.

    A pair scores the better of two kinds of evidence, both by similarity
    against the 0.72 threshold:

    * the full requested label, or its part after the last colon, against the
      decoded label alone or joined to the one or two lines printed directly
      above it (``label``). A wholly parenthesized decoded label joined to the
      body row it qualifies counts only when equal to the requested label;
    * the last segment of a path label ("A / B" or "A: B") against the decoded
      label, with every earlier segment found, in order, among the label-only
      lines printed anywhere above the row in its table (``heading path``).

    In ``strict`` mode (passes after the first) a pair counts only if the full
    requested label equals a decoded label form, or by heading path.
    """

    def __init__(self, targets, candidates):
        self.targets = targets
        self.candidates = candidates
        self.cache = {}
        self.strict = False
        self.full = [words(row["label"]) for row in targets]
        self.target_words = [
            {words(row["label"]), words(row["label"].rsplit(":", 1)[-1])} for row in targets
        ]
        self.segments = [
            [words(s) for s in PATH_SEPARATOR.split(row["label"]) if words(s)] for row in targets
        ]
        self.variants = [set(map(words, c.variants)) for c in candidates]
        self.qualified = [words(c.qualified) if c.qualified else None for c in candidates]

    def pair(self, i, j):
        key = (i, j)
        if key not in self.cache:
            self.cache[key] = self._pair(i, j)
        score, evidence = self.cache[key]
        if self.strict and evidence != "heading path" and not (
                self.full[i] in self.variants[j] or self.full[i] == self.qualified[j]):
            return 0.0, evidence
        return score, evidence

    def _pair(self, i, j):
        best = (max(similarity(a, b) for a in self.target_words[i] for b in self.variants[j]), "label")
        if self.qualified[j] is not None and self.qualified[j] in self.target_words[i]:
            best = (1.0, "label")
        segments = self.segments[i]
        if len(segments) < 2:
            return best
        bare = words(self.candidates[j].cells[0])
        leaf = 1.0 if segments[-1] == self.qualified[j] else similarity(segments[-1], bare)
        if leaf >= MIN_SIMILARITY and self._under(segments[:-1], self.candidates[j].headings):
            return max(best, (leaf + PATH_BONUS, "heading path"))
        return best

    @staticmethod
    def _under(prefix, headings):
        k = 0
        for heading in headings:
            if k < len(prefix) and similarity(prefix[k], heading) >= MIN_SIMILARITY:
                k += 1
        return k == len(prefix)


def align(matcher, rows, cands):
    """Monotone partial assignment of ``rows`` to ``cands`` (index lists, in order).

    Below-threshold pairs cannot match. On a tie keep the earliest eligible
    observed row.
    """
    sizes = len(rows), len(cands)
    scores = [[0.0] * (sizes[1] + 1) for _ in range(sizes[0] + 1)]
    steps = {}
    for i in range(1, sizes[0] + 1):
        for j in range(1, sizes[1] + 1):
            pair, _ = matcher.pair(rows[i-1], cands[j-1])
            score, step = scores[i][j-1], "skip_source"
            if scores[i-1][j] > score:
                score, step = scores[i-1][j], "skip_target"
            if pair >= MIN_SIMILARITY and scores[i-1][j-1] + pair > score:
                score, step = scores[i-1][j-1] + pair, "match"
            scores[i][j], steps[i, j] = score, step
    matches = {}
    i, j = sizes
    while i and j:
        step = steps[i, j]
        if step == "match":
            matches[rows[i-1]] = cands[j-1]
            i, j = i-1, j-1
        elif step == "skip_source":
            j -= 1
        else:
            i -= 1
    return matches


def unambiguous(matcher, matches, rows, cands):
    """Drop matches that another decoded row (or another requested row) could equally take.

    For a matched pair, the window is the stretch between the neighbouring
    matches. If an unused decoded row in that window scores at least as well for
    the requested row, or an unmatched requested row in its window scores at
    least as well for the decoded row, the order gives no way to choose.
    """
    ambiguous = []
    matches = dict(matches)
    while True:
        order = sorted(matches)
        row_pos = {r: k for k, r in enumerate(rows)}
        cand_pos = {c: k for k, c in enumerate(cands)}
        dropped = None
        for k, i in enumerate(order):
            j = matches[i]
            score, _ = matcher.pair(i, j)
            lo_c = cand_pos[matches[order[k-1]]] + 1 if k else 0
            hi_c = cand_pos[matches[order[k+1]]] if k + 1 < len(order) else len(cands)
            lo_r = row_pos[order[k-1]] + 1 if k else 0
            hi_r = row_pos[order[k+1]] if k + 1 < len(order) else len(rows)
            rivals = [cands[p] for p in range(lo_c, hi_c)
                      if cands[p] != j and matcher.pair(i, cands[p])[0] >= score - TIE]
            claimants = [rows[p] for p in range(lo_r, hi_r)
                         if rows[p] != i and matcher.pair(rows[p], j)[0] >= score - TIE]
            if rivals or claimants:
                dropped = (i, j, rivals, claimants)
                break
        if dropped is None:
            return matches, ambiguous
        i, j, rivals, claimants = dropped
        del matches[i]
        ambiguous.append((i, j, rivals, claimants))


def match_rows(targets, candidates):
    """Match in order, then again among the rows left over, until nothing new matches.

    Each further pass lets a block of requested rows that the unit lists in a
    different order from the printed rows (for example a continued section
    listed first) still match, in order within the block. Out of printed
    order the surrounding rows no longer vouch for a match, so later passes
    accept only an exact label or a heading path. A requested row found
    ambiguous in one pass takes no part in later passes.
    """
    matcher = Matcher(targets, candidates)
    matched, passes, ambiguous = {}, {}, []
    rows = list(range(len(targets)))
    cands = list(range(len(candidates)))
    number = 1
    while rows and cands:
        matcher.strict = number > 1
        found, unclear = unambiguous(matcher, align(matcher, rows, cands), rows, cands)
        ambiguous += unclear
        if not found:
            break
        matched.update(found)
        passes.update({i: "printed order" if number == 1 else f"pass {number} over leftover rows" for i in found})
        # An ambiguous requested row, and every requested row that tied with it
        # for the same decoded row, stays out of later passes.
        blocked = set(found) | {i for i, *_ in unclear} | {r for *_, claimants in unclear for r in claimants}
        used = set(found.values())
        rows = [i for i in rows if i not in blocked]
        cands = [j for j in cands if j not in used]
        number += 1
    matcher.strict = False
    return matched, passes, ambiguous, matcher


# ---------------------------------------------------------------- columns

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


def column_headings(table):
    """Per physical slot, every decoded header text covering it (top to bottom).

    A header cell that spans every data column (a title or a unit note) says
    nothing about any one column and is ignored, as is the label stub and a
    cell whose text is itself OTSL markup that leaked into the output. The last
    text of a slot is its lowest heading.
    """
    width = table["columns"]
    texts = [[] for _ in range(width)]
    for row in table["leading_header_rows"]:
        for col, span in row["spans"]:
            text = row["cells"][col]
            covered = range(col, min(col + span, width))
            if col == 0 or not text or MARKUP.fullmatch(text) or (width > 2 and len(covered) >= width - 1):
                continue
            for slot in covered:
                texts[slot].append(text)
    return texts


def tokens(text):
    return words(text).split()


def same_word(short, full):
    """Equal words, or a word of three or more letters that abbreviates the other."""
    return short == full or (len(short) >= 3 and full.startswith(short))


def share_word(first, second):
    """True when some word of one set is the same word as some word of the other,
    either way round (so "Oct." and "October" count as one word)."""
    return any(same_word(a, b) or same_word(b, a) for a in first for b in second)


def confirms(label, sub_heading):
    """True when the requested label accounts for every word of a decoded sub-heading.

    A heading word is accounted for by an equal label word, or by a label word
    it abbreviates: a heading word of three or more letters that begins it.
    """
    heading = tokens(sub_heading)
    if not heading:
        return False
    spare = Counter(tokens(label))
    for word in heading:
        match = next((w for w in spare if spare[w] and same_word(word, w)), None)
        if match is None:
            return False
        spare[match] -= 1
    return True


def column_block(labels, table):
    """Locate the requested columns as one contiguous run of decoded slots.

    A run fits when every requested column's label confirms the lowest decoded
    header over its slot (all the sub-heading's words appear in the label).

    When the run at slots 1..n does not fit, a later run is kept only if its
    sub-headings share no word with the sub-headings over slots 1..n: a
    damaged header (a sub-heading cell dropped or merged) shifts the same
    words sideways, and that must not move the figures.

    One fitting run is taken. Several fitting runs are told apart by the group
    headings printed above the sub-headings: the run in which the most
    requested labels confirm a group heading over their slot is taken if no
    other run ties with it and at least one label does; otherwise no run is
    taken.

    When no run is taken, the headings contradict physical order if (a) each
    of slots 1..n carries a sub-heading and these share no word with any
    requested label (a word and its abbreviation count as one word, as in
    ``confirms``), and (b) some requested label confirms a header text over
    a slot after n, so the requested columns are printed further right. This
    is recorded so that rows which are not complete can be left empty.
    """
    texts = column_headings(table)
    lowest = [t[-1] if t else "" for t in texts]
    n, slots = len(labels), table["columns"] - 1
    fits = [k + 1 for k in range(0, slots - n + 1)
            if all(confirms(label, lowest[k + 1 + r]) for r, label in enumerate(labels))]
    record = {"fitting_runs_first_slot": fits}
    leading = lowest[1:n + 1]
    leading_words = {w for sub in leading for w in tokens(sub)}
    if 1 not in fits:
        kept = [k for k in fits
                if not share_word(leading_words, {w for sub in lowest[k:k + n] for w in tokens(sub)})]
        if kept != fits:
            record["runs_sharing_words_with_slots_1_to_n"] = [k for k in fits if k not in kept]
            if not kept:
                record["reason"] = "every fitting run shares a word with the sub-headings over slots 1..n"
        fits = kept
    if len(fits) > 1:
        support = {k: sum(any(confirms(label, group) for group in texts[k + r][:-1])
                          for r, label in enumerate(labels)) for k in fits}
        record["group_heading_support"] = {str(k): s for k, s in support.items()}
        best = max(support.values())
        winners = [k for k, s in support.items() if s == best]
        fits = winners if best > 0 and len(winners) == 1 else []
        if not fits:
            record["reason"] = "several runs fit and their group headings do not single one out"
    if len(fits) == 1:
        first = fits[0]
        return {"first_slot": first, "slots": list(range(first, first + n))}, record
    label_words = {w for label in labels for w in tokens(label)}
    unconfirmed = len(leading) == n and all(leading) and not share_word(leading_words, label_words)
    further = any(confirms(label, text) for label in labels
                  for slot_texts in texts[n + 1:] for text in slot_texts)
    record.setdefault("reason", "no run of decoded sub-headings fits the requested labels")
    return None, {**record, "headings_contradict_physical_order": unconfirmed and further}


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
        tokens_ = text.split()
        width = row.spans.get(slot, (1, 1))[1]
        if 1 < len(tokens_) <= width and all(NUMBER.fullmatch(token) for token in tokens_):
            claims.extend((slot + k, token) for k, token in enumerate(tokens_))
        else:
            claims.append((slot, text))
    return claims


def place(row, cols, layout, block, contradicted=False):
    """Return emitted (published column index, text) pairs and the rule that placed them."""
    claims = column_claims(row)
    slots = [slot for slot, _ in claims]
    emitted = [(slot, text) for slot, text in claims if text is not None]
    if len(claims) == len(cols):
        # One claim per requested column leaves a single order-preserving
        # assignment, whichever blank columns the model kept or dropped.
        return ([(col, text) for col, (_, text) in zip(cols, claims) if text is not None],
                {"rule": "complete row in published order", "decoded_slots": slots})
    if layout is not None:
        # The decoded header names twelve months and then the two summaries.
        by_slot = {**dict(enumerate(cols[:layout["months"]], 1)), 13: cols[-2], 14: cols[-1]}
        return ([(by_slot.get(slot, max(cols) + slot), text) for slot, text in emitted],
                {"rule": "decoded month headers", "decoded_slots": slots, "requested_columns": len(cols),
                 "unexpected_slots": [slot for slot, _ in emitted if slot not in by_slot]})
    if block is not None:
        # The requested columns are a run of decoded slots; other slots hold
        # printed columns the unit did not request, so their figures are not emitted.
        by_slot = dict(zip(block["slots"], cols))
        return ([(by_slot[slot], text) for slot, text in emitted if slot in by_slot],
                {"rule": "decoded column headings", "decoded_slots": slots, "requested_columns": len(cols),
                 "unrequested_slots": [slot for slot, _ in emitted if slot not in by_slot]})
    if contradicted:
        # The decoded sub-headings over the leading slots name other columns
        # and no run fits: physical order would be a guess, so the row is left empty.
        return ([], {"rule": "left empty: decoded headings contradict physical order",
                     "decoded_slots": slots, "requested_columns": len(cols)})
    by_slot = dict(enumerate(cols, 1))
    # A number at a slot with no requested column stays visible as an extra.
    return ([(by_slot.get(slot, max(cols) + slot), text) for slot, text in emitted],
            {"rule": "decoded physical order", "decoded_slots": slots, "requested_columns": len(cols),
             "unexpected_slots": [slot for slot, _ in emitted if slot not in by_slot]})


def adapt(input_path, raw_dir, output_dir):
    spec = json.loads(input_path.read_bytes())
    cols = [c["index"] for c in spec["columns"]]
    labels = [c["label"] for c in spec["columns"]]
    candidates = []
    pages = []
    layouts, blocks, contradicted = {}, {}, set()
    for image in spec["images"]:
        raw = raw_dir / (Path(image).stem + ".txt")
        try:
            rows, page = read_page(raw, image)
            for table in page["tables"]:
                layout = month_layout(spec, table)
                if layout is not None:
                    table["decoded_month_layout"] = layout
                    layouts[image, table["index"]] = layout
                block, why = column_block(labels, table)
                table["decoded_column_block"] = {**(block or {}), **why}
                if block is not None:
                    blocks[image, table["index"]] = block
                elif why.get("headings_contradict_physical_order"):
                    contradicted.add((image, table["index"]))
                if table["columns"] != 1 + len(cols):
                    page["issues"].append(
                        f"table {table['index']}: {table['columns']} physical columns, "
                        f"published grid has {len(cols) + 1} including label stub"
                    )
                if not table["leading_header_rows"]:
                    page["issues"].append(f"table {table['index']}: no leading header row decoded")
        except Exception as exc:  # a broken image must not cost the other images their rows
            rows, page = [], {"image": image, "raw_file": raw.name, "tables": [],
                              "issues": [f"image discarded: {type(exc).__name__}: {exc}"]}
        candidates.extend(rows)
        pages.append(page)
    matched, passes, ambiguous, matcher = match_rows(spec["rows"], candidates)
    entries, placements = [], []
    for i, target in enumerate(spec["rows"]):
        if i not in matched:
            continue
        j = matched[i]
        score, evidence = matcher.pair(i, j)
        source = candidates[j]
        key = (source.image, source.table)
        mapped, detail = place(source, cols, layouts.get(key), blocks.get(key), key in contradicted)
        placements.append({
            "row_index": target["index"], "label": target["label"], **source.location(),
            "model_label": source.cells[0], "label_candidates": source.variants,
            "similarity": round(score, 4), "label_evidence": evidence, "row_match": passes[i],
            "column_placement": detail,
        })
        for col, value in mapped:
            entries.append({"row": target["index"], "col": col, "value": value})
    used = set(matched.values())
    # If nonempty OTSL data could be parsed, a failure to align any label is
    # a valid empty prediction; a total parse failure is a structural failure.
    prediction = entries if any(p["tables"] for p in pages) else None
    rel = Path(spec["table_id"] + ".json")
    save(output_dir / "predictions" / rel, prediction)
    save(output_dir / "alignment" / rel, {
        "table_id": spec["table_id"], "adapter_revision": ADAPTER_REVISION,
        "input_sha256": sha(input_path), "adapter_sha256": sha(Path(__file__)), "docling_core": DOCLING_CORE,
        "threshold": MIN_SIMILARITY, "column_mapping": "see column_placement for each matched row",
        "pages": pages, "requested_rows": len(spec["rows"]), "matched_rows": len(matched),
        "placements": placements,
        "ambiguous_rows": [{
            "row_index": spec["rows"][i]["index"], "label": spec["rows"][i]["label"],
            "reason": "another decoded row or requested row fits as well in the same stretch",
            "best_candidate": {**candidates[j].location(), "label": candidates[j].cells[0]},
            "equal_candidates": [{**candidates[c].location(), "label": candidates[c].cells[0]} for c in rivals],
            "equal_requested_rows": [spec["rows"][r]["index"] for r in claimants],
        } for i, j, rivals, claimants in ambiguous],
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
