"""Table 6 (Means of Financing and Schedules A-E): every Table 6 page prints one or two tables,
each opening with a "Table 6." title, the units line and the column headings, followed by a body
whose first line is a colon-terminated section heading ("Liability Accounts:", "Borrowing from
the US Treasury: - Continued"). On each page the image keeps, from the title above the unit's
first row: the header (title through the line before that first body heading); the printed
ancestors of the unit's first row on the page (each nearer line that carries no number and
starts further left, found by indentation, so nested headings and a wrapped label's first line
are kept); and every line from the first through the last requested row. Runs of kept lines
that touch form one band; separated runs are stacked (header band, section heading band, rows
band). Bands are bounded by midpoints between printed lines. When the rows continue on the next
page, the last band runs to the page bottom, keeping a trailing parent heading
("International Assistance Programs:" on June p31). Rows are placed by value; a row with
several candidate lines keeps the candidate whose printed label starts with the declared
label's last part (a trailing parenthesis such as "(re-anchored)" is dropped when the full text
matches nowhere): Schedule D "Total Federal Funds" against "Total Treasury Securities", and
Schedule C "Vocational Rehabilitation Loan Fund" against a Schedule D line on another page."""

from __future__ import annotations

import re

from benchmark.core import Bands, COLON_HEADING, UnresolvedRows, divider, label_tail, normalize_label, whole_page
from tools import sourcecheck


# The dataset stores the original rule verbatim in each Table 6 record.
FROZEN_DESCRIPTION = (__doc__ or "").strip()
DESCRIPTION = FROZEN_DESCRIPTION + (
    " If no line carries the row, retry only a matching shifted_line entry at its recorded pitch."
    " Check the recovered row against the other rows' columns and keep its full extent in the crop."
)

TABLE_IDS = re.compile(r"^treasury-mts/\d{4}-\d{2}-table6-")
TITLE = "Table 6"
MARKERS = re.compile(r"\.{3,}|\(\*\*\)")
INDENT = 1.0  # points; printed indentation steps are about 3.9 points
TRAILING_NOTE = re.compile(r"\s*\([^()]*\)$")


def handles(table_id: str) -> bool:
    return bool(TABLE_IDS.match(table_id))


# --------------------------------------------------------------------------
# row location
# --------------------------------------------------------------------------


def _label_forms(label: str) -> list[str]:
    """The printed tail of a declared label, then the tail without a trailing parenthesis."""
    tail = label_tail(label)
    forms = [normalize_label(tail)]
    short = TRAILING_NOTE.sub("", tail)
    if short and short != tail:
        forms.append(normalize_label(short))
    return forms


def _printed_label(line, page_lines) -> list[str]:
    """The line's text, and the text joined to a preceding wrapped first line without numbers."""
    texts = [normalize_label(line.text)]
    i = next(i for i, other in enumerate(page_lines) if other.key == line.key)
    if i and _text_only(page_lines[i - 1]):
        texts.append(normalize_label(page_lines[i - 1].text + " " + line.text))
    return texts


def _by_label(label, keys, by_key, pages):
    """Keep the candidate lines whose printed label starts with the declared label."""
    for form in _label_forms(label):
        hits = [key for key in keys
                if any(text == form or text.startswith(form + " ")
                       for text in _printed_label(by_key[key], pages[key[0] - 1]))]
        if hits:
            return hits
    return []


def _search_lines(unit, pages):
    whole = [line for page in pages for line in page]
    near = [line for line in whole
            if unit.page - sourcecheck.NEAR_BEFORE <= line.page <= unit.page + sourcecheck.NEAR_AFTER]
    return near, whole


def locate(ctx):
    """Retry a missing row only at the pitch approved for its exact unit, cell and value."""
    return _locate(ctx, sourcecheck.Exceptions.load(sourcecheck.EXCEPTIONS_FILE))


def locate_frozen(ctx):
    """The original dataset edition used only the ordinary line pitch."""
    return _locate(ctx, sourcecheck.Exceptions())


