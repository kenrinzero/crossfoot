"""OMB Budget Appendix account schedules (FY2027 Legislative Branch, two-column pages).

Rows are located inside the unit's own schedule blocks. A block opens at a schedule header
line "Identification code <code> 2025 actual 2026 est. 2027 est." carrying the unit's account
identification code (source.table) and runs in reading order (left column, right column, page
by page) to the next schedule header of any account, so it follows a schedule across a column
or page break whether or not the header is repeated there. A unit whose source.table is not a
code takes the one account code, among headers on its cited page and the next, whose blocks
hold every requested row; the General Fund Receipt Accounts table uses its code-less
"2025 actual 2026 est. 2027 est." header. A row matches a block line that starts with the
row's line code (or its printed label when it has none) and prints exactly the row's values
in the three year columns, blanks where the unit has no cell; a label wrapped onto a second
line is matched with the value line below it. Rows are assigned in declared order to
increasing printed lines; a repeated line code is settled by that order, then by the printed
label, and the unit stops unless exactly one assignment remains.

Region: for each page column holding requested rows, that half page only. Each schedule piece
runs from the account title (when printed directly above), the schedule title and the
identification-code header, or from the column's first body line when the schedule resumes
there without a header, down to the last requested row of the piece. Pieces that touch are
one box; pieces of one page are stacked in reading order."""

from __future__ import annotations

import re
from collections import Counter

from benchmark.core import Bands, UnresolvedRows, normalize_label
from tools.sourcecheck import Line, spellings


FREE_BOXES = True

TABLE_IDS = re.compile(r"^omb/[A-Za-z0-9._-]+$")
CODE = re.compile(r"\d{3}-\d{4}-\d-\d-\d{3}")
HEADER = re.compile(r"^(?:Identification code (?P<code>\S+) )?2025 actual 2026 est\. 2027 est\.$")
LINE_CODE = re.compile(r"^(?:\d{4}|\d\d\.\d|\d{3}-\d{6})$")
WORD_HEADER = re.compile(r"^Identification\s*code\s*(\d{3})\D(\d{4})\D(\d)\D(\d)\D(\d{3})\s*2025\s*actual")
SCHEDULE_TITLE = re.compile(
    r"^(?:Program and Financing|Object Classification|Employment Summary|Special and Trust Fund Receipts"
    r"|\(in millions of dollars\))")
GENERAL_FUND = "general-fund-receipt-accounts"
YEARS = 3  # 2025 actual, 2026 est., 2027 est.
RUNNING_HEAD = 50.0  # points: page running heads end above this
TITLE_GAP = 12.0  # points: an account title printed directly above its schedule title
WRAP = 2  # continuation lines a wrapped row label may take
GUTTER = 6.0  # points kept left of a column's text margin
PAD = 4.0  # points: most whitespace kept above and below a piece


def handles(table_id: str) -> bool:
    return bool(TABLE_IDS.match(table_id))


# --------------------------------------------------------------------------
# reading order and schedule blocks
# --------------------------------------------------------------------------


def page_lines(ctx, page: int) -> list:
    """The page's printed lines in reading order, plus any schedule header line the line
    reader dropped.

    The line reader drops glyphs much smaller than the page's usual digit size as
    superscripts. On a page set mostly in larger legal text (PDF page 24) that removes the
    6-point "Identification code ... 2025 actual 2026 est. 2027 est." headers, so they are
    restored here from the page's words (ctx.words), in page coordinates and in the column
    the line reader would give them.
    """
    lines = sorted(ctx.lines(page), key=lambda l: l.key)
    words = ctx.words(page)
    if not any(w.text.startswith("Identification") for w in words):
        return lines
    left = [l.box[2] for l in lines if l.column == 0 and not l.wide]
    right = [l.box[0] for l in lines if l.column == 1]
    middle = (max(left) + min(right)) / 2 if left and right else None
    restored = []
    for word in words:
        if not word.text.startswith("Identification") or not word.upright:
            continue
        column = 1 if middle is not None and word.x0 >= middle else 0
        if any(l.column == column and abs(l.box[1] - word.top) < 2 and HEADER.match(l.text) for l in lines):
            continue
        same = sorted((w for w in words if abs(w.top - word.top) < 1 and w.upright
                       and (middle is None or (w.x0 >= middle) == (column == 1))), key=lambda w: w.x0)
        match = WORD_HEADER.match(" ".join(w.text for w in same))
        if not match:
            continue
        text = f"Identification code {'-'.join(match.groups())} 2025 actual 2026 est. 2027 est."
        box = (min(w.x0 for w in same), min(w.top for w in same), max(w.x1 for w in same), max(w.bottom for w in same))
        line = Line(page, box[1], text, Counter(), [], box)
        line.column = column
        restored.append(line)
    return sorted(lines + restored, key=lambda l: l.key)


def stream(ctx) -> list:
    """Every printed line of the document in reading order: page, column, position."""
    return [line for page in range(1, len(ctx.pages) + 1) for line in page_lines(ctx, page)]


