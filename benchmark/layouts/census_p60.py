"""Census P60 appendix tables (Income in the United States: 2023, Tables A-1 to A-7 and B-1 to
B-5). Rows are located by their numbers on the run of pages, around the cited page, whose first
printed line is the unit's "Table <n>." title (continuation pages repeat it), so a row printed in
two tables (B-1 and B-2 share the post-tax figures) is read only in its own table; a row with
several candidates there keeps the one whose printed text starts with its label, else the unit
stops. A row with no candidate whose zero cells the page prints as "Z" (rounds to zero) is placed
by its label and its other values between its located neighbours. Each page keeps the full table
width and up to three parts: the title block and column headers (everything above the first body
line back at the title's margin); the nearest run of text lines (lines ending before the middle of
the first requested row: a section heading such as "WHITE ALONE", or a wrapped label) above the
first requested row; and the run from those text lines through the last requested row. Parts that
touch form one band. Cuts fall midway between printed lines and also respect the page's words, so
footnotes, small print and "Footnotes provided at end of table." stay out. Sideways pages (every
line read bottom to top) are cut into vertical strips by the same rule and each strip is turned
90 degrees clockwise. One band is "section", two "header_and_section", three
"header_heading_and_rows"."""

from __future__ import annotations

import re

from benchmark.core import Bands, UnresolvedRows, label_tail, locate_value_rows, normalize_label


FREE_BOXES = True
TABLE_IDS = re.compile(r"^census-p60/[A-Za-z0-9._-]+$")
TABLE_NUMBER = re.compile(r"^Table ([A-Z]-\d+[a-z]?)\.\s")
MARGIN = 1.0  # points; indented header lines start at least 8 pt right of the title margin
ROUNDS_TO_ZERO = "Z"


def handles(table_id: str) -> bool:
    return bool(TABLE_IDS.match(table_id))


# --------------------------------------------------------------------------
# row location
# --------------------------------------------------------------------------


def table_title(ctx) -> str:
    """The printed first line of every page of the unit's table, e.g. "Table B-1."."""
    match = TABLE_NUMBER.match(ctx.source["table"])
    if not match:
        raise UnresolvedRows(f"{ctx.table_id}: no table number in {ctx.source['table']!r}")
    return f"Table {match.group(1)}."


def table_pages(ctx) -> list[int]:
    """The cited page and its neighbours, as long as their first printed line is the table title."""
    title = table_title(ctx)

    def titled(n):
        return 1 <= n <= len(ctx.pages) and bool(ctx.lines(n)) and ctx.lines(n)[0].text == title

    if not titled(ctx.unit.page):
        raise UnresolvedRows(f"{ctx.table_id}: cited page {ctx.unit.page} is not titled {title!r}")
    first = last = ctx.unit.page
    while titled(first - 1):
        first -= 1
    while titled(last + 1):
        last += 1
    return list(range(first, last + 1))


def _starts_with_label(line, label: str) -> bool:
    text, wanted = normalize_label(line.text), normalize_label(label_tail(label))
    return text == wanted or (text.startswith(wanted) and not text[len(wanted)].isalnum())


def resolve(label: str, lines: list) -> list:
    """Keep the one candidate line whose printed text starts with the label; raise otherwise."""
    if len(lines) == 1:
        return lines
    hits = [line for line in lines if _starts_with_label(line, label)]
    if len(hits) != 1:
        raise UnresolvedRows(f"{label!r}: {len(lines)} candidate lines, {len(hits)} with its printed label")
    return hits


def printed_values(line) -> list[str]:
    """The numbers and "Z" marks of a line in reading order, as sourcecheck reads the numbers."""
    marks = [t for t in line.tokens if t.kind == "num" or (t.kind == "word" and t.text == ROUNDS_TO_ZERO)]
    return [t.text for t in sorted(marks, key=lambda t: (t.x0, t.kind != "num"))]


def shows_cells(line, cells) -> bool:
    """The row's cell values are printed side by side, each zero either as 0 or as Z."""
    values = [cell["value"] for cell in cells]
    printed = printed_values(line)
    for start in range(len(printed) - len(values) + 1):
        window = printed[start:start + len(values)]
        if all(p == v or (v == "0" and p == ROUNDS_TO_ZERO) for p, v in zip(window, values)):
            return True
    return False