def _locate(ctx, exceptions):
    unit = ctx.unit
    textual = [row for row in unit.labels if not unit.rows.get(row)]
    if textual:
        raise UnresolvedRows(f"{unit.name}: rows without numbers {textual}; Table 6 locates rows by value")
    near, whole = _search_lines(unit, ctx.pages)
    rows = list(unit.labels)
    results, candidates, reread = {}, {}, {}
    for row in rows:
        cells = unit.rows[row]
        values = [cell["value"] for cell in cells]
        result = sourcecheck.check_row(values, [], near, whole)
        if result.scope is None:
            shifted = exceptions.shifted_pitch(unit, cells)
            if shifted is not None:
                _, pitch = shifted
                pages = ctx.sources.pages(unit.source, ctx.two_columns, pitch)
                result = sourcecheck.check_row(values, [], *_search_lines(unit, pages))
                reread[row] = pages
        results[row] = result
        # The merged line may share a key with its first fragment. Keep its actual box and tokens.
        candidates[row] = {line.key: line for line in result.lines if sourcecheck.embed(cells, line, {}) is not None}
    found = {}
    problems = []
    choices = [list(candidates[row]) for row in rows]
    for row, keys in zip(rows, sourcecheck.in_reading_order(choices)):
        if len(keys) > 1:
            keys = _by_label(unit.labels[row], keys, candidates[row], reread.get(row, ctx.pages))
        if len(keys) != 1:
            problems.append(f"r{row} has {len(keys)} printed locations")
            continue
        found[row] = [candidates[row][keys[0]]]
    if problems:
        raise UnresolvedRows(f"{unit.name}: " + "; ".join(problems))
    if reread:
        # Validate the selected lines against the column positions established by other rows.
        for row in rows:
            results[row].lines = found[row]
        errors, _ = sourcecheck.check_columns(unit, results, {row: {} for row in rows})
        for error in errors:
            if error.row in reread:
                raise UnresolvedRows(f"{unit.name}: r{error.row} {error.text}")
    located = {}
    for row in rows:
        located.setdefault(found[row][0].page, {})[row] = found[row]
    return dict(sorted(located.items()))


# --------------------------------------------------------------------------
# bands
# --------------------------------------------------------------------------


def _text_only(line) -> bool:
    """A heading or a wrapped label's first line: no number and no blank marker."""
    return not line.values and not MARKERS.search(line.text)


def _runs(indices):
    runs = []
    for i in sorted(indices):
        if runs and i == runs[-1][1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return runs


def _band_lines(ctx, page):
    """Use a recovered line in place of its fragments without changing the shared page."""
    lines = ctx.lines(page)
    index = {line.key: i for i, line in enumerate(lines)}
    selected = [options[0] for options in ctx.located[page].values()]
    recovered = [line for line in selected if line.key not in index or lines[index[line.key]] is not line]
    if not recovered:
        return lines, recovered
    # Splice from the bottom up so indices above the splice remain valid.
    lines = lines.copy()
    for line in sorted(recovered, key=lambda x: x.key, reverse=True):
        if line.key not in index:
            raise UnresolvedRows(f"{ctx.table_id}: shifted row has no matching line on page {page}")
        # A detached fragment may itself be grouped with a taller line. Reject a
        # second requested row starting inside this one, even if it ends below it.
        if any(other is not line and line.pos <= other.pos < line.box[3] for other in selected):
            raise UnresolvedRows(f"{ctx.table_id}: shifted row overlaps another requested row on page {page}")
        start = index[line.key]
        end = start + 1
        while end < len(lines) and lines[end].box[3] <= line.box[3]:
            end += 1
        lines[start:end] = [line]
    return lines, recovered


def bands(ctx, page, width, height):
    if any(len(options) != 1 for options in ctx.located[page].values()):
        return whole_page(width, height, "ambiguous row lines on this page")
    lines, recovered = _band_lines(ctx, page)
    index = {line.key: i for i, line in enumerate(lines)}
    matched = sorted(index[options[0].key] for options in ctx.located[page].values())
    first, last = matched[0], matched[-1]
    titles = [i for i in range(first) if lines[i].text.startswith(TITLE)]
    if not titles:
        return whole_page(width, height, "no Table 6 title above the requested rows")
    title = titles[-1]
    body = next((i for i in range(title + 1, first + 1) if COLON_HEADING.search(lines[i].text)), None)
    if body is None:
        return whole_page(width, height, "no section heading between the Table 6 title and the rows")
    if any(lines[i].text.startswith(TITLE) for i in range(first, last + 1)):
        return whole_page(width, height, "the requested rows run across two Table 6 tables")
    keep = set(range(title, body)) | set(range(first, last + 1))
    # Printed ancestors of the first row: nearer lines without numbers that start further left.
    left = lines[first].box[0]
    for i in range(first - 1, body - 1, -1):
        if _text_only(lines[i]) and lines[i].box[0] < left - INDENT:
            keep.add(i)
            left = lines[i].box[0]
    continues = ctx.continues(page)
    boxes = []
    for start, end in _runs(keep):
        top = 0 if start == 0 else divider(lines, start)
        if end == last and continues or end + 1 == len(lines):
            bottom = height
        else:
            bottom = divider(lines, end + 1)
        boxes.append([0, top, width, bottom])
    for line in recovered:
        if not any(top <= line.box[1] and line.box[3] <= bottom for _, top, _, bottom in boxes):
            return whole_page(width, height, "a band edge crosses a shifted row")
    return Bands("section" if len(boxes) == 1 else "header_and_section", None, boxes)