def headers(lines) -> list[tuple[int, str | None]]:
    """(index, code) of every schedule header line; code is None for the code-less header."""
    out = []
    for i, line in enumerate(lines):
        match = HEADER.match(line.text)
        if match:
            out.append((i, match.group("code")))
    return out


def segments(lines, code) -> list[tuple[int, int]]:
    """[start, end) index ranges of the blocks opened by a header with this code."""
    found = headers(lines)
    out = []
    for n, (i, c) in enumerate(found):
        if c == code:
            out.append((i, found[n + 1][0] if n + 1 < len(found) else len(lines)))
    return out


# --------------------------------------------------------------------------
# row matching
# --------------------------------------------------------------------------


def slots(line):
    """The last three numeric or blank entries of a line (its year columns), or None."""
    entries = sorted((t for t in line.tokens if t.kind in ("num", "blank")), key=lambda t: (t.x0, t.x1))
    if len(entries) < YEARS + 1:  # the line code or a dot leader comes first
        return None
    return entries[-YEARS:]


def values_match(cells, line) -> bool:
    found = slots(line)
    if found is None:
        return False
    by_col = {cell["col"]: cell["value"] for cell in cells}
    for col, token in enumerate(found, start=1):
        value = by_col.get(col)
        if value is None:
            if token.kind != "blank":
                return False
        elif token.kind != "num" or token.text not in spellings(value):
            return False
    return True


def label_parts(label: str) -> tuple[str | None, str]:
    first, _, rest = label.partition(" ")
    if LINE_CODE.match(first):
        return first, rest
    return None, label


def printed_label(text: str) -> str:
    """A line's label text: up to its dot leader."""
    return normalize_label(re.split(r"\s*\.{2,}", text, maxsplit=1)[0])


