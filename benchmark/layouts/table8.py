"""Table 8 (Trust Fund Impact on Budget Results and Investment Holdings), cited page 36, for both
the activity unit (receipts, outlays, excess) and the investments unit (securities held). One
full-width band runs from the page top (the "Table 8." title is the first printed line) to the
midpoint after the lowest requested row, so the image holds the title, the [$ millions] line,
the multi-line header, the "Trust Receipts, Outlays, and Investments Held:" heading, every
requested row with any wrapped label line above it, and stops before the notes. Both units
show the same rows; the band always keeps every column. Rows are located as in Table 1
(benchmark.layouts.table1) inside the table's printed extent. A fund with no securities prints
dots in the investment columns but numbers in the activity columns; such a label-only row is
matched by its printed label followed only by numbers or dots, between its located neighbours."""

from __future__ import annotations

import re

from benchmark.layouts.table1 import locate_in_table, title_bands


TABLE_IDS = re.compile(r"^treasury-mts/\d{4}-\d{2}-table8-(?:activity|investments)$")
NUMBER = 8


def handles(table_id: str) -> bool:
    return bool(TABLE_IDS.match(table_id))


def locate(ctx):
    return locate_in_table(ctx, NUMBER)


def bands(ctx, page, width, height):
    return title_bands(ctx, page, width, height, NUMBER)
