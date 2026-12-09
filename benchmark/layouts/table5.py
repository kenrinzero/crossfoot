"""Table 5 (Outlays of the U.S. Government): each page holding requested rows gives one image,
in page order, built from full-width bands cut at midpoints between printed lines. The first band
is the page top through the column headers. The body is read as an outline by printed indentation
(a value-less line followed by a deeper one is a wrapped label). The rows band runs from the first
to the last requested line on the page; it is split where four or more unrequested lines separate
two requested rows. Every heading that encloses a requested row (the department and any bureau or
program heading, "- Continued" on later pages) is kept, so a far heading becomes its own band.
When the rows continue on the next page, value-less headings left at the foot are kept. Composite
capstones (grand-sum, grand-total-capstone) keep only the header and their requested lines.
Rows are placed by value, then by printed label; a label-only row by its label between its neighbours."""

from __future__ import annotations

import re

from benchmark import core
from benchmark.core import Bands, UnresolvedRows, divider, label_tail


TABLE_IDS = re.compile(r"^treasury-mts/\d{4}-\d{2}-outlays-[a-z0-9-]+$")
COMPOSITES = re.compile(r"^treasury-mts/\d{4}-\d{2}-outlays-grand-(?:sum|total-capstone)$")
INDENT = 1.0  # points: printed indentation steps are about 3.9 points
GAP = 4  # unrequested printed lines between two requested rows that split the rows band


def handles(table_id: str) -> bool:
    return bool(TABLE_IDS.match(table_id))


# --------------------------------------------------------------------------
# printed structure of one page
# --------------------------------------------------------------------------


def _squeeze(text: str) -> str:
    return "".join(text.replace("—", "-").replace("–", "-").casefold().split())


def _split(line):
    """(label words, value entries) of a printed line.

    The entries are the trailing run of numbers and blank markers (dots, (**));
    a number inside the label ("Title 17 Innovative ...") stays in the label.
    """
    entries = {t.x0: t for t in line.tokens if t.kind in ("num", "blank")}
    words = [t for t in line.tokens if t.kind == "word"]
    cut = len(words)
    while cut and words[cut - 1].x0 in entries:
        cut -= 1
    return " ".join(t.text for t in words[:cut]), [entries[t.x0] for t in words[cut:]]


def _entries(line):
    return _split(line)[1]


def _numbers(line) -> bool:
    return any(t.kind == "num" for t in _entries(line))


def _label(line) -> str:
    return _split(line)[0] if line.tokens else line.text


def _frame(lines):
    """(classification index, first body line, end of body) for one Table 5 page.

    The body is the run of lines printed left of the "Classification" header word
    that follows the header block; it ends at the first line printed further right
    (the page number, or the memorandum on the last page).
    """
    marks = [i for i, line in enumerate(lines) if line.text.startswith("Classification")]
    if len(marks) != 1:
        raise ValueError(f"expected one Classification header line, found {len(marks)}")
    k = marks[0]
    edge = lines[k].box[0]
    start = next((i for i in range(k + 1, len(lines)) if lines[i].box[0] < edge), None)
    if start is None:
        raise ValueError("no table body below the column headers")
    end = next((i for i in range(start, len(lines)) if lines[i].box[0] >= edge), len(lines))
    return k, start, end


def _logical(lines, start, end):
    """Printed entries of the body as (first, last) line indices.

    A line with no value or blank-marker entry and no closing colon, followed by a
    more indented line, is the first line of a wrapped label and joins that line.
    """
    entries, i = [], start
    while i < end:
        line = lines[i]
        if (i + 1 < end and not _entries(line) and not core.COLON_HEADING.search(line.text)
                and lines[i + 1].box[0] > line.box[0] + INDENT):
            entries.append((i, i + 1))
            i += 2
        else:
            entries.append((i, i))
            i += 1
    return entries


def _entry_label(lines, entry) -> str:
    first, last = entry
    return " ".join(_label(lines[i]) for i in range(first, last + 1))


def _ancestors(lines, entries, position):
    """Entries that enclose entries[position] by indentation, nearest first."""
    indent = lines[entries[position][0]].box[0]
    found = []
    for entry in reversed(entries[:position]):
        x0 = lines[entry[0]].box[0]
        if x0 < indent - INDENT:
            found.append(entry)
            indent = x0
    return found


# --------------------------------------------------------------------------
# row location
# --------------------------------------------------------------------------


def _page_entries(ctx, page):
    lines = ctx.lines(page)
    _, start, end = _frame(lines)
    return lines, _logical(lines, start, end)


def _entry_of(entries, i):
    return next(entry for entry in entries if entry[0] <= i <= entry[1])


def _matches(label: str, printed: str, parent: str | None) -> bool:
    """The printed label is the declared tail, "Total--" and the tail (a section whose
    figures print only on its total line), or the tail names the enclosing heading as
    "Parent--Label"."""
    tail, printed = _squeeze(label_tail(label)), _squeeze(printed)
    if printed in (tail, "total--" + tail):
        return True
    return parent is not None and tail == _squeeze(core.COLON_HEADING.sub("", parent)) + "--" + printed


