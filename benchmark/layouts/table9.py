"""Table 9 (Summary of Receipts by Source, and Outlays by Function), cited page 37. One
full-width band runs from the page top (the "Table 9." title is the first printed line) to the
midpoint after the lowest requested row, so the image holds the title, the [$ millions] line,
the Classification header, the "Receipts", "Social Insurance and Retirement Receipts:" and
"Net Outlays" headings and every requested row through the outlays Total, and stops before the
note. Rows are located as in Table 1 (benchmark.layouts.table1): by value inside this table's
printed extent, from its title to the next "Table N." title or the page end; the two "Total"
rows are told apart by their values, and a row with no candidate or several there is
unresolved."""

from __future__ import annotations

import re

from benchmark.layouts.table1 import locate_in_table, title_bands


TABLE_IDS = re.compile(r"^treasury-mts/\d{4}-\d{2}-table9$")
NUMBER = 9


def handles(table_id: str) -> bool:
    return bool(TABLE_IDS.match(table_id))


def locate(ctx):
    return locate_in_table(ctx, NUMBER)


def bands(ctx, page, width, height):
    return title_bands(ctx, page, width, height, NUMBER)