def starts_row(line, code, label) -> bool:
    if code is not None:
        return line.text.startswith(code + " ")
    wanted = normalize_label(label)
    return bool(wanted) and printed_label(line.text).startswith(wanted[: max(12, len(wanted) // 2)])


def candidates(lines, blocks, code, label, cells) -> list[list[int]]:
    """Index lists of every printed place of one row inside the blocks."""
    out = []
    for start, end in blocks:
        for i in range(start + 1, end):
            line = lines[i]
            if not starts_row(line, code, label):
                continue
            if values_match(cells, line):
                out.append([i])
                continue
            # a wrapped label: value-less lines, the values on the last one
            k = i
            while slots(lines[k]) is None and k + 1 < min(end, i + 1 + WRAP):
                after = lines[k + 1]
                if LINE_CODE.match(after.text.split(" ", 1)[0]) or after.column != line.column:
                    break
                k += 1
                if values_match(cells, after):
                    out.append(list(range(i, k + 1)))
                    break
    return out


def label_fits(lines, option, label) -> bool:
    wanted = normalize_label(label)
    printed = printed_label(" ".join(lines[i].text for i in option))
    return printed.startswith(wanted) or wanted.startswith(printed)


def assignments(options: list[list[list[int]]], limit: int = 2) -> list[list[int]]:
    """Choices (one option index per row) whose printed lines strictly increase; at most limit."""
    found = []

    def walk(row, after, chosen):
        if len(found) >= limit:
            return
        if row == len(options):
            found.append(list(chosen))
            return
        for k, option in enumerate(options[row]):
            if option[0] > after:
                chosen.append(k)
                walk(row + 1, option[-1], chosen)
                chosen.pop()

    walk(0, -1, [])
    return found


def resolve_rows(ctx, lines, blocks):
    """(placements {row: [line indices]}, evidence) or raise UnresolvedRows."""
    rows = ctx.rows
    options = []
    for row in rows:
        code, label = label_parts(row["label"])
        cells = ctx.unit.rows.get(row["index"], [])
        options.append(candidates(lines, blocks, code, label, cells))
    missing = [row["index"] for row, found in zip(rows, options) if not found]
    if missing:
        raise UnresolvedRows(f"{ctx.table_id}: rows {missing} have no printed line in the unit's blocks")
    if all(len(found) == 1 for found in options):
        # every row has one printed place in its blocks: no order is needed (a unit may
        # declare a schedule printed earlier after a later one, as open-world-trust-fund does)
        chosen, evidence = [[0] * len(options)], "block"
    else:
        chosen, evidence = assignments(options), "order"
    if len(chosen) > 1:
        options = [[o for o in found if label_fits(lines, o, row["label"])] or found
                   if len(found) > 1 else found for row, found in zip(rows, options)]
        chosen = assignments(options)
        evidence = "label"
    if len(chosen) != 1:
        what = "no" if not chosen else "several"
        raise UnresolvedRows(f"{ctx.table_id}: {what} assignment of rows to printed lines in reading order")
    placements = {row["index"]: found[k] for row, found, k in zip(rows, options, chosen[0])}
    used = [i for idx in placements.values() for i in idx]
    if len(used) != len(set(used)):
        raise UnresolvedRows(f"{ctx.table_id}: two rows share a printed line")
    return placements, evidence


def unit_code(ctx, lines):
    """(code, blocks, placements, evidence) for the unit."""
    table = ctx.source["table"]
    if CODE.fullmatch(table):
        blocks = segments(lines, table)
        if not blocks:
            raise UnresolvedRows(f"{ctx.table_id}: no schedule header prints {table}")
        return (table, blocks) + resolve_rows(ctx, lines, blocks)
    if table == GENERAL_FUND:
        blocks = segments(lines, None)
        return (None, blocks) + resolve_rows(ctx, lines, blocks)
    near = {ctx.unit.page, ctx.unit.page + 1}
    codes = sorted({c for i, c in headers(lines) if c and lines[i].page in near})
    fits = []
    for code in codes:
        blocks = segments(lines, code)
        try:
            fits.append((code, blocks) + resolve_rows(ctx, lines, blocks))
        except UnresolvedRows:
            continue
    if len(fits) != 1:
        raise UnresolvedRows(f"{ctx.table_id}: {len(fits)} account codes near page {ctx.unit.page} hold every row")
    code, blocks, placements, evidence = fits[0]
    return code, blocks, placements, evidence + "+inferred_code"


def analyse(ctx):
    lines = stream(ctx)
    code, blocks, placements, evidence = unit_code(ctx, lines)
    return lines, code, blocks, placements, evidence


def locate(ctx):
    lines, _, _, placements, _ = analyse(ctx)
    located = {}
    for row in ctx.rows:
        found = [lines[i] for i in placements[row["index"]]]
        located.setdefault(found[-1].page, {})[row["index"]] = found
    return dict(sorted(located.items()))


# --------------------------------------------------------------------------
# region
# --------------------------------------------------------------------------


def _uppercase(text: str) -> bool:
    letters = [c for c in text.replace("-Continued", "") if c.isalpha()]
    return len(letters) >= 2 and all(c.isupper() for c in letters)


def piece_start(column_lines, i, header_here):
    """Index in column_lines where a piece starting at column_lines[i] begins."""
    if not header_here:
        first = next(k for k, line in enumerate(column_lines) if line.box[1] >= RUNNING_HEAD)
        return min(first, i)
    k = i
    while k > 0 and SCHEDULE_TITLE.match(column_lines[k - 1].text) and k > i - 2:
        k -= 1
    while (k > 0 and _uppercase(column_lines[k - 1].text) and column_lines[k - 1].box[1] >= RUNNING_HEAD
           and column_lines[k].box[1] - column_lines[k - 1].box[3] <= TITLE_GAP and k < i):
        k -= 1
    return k


def bands(ctx, page, width, height):
    lines, _, blocks, placements, _ = analyse(ctx)
    middle = width / 2
    wanted = {row: idx for row, idx in placements.items() if row in ctx.located[page]}
    # Each half page keeps the same width from GUTTER left of its text margin, so the
    # stacked pieces of both columns line up: the left one ends at the page centre.
    on_page = page_lines(ctx, page)
    body = [line for line in on_page if not line.wide]
    column_left = {c: min([l.box[0] for l in body if l.column == c] or [c * middle + GUTTER]) - GUTTER
                   for c in (0, 1)}
    column_left = {0: max(0.0, column_left[0]), 1: max(middle, column_left[1])}
    span = middle - column_left[0]
    boxes = []
    for column in (0, 1):
        column_lines = [l for l in on_page if l.column == column]
        position = {line.key: k for k, line in enumerate(column_lines)}
        pieces = []
        for start, end in blocks:
            here = [i for idx in wanted.values() for i in idx if start <= i < end
                    and lines[i].page == page and lines[i].column == column]
            if not here:
                continue
            header_here = lines[start].page == page and lines[start].column == column
            first_row = position[lines[min(here)].key]
            anchor = position[lines[start].key] if header_here else first_row
            pieces.append([piece_start(column_lines, anchor, header_here), position[lines[max(here)].key]])
        pieces.sort()
        merged = []
        for a, b in pieces:
            if merged and a <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        for a, b in merged:
            first, last = column_lines[a], column_lines[b]
            top = first.box[1] - PAD
            if a > 0:
                top = max(top, (column_lines[a - 1].box[3] + first.box[1]) / 2)
            bottom = last.box[3] + PAD
            if b + 1 < len(column_lines):
                bottom = min(bottom, (last.box[3] + column_lines[b + 1].box[1]) / 2)
            left = column_left[column]
            boxes.append([left, max(0.0, top), min(width, left + span), min(height, bottom)])
    if not boxes:
        raise ValueError(f"{ctx.table_id} p{page}: no requested row on this page")
    mode = "column" if len(boxes) == 1 else "column_pieces"
    return Bands(mode, None, boxes)
