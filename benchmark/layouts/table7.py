"""Table 7 (Receipts and Outlays by Month): on the cited page, match each requested row by
printed label suffix, numeric values and column order, allowing a label to wrap to the next
printed line. A receipts unit keeps the full page width from the top through the midpoint
after the last requested line. An outlays unit keeps three full-width bands at native raster
scale: the title and calendar header, the Outlays heading, and the requested rows with their
nested headings. Bands are bounded by midpoints between printed lines. When the rows run on to
the next page, the first image also keeps a parent heading left at the foot of its page, and
the second keeps that page from the top through the last requested row. When the cited page is
itself a continuation page ("Outlays: - Continued" is the first body line), the header and that
heading form one band. A wrapped label's first line carries no number. A label ending in a
qualifier such as "(On-Budget)" matches a line printing only the qualifier when the full label
matches nowhere. Parent headings the page does not print (Independent Agencies) are not required."""

from __future__ import annotations

import re

from benchmark.core import Bands, UnresolvedRows, divider, label_tail
from tools import sourcecheck


TABLE_IDS = re.compile(r"^treasury-mts/\d{4}-\d{2}-table7-")


def handles(table_id: str) -> bool:
    return bool(TABLE_IDS.match(table_id))


QUALIFIER = re.compile(r"\s(\([^()]+\))$")
HEADING = r"\s*:(?:\s*-\s*continued)?$"


def _find(row, cells, lines):
    """First and last printed line index of one requested row on this page, or None.

    The printed label starts the line, or wraps from a preceding line that carries
    no number. A label ending in a qualifier such as "(On-Budget)" may be printed
    as the qualifier alone under its parent total; that form is tried only when
    the full label matches nowhere on the page.
    """
    result = sourcecheck.check_row([c["value"] for c in cells], [], lines, lines)
    label = label_tail(row["label"])
    hits = [lines.index(line) for line in result.lines if sourcecheck.embed(cells, line, {}) is not None]
    options = []
    for i in hits:
        if lines[i].text.startswith(label + " "):
            options.append((i, i))
        elif i and not lines[i - 1].values and (lines[i - 1].text + " " + lines[i].text).startswith(label + " "):
            options.append((i - 1, i))
    qualifier = QUALIFIER.search(label)
    if not options and qualifier:
        options = [(i, i) for i in hits if lines[i].text.startswith(qualifier.group(1) + " ")]
    if len(options) > 1:
        raise UnresolvedRows(f"Expected one printed location for {label}: {options}")
    return options[0] if options else None


def locate(ctx):
    """Rows in declared order on the cited page, continuing on the next page."""
    rows = ctx.rows
    located = {}
    done = 0
    for page in (ctx.unit.page, ctx.unit.page + 1):
        if done == len(rows) or page > len(ctx.pages):
            break
        lines = ctx.lines(page)
        if any(line.rotated for line in lines):
            raise ValueError("This layout expects upright text")
        on_page, last_lines = {}, []
        for row in rows[done:]:
            cells = ctx.unit.rows.get(row["index"])
            if not cells:
                raise UnresolvedRows(f"r{row['index']} has no numeric cell; Table 7 locates rows by value")
            found = _find(row, cells, lines)
            if found is None:
                break
            on_page[row["index"]] = lines[found[0]:found[1] + 1]
            last_lines.append(found[1])
        if not on_page:
            raise UnresolvedRows(f"No requested row found on page {page}")
        if sorted(set(last_lines)) != last_lines:
            raise UnresolvedRows("Requested rows are not in unique printed order")
        located[page] = on_page
        done += len(on_page)
    if done != len(rows):
        raise UnresolvedRows(f"Located {done} of {len(rows)} requested rows; next is r{rows[done]['index']}")
    return located


def bands(ctx, page, width, height):
    lines = ctx.lines(page)
    index = {line.key: i for i, line in enumerate(lines)}
    row_lines = ctx.located[page]
    first_lines = [index[found[0].key] for found in row_lines.values()]
    last_lines = [index[found[-1].key] for found in row_lines.values()]
    section, = {r["label"].split("/", 1)[0].strip() for r in ctx.rows}
    parents = {part.strip() + ":" for r in ctx.rows for part in r["label"].split("/", 1)[1].split(":")[:-1]}
    classification, = [i for i, line in enumerate(lines) if "Classification" in line.text]

    def below(i):
        return height if i >= len(lines) else divider(lines, i)

    last = last_lines[-1]
    if page != min(ctx.located):
        # A continuation page repeats the header and the section heading above the first row.
        heading, = [i for i, line in enumerate(lines) if line.text.startswith(section + ":")]
        if not classification < heading or heading + 1 != first_lines[0]:
            raise ValueError("The continued rows do not follow the repeated section heading")
        return Bands("continued_section", None, [[0, 0, width, below(last + 1)]])
    # The cited page may itself be a continuation page ("Outlays: - Continued" on p35).
    target_heading, = [i for i, line in enumerate(lines)
                       if re.fullmatch(re.escape(section) + HEADING, line.text, re.IGNORECASE)]
    if not classification < target_heading < first_lines[0]:
        raise ValueError("Cannot isolate the section heading and the common table header")
    if ctx.continues(page):
        # Keep a parent heading left at the foot of the page for rows on the next one.
        while last + 1 < len(lines) and lines[last + 1].text in parents:
            last += 1
    if section == "Receipts":
        if not parents <= {line.text for line in lines[target_heading:last + 1]}:
            raise ValueError("Missing nested receipts headings")
        return Bands("section", None, [[0, 0, width, below(last + 1)]])
    if section == "Outlays":
        first_heading = next(i for i, line in enumerate(lines)
                             if i > classification and re.search(HEADING, line.text, re.IGNORECASE))
        start = first_lines[0]
        # A nested heading printed directly above the first requested row belongs to it.
        while lines[start - 1].text in parents and start - 1 > target_heading:
            start -= 1
        if not first_heading <= target_heading < start:
            raise ValueError("Cannot isolate this outlays block")
        # "Independent Agencies:" groups labels but is not printed; require the printed parents only.
        printed = parents & {line.text for line in lines}
        if not printed <= {line.text for line in lines[start:last + 1]}:
            raise ValueError("Missing nested department headings")
        if first_heading == target_heading:
            # The section heading is the first body line: header and heading form one band.
            if start == target_heading + 1:
                return Bands("header_section_heading_and_rows", None, [[0, 0, width, below(last + 1)]])
            return Bands("header_section_heading_and_rows", None, [
                [0, 0, width, divider(lines, target_heading + 1)],
                [0, divider(lines, start), width, below(last + 1)],
            ])
        return Bands("header_section_heading_and_rows", None, [
            [0, 0, width, divider(lines, first_heading)],
            [0, divider(lines, target_heading), width, divider(lines, target_heading + 1)],
            [0, divider(lines, start), width, below(last + 1)],
        ])
    raise ValueError(f"Unsupported Table 7 section: {section}")
