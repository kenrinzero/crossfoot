"""Table 2 (Summary of Budget and Off-Budget Results and Financing), cited page 5 below Table 1.
One full-width band runs from the midpoint above the "Table 2." title line to the midpoint after
the lowest requested row, so the image holds the title, the [$ millions] line, the
multi-line Classification header, the "Total On-Budget and Off-Budget Results:" and "Means of
Financing:" headings and every requested row, and excludes Table 1 and its notes above. Rows
are located as in Table 1 (benchmark.layouts.table1): by value inside this table's printed
extent, from its title to the next "Table N." title or the page end; a row with no candidate or
several candidates there is unresolved. Declared order may differ from printed order (Total
Financing is declared last); the band spans all requested lines."""

from __future__ import annotations

import re

from benchmark.layouts.table1 import locate_in_table, title_bands


TABLE_IDS = re.compile(r"^treasury-mts/\d{4}-\d{2}-table2$")
NUMBER = 2


def handles(table_id: str) -> bool:
    return bool(TABLE_IDS.match(table_id))


def locate(ctx):
    return locate_in_table(ctx, NUMBER)


def bands(ctx, page, width, height):
    return title_bands(ctx, page, width, height, NUMBER)
