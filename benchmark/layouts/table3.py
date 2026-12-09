"""Table 3 (Summary of Receipts and Outlays): a one-page table whose body opens with the
"Budget Receipts" and "Budget Outlays" headings. Rows are located by their numbers on the
pages titled "Table 3." (the cited page); a row with several candidate lines there keeps the
one whose printed text starts with the label's tail, or with its trailing qualifier such as
"(On-Budget)" when the full label is printed nowhere, else the unit stops. The image keeps the
table title and column headers (everything above the first body line at the left margin), each
requested row, and every heading above a row by indentation (each nearer line printed further
left, up to the body's top). Kept lines that sit next to each other form one band; separate runs
become stacked bands bounded by midpoints between printed lines. One band is "section", two
"header_and_section", more "header_and_sections"."""

from __future__ import annotations

import re

from benchmark.core import Bands, UnresolvedRows, divider, label_tail, locate_value_rows, normalize_label


TABLE_IDS = re.compile(r"^treasury-mts/\d{4}-\d{2}-table3-[a-z0-9-]+$")
QUALIFIER = re.compile(r"\s(\([^()]+\))$")
INDENT = 1.0  # points; printed indentation steps are about 3.9 pt


def handles(table_id: str) -> bool:
    return bool(TABLE_IDS.match(table_id))


def table_pages(ctx, number: int) -> list[int]:
    """The cited page and the pages after it whose first printed line titles them Table <number>."""
    title = f"Table {number}."
    pages = []
    page = ctx.unit.page
    while page <= len(ctx.pages) and ctx.lines(page) and ctx.lines(page)[0].text.startswith(title):
        pages.append(page)
        page += 1
    if not pages:
        raise UnresolvedRows(f"{ctx.table_id}: cited page {ctx.unit.page} is not titled {title!r}")
    return pages


def _starts(line, text: str) -> bool:
    return normalize_label(line.text).startswith(normalize_label(text) + " ")


def resolve(label: str, lines: list) -> list:
    """Keep the candidate whose printed label is the requested one; raise unless exactly one."""
    if len(lines) == 1:
        return lines
    tail = label_tail(label)
    hits = [line for line in lines if _starts(line, tail)]
    qualifier = QUALIFIER.search(tail)
    if not hits and qualifier:
        hits = [line for line in lines if _starts(line, qualifier.group(1))]
    if len(hits) != 1:
        raise UnresolvedRows(f"{label!r}: {len(lines)} candidate lines, {len(hits)} with its printed label")
    return hits


def locate_table(ctx, number: int) -> dict:
    """Rows by value on the pages titled Table <number>, one printed line each."""
    pages = table_pages(ctx, number)
    for row in ctx.rows:
        if not ctx.unit.rows.get(row["index"]):
            raise UnresolvedRows(f"{ctx.table_id} r{row['index']} has no numeric cell; this layout locates rows by value")
    found = locate_value_rows(ctx.unit, [ctx.lines(page) for page in pages])
    labels = {row["index"]: row["label"] for row in ctx.rows}
    problems, located, used = [], {}, {}
    for row in ctx.unit.labels:
        try:
            (line,) = resolve(labels[row], found[row])
        except UnresolvedRows as error:
            problems.append(f"r{row} {error}")
            continue
        if line.key in used:
            problems.append(f"r{row} shares its printed line with r{used[line.key]}")
            continue
        used[line.key] = row
        located.setdefault(line.page, {})[row] = [line]
    if problems:
        raise UnresolvedRows(f"{ctx.table_id}: " + "; ".join(problems))
    return dict(sorted(located.items()))


def locate(ctx):
    return locate_table(ctx, 3)


def body_start(lines) -> int:
    """Index of the first body line: the first line after "Classification" at the left margin."""
    classification = next(i for i, line in enumerate(lines) if "Classification" in line.text)
    margin = min(line.box[0] for line in lines[classification + 1:])
    return next(i for i in range(classification + 1, len(lines)) if lines[i].box[0] < margin + INDENT)


def ancestors(lines, index: int, start: int) -> list[int]:
    """Lines above `index` printed further left, nearest first, stopping at the body's top."""
    found, left = [], lines[index].box[0]
    for i in range(index - 1, start - 1, -1):
        if lines[i].box[0] < left - INDENT:
            found.append(i)
            left = lines[i].box[0]
    return found


def indented_bands(ctx, page, width, height) -> Bands:
    lines = ctx.lines(page)
    position = {line.key: i for i, line in enumerate(lines)}
    start = body_start(lines)
    kept = set(range(start))
    for options in ctx.located[page].values():
        for line in options:
            i = position[line.key]
            if i < start:
                raise ValueError(f"{ctx.table_id} p{page}: a requested row lies in the column header")
            kept.add(i)
            kept.update(ancestors(lines, i, start))
    runs = []
    for i in sorted(kept):
        if runs and runs[-1][1] == i - 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    boxes = [[0, 0 if first == 0 else divider(lines, first), width,
              height if last + 1 >= len(lines) else divider(lines, last + 1)] for first, last in runs]
    mode = {1: "section", 2: "header_and_section"}.get(len(boxes), "header_and_sections")
    return Bands(mode, None, boxes)


def bands(ctx, page, width, height):
    return indented_bands(ctx, page, width, height)
