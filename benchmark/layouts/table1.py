"""Table 1 (Summary of Receipts, Outlays, and the Deficit/Surplus, by month), cited page 5, which
also prints Table 2 below it. One full-width band runs from the midpoint above the "Table 1."
title line (the page top when the title is the first printed line) to the midpoint after the
lowest requested row, so the image holds the title, the [$ millions] line, the Period /
Receipts / Outlays header, the FY headings and every requested month, and stops before the
footnotes and Table 2. Rows are located by value inside this table's printed extent: from its
own "Table 1." title to the next "Table N." title line or the page end. A row with several
candidate lines keeps the one inside that extent; a row with none or several there is
unresolved. A row without numbers is matched by its printed label, which may be followed only
by numbers or dots of columns the unit does not request, between its located neighbours."""

from __future__ import annotations

import re

from benchmark import core
from benchmark.core import Bands, UnresolvedRows, divider


TABLE_IDS = re.compile(r"^treasury-mts/\d{4}-\d{2}-table1$")
NUMBER = 1

TITLE = re.compile(r"^Table (\d+)\.\s")
PRINTED_VALUE = re.compile(r"^(?:[-+]?\(?\d[\d,]*(?:\.\d+)?\)?|\.{2,}|\(\*\*\))$")
MODE = "title_header_and_rows"


def handles(table_id: str) -> bool:
    return bool(TABLE_IDS.match(table_id))


def table_extent(lines, number: int) -> tuple[int, int]:
    """(title index, end index) of Table `number` on a page: its title line up to the next title."""
    titles = [i for i, line in enumerate(lines) if TITLE.match(line.text)]
    own = [i for i in titles if TITLE.match(lines[i].text).group(1) == str(number)]
    if len(own) != 1:
        raise UnresolvedRows(f"expected one 'Table {number}.' title line on the page, found {len(own)}")
    start = own[0]
    end = next((i for i in titles if i > start), len(lines))
    return start, end


def label_matches(line, label: str) -> bool:
    """The line prints the label's tail, followed by nothing or only numbers, dots or (**)."""
    wanted = core.normalize_label(core.label_tail(label))
    text = core.normalize_label(line.text)
    if text == wanted:
        return True
    if not wanted or not text.startswith(wanted + " "):
        return False
    return all(PRINTED_VALUE.match(word) for word in text[len(wanted) + 1:].split())


def locate_in_table(ctx, number: int) -> dict:
    """Every requested row on one line inside Table `number` on the cited page."""
    unit = ctx.unit
    page = unit.page
    lines = ctx.lines(page)
    if any(line.rotated for line in lines):
        raise ValueError("This layout expects upright text")
    start, end = table_extent(lines, number)
    inside = lines[start:end]
    keys = {line.key for line in inside}
    found = core.locate_value_rows(unit, ctx.pages)
    problems = []
    for row, options in found.items():
        kept = [line for line in options if line.key in keys]
        if len(kept) == 1:
            found[row] = kept
        else:
            problems.append(f"r{row}: {len(kept)} candidate lines inside Table {number} on page {page}")
    order = [row["index"] for row in ctx.rows]
    for position, row in enumerate(order):
        if row in found:
            continue
        before = [found[r] for r in order[:position] if r in found]
        after = [found[r] for r in order[position + 1:] if r in found]
        low = before[-1][0].key if before else None
        high = after[0][0].key if after else None
        hits = [line for line in inside
                if (low is None or line.key > low) and (high is None or line.key < high)
                and label_matches(line, unit.labels[row])]
        if len(hits) == 1:
            found[row] = hits
        else:
            problems.append(f"r{row}: label {core.label_tail(unit.labels[row])!r} matches {len(hits)} lines")
    if problems:
        raise UnresolvedRows(f"{unit.name}: " + "; ".join(problems))
    return {page: {row: found[row] for row in order}}


def title_bands(ctx, page: int, width: float, height: float, number: int) -> Bands:
    """One band from above the table's title through the midpoint after its lowest requested row."""
    if sorted(ctx.located) != [ctx.unit.page] or page != ctx.unit.page:
        raise ValueError(f"Table {number} rows are expected on the cited page {ctx.unit.page} only")
    lines = ctx.lines(page)
    start, end = table_extent(lines, number)
    index = {line.key: i for i, line in enumerate(lines)}
    row_lines = ctx.located[page]
    if any(len(options) != 1 for options in row_lines.values()):
        raise UnresolvedRows(f"{ctx.table_id}: a row keeps several candidate lines")
    rows = [index[options[0].key] for options in row_lines.values()]
    if not all(start < i < end for i in rows):
        raise ValueError(f"A requested row lies outside Table {number}'s printed extent")
    last = max(rows)
    top = 0 if start == 0 else divider(lines, start)
    bottom = height if last + 1 >= len(lines) else divider(lines, last + 1)
    return Bands(MODE, None, [[0, top, width, bottom]])


def locate(ctx):
    return locate_in_table(ctx, NUMBER)


def bands(ctx, page, width, height):
    return title_bands(ctx, page, width, height, NUMBER)