def locate_rounded_zero(ctx, row: int, found: dict, window: list) -> list:
    """Place a row whose zero cells are printed as Z: its label and values, between its neighbours."""
    order = list(ctx.unit.labels)
    position = order.index(row)
    before = [max(line.key for line in found[r]) for r in order[:position] if r in found]
    after = [min(line.key for line in found[r]) for r in order[position + 1:] if r in found]
    low = before[-1] if before else None
    high = after[0] if after else None
    candidates = [line for line in window
                  if (low is None or line.key > low) and (high is None or line.key < high)]
    label = ctx.unit.labels[row]
    hits = [line for line in candidates
            if _starts_with_label(line, label) and shows_cells(line, ctx.unit.rows[row])]
    if len(hits) != 1:
        raise UnresolvedRows(f"{ctx.table_id} r{row}: {len(hits)} lines print {label_tail(label)!r} "
                             "with its values (zeros as Z) between its neighbours")
    return hits


def locate(ctx):
    """Rows by value on the table's own pages, one printed line each, in declared order per page."""
    unit = ctx.unit
    for row in ctx.rows:
        if not unit.rows.get(row["index"]):
            raise UnresolvedRows(f"{ctx.table_id} r{row['index']} has no numeric cell; this layout locates rows by value")
    pages = [ctx.lines(n) for n in table_pages(ctx)]
    try:
        found = locate_value_rows(unit, pages)
    except UnresolvedRows:
        zeros = [r for r in unit.labels if any(cell["value"] == "0" for cell in unit.rows[r])]
        if not zeros:
            raise
        found = locate_value_rows(unit, pages, rows=[r for r in unit.labels if r not in zeros])
        window = [line for page in pages for line in page]
        for row in zeros:
            found[row] = locate_rounded_zero(ctx, row, found, window)
    problems, lines, used = [], {}, {}
    for row in unit.labels:
        try:
            (line,) = resolve(unit.labels[row], found[row])
        except UnresolvedRows as error:
            problems.append(f"r{row} {error}")
            continue
        if line.key in used:
            problems.append(f"r{row} shares its printed line with r{used[line.key]}")
            continue
        used[line.key] = row
        lines[row] = line
    if problems:
        raise UnresolvedRows(f"{ctx.table_id}: " + "; ".join(problems))
    # Declared order may differ from printed order (A-6 lists "Female-to-male earnings ratio" last).
    located = {}
    for row in unit.labels:
        located.setdefault(lines[row].page, {})[row] = [lines[row]]
    return dict(sorted(located.items()))


# --------------------------------------------------------------------------
# bands
# --------------------------------------------------------------------------


class Frame:
    """Reading-frame coordinates of one page: upright, or sideways and read bottom to top.

    `start`/`end` bound a line along its reading direction; `low`/`high` bound it across
    the reading direction, in the order the lines are read (top to bottom, or left to right).
    """

    def __init__(self, lines, width: float, height: float):
        turned = {line.rotated for line in lines}
        if len(turned) != 1:
            raise ValueError("a page mixes upright and sideways lines")
        self.rotated = turned.pop()
        self.width, self.height = width, height
        if self.rotated and not all(_reads_upward(line, height) for line in lines):
            raise ValueError("a sideways line reads top to bottom; only bottom-to-top pages are supported")

    def start(self, line) -> float:
        return self.height - line.box[3] if self.rotated else line.box[0]

    def end(self, line) -> float:
        return self.height - line.box[1] if self.rotated else line.box[2]

    def low(self, line) -> float:
        return line.box[0] if self.rotated else line.box[1]

    def high(self, line) -> float:
        return line.box[2] if self.rotated else line.box[3]

    def word_low(self, word) -> float:
        return word.x0 if self.rotated else word.top

    def word_high(self, word) -> float:
        return word.x1 if self.rotated else word.bottom

    def own_words(self, words) -> list:
        """Words printed in the page's reading direction (not a running footer printed across it)."""
        return [word for word in words if word.upright != self.rotated]

    @property
    def extent(self) -> float:
        return self.width if self.rotated else self.height

    def box(self, a: float, b: float) -> list:
        return [a, 0, b, self.height] if self.rotated else [0, a, self.width, b]