def _parent(lines, entries, entry):
    above = _ancestors(lines, entries, entries.index(entry))
    return _entry_label(lines, above[0]) if above else None


def locate(ctx):
    """Numeric rows by value, then by printed label; label-only rows by label and blank markers."""
    unit = ctx.unit
    labels = {row["index"]: row["label"] for row in ctx.rows}
    order = [row["index"] for row in ctx.rows]
    structure = {}

    def structure_of(page):
        if page not in structure:
            structure[page] = _page_entries(ctx, page)
        return structure[page]

    found = {}
    problems = []
    for row, candidates in core.locate_value_rows(unit, ctx.pages).items():
        keep = []
        for line in candidates:
            lines, entries = structure_of(line.page)
            i = next(n for n, other in enumerate(lines) if other.key == line.key)
            entry = _entry_of(entries, i)
            if entry[1] == i and _matches(labels[row], _entry_label(lines, entry), _parent(lines, entries, entry)):
                keep.append(lines[entry[0]:entry[1] + 1])
        if len(keep) != 1:
            problems.append(f"r{row} {label_tail(labels[row])!r}: {len(candidates)} value candidates, "
                            f"{len(keep)} with that printed label")
            continue
        found[row] = keep[0]
    pages_used = sorted({lines[0].page for lines in found.values()}) or [unit.page]
    for position, row in enumerate(order):
        if row in found or unit.rows.get(row):
            continue
        before = [found[r] for r in order[:position] if r in found]
        after = [found[r] for r in order[position + 1:] if r in found]
        low = before[-1][-1].key if before else None
        high = after[0][0].key if after else None
        hits = []
        for page in range(pages_used[0], pages_used[-1] + 1):
            lines, entries = structure_of(page)
            for entry in entries:
                first, last = lines[entry[0]], lines[entry[1]]
                if (low is not None and first.key <= low) or (high is not None and last.key >= high):
                    continue
                if any(_numbers(lines[i]) for i in range(entry[0], entry[1] + 1)) or not _entries(last):
                    continue
                if _matches(labels[row], _entry_label(lines, entry), _parent(lines, entries, entry)):
                    hits.append(lines[entry[0]:entry[1] + 1])
        if len(hits) != 1:
            problems.append(f"r{row} {label_tail(labels[row])!r}: {len(hits)} label-only lines between its neighbours")
            continue
        found[row] = hits[0]
    if problems:
        raise UnresolvedRows(f"{ctx.table_id}: " + "; ".join(problems))
    located = {}
    for row in order:
        located.setdefault(found[row][0].page, {})[row] = found[row]
    return dict(sorted(located.items()))


# --------------------------------------------------------------------------
# bands
# --------------------------------------------------------------------------


def _runs(indices):
    runs = []
    for i in sorted(indices):
        if runs and runs[-1][1] + 1 == i:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return runs


def plan(ctx, page):
    """(mode, kept line runs) for one page."""
    lines = ctx.lines(page)
    _, start, end = _frame(lines)
    entries = _logical(lines, start, end)
    index = {line.key: i for i, line in enumerate(lines)}
    spans = [(index[found[0].key], index[found[-1].key]) for found in ctx.located[page].values()]
    if any(first < start or last >= end for first, last in spans):
        raise ValueError("a requested row lies outside the table body")
    keep = set(range(start))
    if COMPOSITES.match(ctx.table_id):
        for first, last in spans:
            keep.update(range(first, last + 1))
        return "composite", _runs(keep)
    spans.sort()
    clusters = [list(spans[0])]
    for first, last in spans[1:]:
        if first - clusters[-1][1] - 1 >= GAP:
            clusters.append([first, last])
        else:
            clusters[-1][1] = max(clusters[-1][1], last)
    bottom = clusters[-1][1]
    for first, last in clusters:
        keep.update(range(first, last + 1))
    positions = {entry: n for n, entry in enumerate(entries)}
    for first, _ in spans:
        for entry in _ancestors(lines, entries, positions[_entry_of(entries, first)]):
            keep.update(range(entry[0], entry[1] + 1))
    if ctx.continues(page):
        # A parent heading left at the foot of the page belongs to the rows on the next one.
        tail = [entry for entry in entries if entry[0] > bottom]
        if tail and all(not any(_entries(lines[i]) for i in range(a, b + 1)) for a, b in tail):
            keep.update(range(tail[0][0], tail[-1][1] + 1))
    runs = _runs(keep)
    if len(clusters) > 1:
        mode = "header_and_sections"
    else:
        mode = {1: "section", 2: "header_and_section"}.get(len(runs), "header_headings_and_section")
    return mode, runs


def bands(ctx, page, width, height):
    lines = ctx.lines(page)
    mode, runs = plan(ctx, page)
    boxes = [[0, 0 if a == 0 else divider(lines, a), width, height if b + 1 >= len(lines) else divider(lines, b + 1)]
             for a, b in runs]
    return Bands(mode, None, boxes)
