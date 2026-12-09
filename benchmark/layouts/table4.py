"""Table 4 (Receipts of the U.S. Government): the Table 3 rule (benchmark.layouts.table3).
Rows are located by their numbers only on the pages titled "Table 4.", so Table 3's
summary lines on the page before, which print the same net receipts, are never candidates;
a row with several candidate lines there keeps the one whose printed text starts with the
label's tail, else the unit stops. The image keeps the table title and column headers, each
requested row and every heading above it by indentation; adjacent kept lines form one band,
separate runs become stacked bands ("section", "header_and_section", "header_and_sections")."""

from __future__ import annotations

import re

from benchmark.layouts.table3 import indented_bands, locate_table


TABLE_IDS = re.compile(r"^treasury-mts/\d{4}-\d{2}-receipts(?:-[a-z0-9-]+)?$")


def handles(table_id: str) -> bool:
    return bool(TABLE_IDS.match(table_id))


def locate(ctx):
    return locate_table(ctx, 4)


def bands(ctx, page, width, height):
    return indented_bands(ctx, page, width, height)