def _reads_upward(line, height: float) -> bool:
    """A sideways line read bottom to top: its first glyph sits at the bottom of its box."""
    first = min(token.x0 for token in line.tokens)
    return abs(first - (height - line.box[3])) < MARGIN


def body_start(lines, frame: Frame) -> int:
    """Index of the first body line: back at the title's margin after the indented column headers."""
    margin = frame.start(lines[0]) + MARGIN
    header = next((i for i, line in enumerate(lines) if frame.start(line) > margin), None)
    body = next((i for i in range(header + 1, len(lines)) if frame.start(lines[i]) <= margin), None) \
        if header is not None else None
    if body is None:
        raise ValueError("cannot find the column headers and the first body line")
    return body


def cut(lines, frame: Frame, index: int, words=(), keep: str = "before") -> float:
    """Midway between what is printed before line `index` and what is printed from it on.

    `words` are the page's words in its reading direction; they count too, so that small print
    the line reader drops (footnote blocks set below body size) is not kept. A word in the gap
    between the two lines goes to the side that is not kept (`keep` is "before" or "after").
    """
    if index <= 0:
        return 0
    if index >= len(lines):
        return frame.extent
    before = max(frame.high(line) for line in lines[:index])
    after = min(frame.low(line) for line in lines[index:])
    if before > after:
        raise ValueError(f"printed lines overlap at the cut above {lines[index].text[:40]!r}")
    low_side, high_side = before, after
    for word in words:
        low, high = frame.word_low(word), frame.word_high(word)
        centre = (low + high) / 2
        if centre <= low_side or (centre < high_side and keep == "after"):
            before = max(before, high)
        else:
            after = min(after, low)
    if before > after:
        raise ValueError(f"printed words overlap at the cut above {lines[index].text[:40]!r}")
    return (before + after) / 2


def heading_runs(lines, frame: Frame, body: int, first: int) -> list:
    """Text lines directly above the first row, or else the nearest run of them above it.

    A text line (a heading, a wrapped label such as "Total, aged 25 and", a heading with a
    footnote mark) ends before the middle of the first requested row; table rows run across it.
    """
    row = lines[first]
    middle = (frame.start(row) + frame.end(row)) / 2

    def text(i):
        return frame.end(lines[i]) < middle

    start = first
    while start - 1 >= body and text(start - 1):
        start -= 1
    if start < first:
        return [[start, first - 1]]
    end = first - 1
    while end >= body and not text(end):
        end -= 1
    if end < body:
        return []
    begin = end
    while begin - 1 >= body and text(begin - 1):
        begin -= 1
    return [[begin, end]]


def kept_runs(lines, frame: Frame, body: int, rows: list) -> list:
    """Index runs [first, last] to keep: header, headings, requested rows (merged when touching)."""
    first, last = min(rows), max(rows)
    if first < body:
        raise ValueError("a requested row lies in the column header")
    headings = heading_runs(lines, frame, body, first)
    rows_from = headings[0][0] if headings and headings[0][1] == first - 1 else first
    runs = [[0, body - 1]] + [run for run in headings if run[0] != rows_from] + [[rows_from, last]]
    merged = []
    for run in runs:
        if merged and run[0] <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], run[1])
        else:
            merged.append(list(run))
    return merged


MODES = {1: "section", 2: "header_and_section", 3: "header_heading_and_rows"}


def bands(ctx, page, width, height):
    lines = ctx.lines(page)
    frame = Frame(lines, width, height)
    position = {line.key: i for i, line in enumerate(lines)}
    rows = [position[line.key] for options in ctx.located[page].values() for line in options]
    runs = kept_runs(lines, frame, body_start(lines, frame), rows)
    words = frame.own_words(ctx.words(page))
    boxes = [frame.box(cut(lines, frame, first, words, "after"), cut(lines, frame, last + 1, words, "before"))
             for first, last in runs]
    return Bands(MODES[len(boxes)], None, boxes)


def rotation(ctx, page) -> int:
    """Turn the strips of a sideways page a quarter clockwise (bands() has checked that its
    lines read bottom to top), so they read left to right."""
    lines = ctx.lines(page)
    return 90 if lines and lines[0].rotated else 0
