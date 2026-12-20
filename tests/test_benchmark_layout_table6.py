import hashlib
import json
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.dataset import bundles
from benchmark.layouts import table6
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]
DEVELOPMENT = ("2026-05", "2026-06", "2026-07", "2026-08")
WIDTH, HEIGHT = 612.0, 792.0

# The June pilot unit: bytes of benchmark.pilot's bundle at a3b8c83 (see test_benchmark_export.py).
PILOT = "treasury-mts/2026-06-table6-schedule-e-guaranteed"
PILOT_SHA256 = {
    "2026-06-table6-schedule-e-guaranteed-p31.png": "53eacceeef870819025b78f38bde4df4d8e5af528315c195d1350fd4c7865bb9",
    "2026-06-table6-schedule-e-guaranteed-p32.png": "975398589769c6c898376aa241850ece723a051c8d566f1f0a6d3ffa0e7e2daa",
    "input.json": "b19ff9f33381d8fd1620fa24682308dcec3cfe0586efa01bb3c3903776e723f9",
}


def development_ids():
    names = sorted(path.name.removesuffix(".cells.json") for path in (ROOT / "tables/treasury-mts").glob("*.cells.json"))
    return [f"treasury-mts/{name}" for name in names if name[:7] in DEVELOPMENT]


@pytest.fixture(scope="module")
def sources():
    return sourcecheck.Sources()


def located(table_id, sources):
    ctx = core.UnitContext.load(table_id, sources)
    ctx.located = table6.locate(ctx)
    core.check_located(ctx, ctx.located)
    return ctx


def test_table6_claims_exactly_the_table6_ids():
    ids = development_ids()
    claimed = [table_id for table_id in ids if table6.handles(table_id)]
    assert claimed == [table_id for table_id in ids if "-table6-" in table_id]
    assert len(claimed) == 57
    assert "treasury-mts/2026-05-table6-schedule-c-treas-vets" in claimed
    assert not table6.handles("treasury-mts/2026-07-table7-receipts-totals")
    assert not table6.handles("treasury-mts/2026-06-outlays-epa")
    layouts = export.discover_layouts()
    # layout_for raises when two plug-ins claim one id.
    assert {export.layout_for(table_id, layouts).name for table_id in claimed} == {"table6"}
    others = [table_id for table_id in ids if table_id not in claimed]
    assert not any(table6.handles(table_id) for table_id in others)


def test_the_pilot_unit_reproduces_the_pilot_bytes(tmp_path):
    manifest = export.export_bundle(tmp_path / "out", [PILOT], log=lambda _: None)
    unit, = manifest["units"]
    assert unit["layout"] == "table6"
    assert [(r["page"], r["mode"]) for r in unit["regions"]] == [(31, "section"), (32, "section")]
    for name, digest in PILOT_SHA256.items():
        assert hashlib.sha256((tmp_path / "out/inputs" / PILOT / name).read_bytes()).hexdigest() == digest, name


def test_exports_are_byte_reproducible(tmp_path):
    table_id = "treasury-mts/2026-05-table6-schedule-e-direct-part2"
    for run in ("a", "b"):
        manifest = export.export_bundle(tmp_path / run, [table_id], log=lambda _: None)
        assert not manifest["failed_units"]
    files = sorted(p.name for p in (tmp_path / "a/inputs" / table_id).iterdir())
    assert files == ["2026-05-table6-schedule-e-direct-part2-p32.png",
                     "2026-05-table6-schedule-e-direct-part2-p33.png", "input.json"]
    for name in files:
        assert (tmp_path / "a/inputs" / table_id / name).read_bytes() == (
            tmp_path / "b/inputs" / table_id / name).read_bytes()


def test_band_geometry_on_real_units(sources):
    # Main Table 6: header plus "Liability Accounts:" form one band, the requested rows another.
    ctx = located("treasury-mts/2026-06-table6-assets-financing", sources)
    mode, _, boxes = table6.bands(ctx, 24, WIDTH, HEIGHT)
    assert (mode, len(boxes), boxes[0][1]) == ("header_and_section", 2, 0)
    # Header, the "Direct Loan Financing Activity:" heading and the rows at the foot of p32,
    # running to the page bottom because the rows continue on p33.
    ctx = located("treasury-mts/2026-05-table6-schedule-e-direct-part2", sources)
    assert sorted(ctx.located) == [32, 33]
    mode, _, boxes = table6.bands(ctx, 32, WIDTH, HEIGHT)
    assert (mode, len(boxes), boxes[-1][3]) == ("header_and_section", 3, HEIGHT)
    heading = [line for line in ctx.lines(32) if boxes[1][1] <= line.box[1] and line.box[3] <= boxes[1][3]]
    assert [line.text for line in heading] == ["Direct Loan Financing Activity:"]
    mode, _, boxes = table6.bands(ctx, 33, WIDTH, HEIGHT)
    assert (mode, len(boxes), boxes[0][1]) == ("section", 1, 0)
    # The second table on p25: Schedule B starts below Schedule A.
    ctx = located("treasury-mts/2026-07-table6-schedule-b", sources)
    mode, _, boxes = table6.bands(ctx, 25, WIDTH, HEIGHT)
    title = next(line for line in ctx.lines(25) if line.text.startswith("Table 6. Schedule B"))
    assert mode == "section" and len(boxes) == 1 and 0 < boxes[0][1] < title.box[1]


def test_every_development_unit_gets_bands_without_whole_page(sources):
    modes = []
    for table_id in development_ids():
        if not table6.handles(table_id):
            continue
        ctx = located(table_id, sources)
        for page in sorted(ctx.located):
            bands = table6.bands(ctx, page, WIDTH, HEIGHT)
            core.check_bands(table_id, page, bands, WIDTH, HEIGHT)
            modes.append(bands.mode)
    assert len(modes) == 74 and "whole_page" not in modes


def test_several_candidates_resolve_by_printed_label(sources):
    # r14 matches a Schedule C line on p27 and a Schedule D line on p30; the default locator refuses it.
    with pytest.raises(core.UnresolvedRows):
        core.locate_rows(core.UnitContext.load("treasury-mts/2026-06-table6-schedule-c-labor-vets", sources))
    ctx = located("treasury-mts/2026-06-table6-schedule-c-labor-vets", sources)
    assert sorted(ctx.located) == [27]
    assert ctx.located[27][14][0].text.startswith("Vocational Rehabilitation Loan Fund ")
    # "Total Federal Funds (re-anchored)" prints the same numbers as "Total Treasury Securities".
    ctx = located("treasury-mts/2026-06-table6-schedule-d-trust-funds", sources)
    assert sorted(ctx.located) == [29, 30]
    line, = ctx.located[29][41]
    assert line.text.startswith("Total Federal Funds ")


def test_an_unmatched_label_leaves_the_row_unresolved(sources):
    ctx = core.UnitContext.load("treasury-mts/2026-06-table6-schedule-d-trust-funds", sources)
    ctx.unit.labels[41] = "Federal Funds: Something Else"
    with pytest.raises(core.UnresolvedRows, match="r41"):
        table6.locate(ctx)


def shifted_context(tmp_path, monkeypatch, *, shift=2.3, printed="5", x=420, notes=136, **override):
    """Build a last row with the final two digits just below the normal line."""
    chars = []

    def token(text, right, top):
        for i, char in enumerate(text):
            left = right - 4 * (len(text) - i)
            chars.append(dict(text=char, x0=left, x1=left + 4, top=top, bottom=top + 7, size=7))

    token("Table 6.", 60, 60)
    token("Accounts:", 60, 80)
    for i, (label, a, b) in enumerate([("Alpha", "1", "2"), ("Beta", "3", "4"), ("Delta", printed, "6")]):
        top = 100 + 12 * i
        token(label, 60, top)
        token(a, 300, top)
        token(b, 360, top)
    token("7", 420, 100)
    token("8", 420, 112)
    token("-2", x - 8, 124)
    token("01", x, 124 + shift)
    token("Notes", 60, notes)

    name = "treasury-mts/2026-06-table6-example"
    values = [("1", "2", "7"), ("3", "4", "8"), ("5", "6", "-201")]
    rows = {r: [dict(id=f"r{r}c{c}", row=r, col=c, value=v) for c, v in enumerate(row, 1)]
            for r, row in enumerate(values, 1)}
    unit = sourcecheck.Unit(tmp_path / "example.cells.json", name, "treasury-mts", tmp_path / "example.pdf",
                            1, [1, 2, 3], {1: "Alpha", 2: "Beta", 3: "Delta"}, rows)
    entry = dict(unit=name, cell="r3c3", value="-201", pitch=2.5)
    exceptions = tmp_path / "exceptions.json"
    exceptions.write_text(json.dumps({"shifted_line": [entry | override]}), encoding="utf-8")
    monkeypatch.setattr(sourcecheck, "EXCEPTIONS_FILE", exceptions)
    sources = sourcecheck.Sources()
    for pitch in (sourcecheck.LINE_PITCH, 2.5):
        key = (str(unit.source), False) + (() if pitch == sourcecheck.LINE_PITCH else (pitch,))
        sources._cache[key] = [sourcecheck.page_lines(chars, 1, WIDTH, HEIGHT, pitch=pitch)]
    doc = {"rows": [dict(index=i, label=label) for i, label in unit.labels.items()]}
    return core.UnitContext(name, unit.path, doc, unit, sources.pages(unit.source), sources=sources)


def test_shifted_digits_stay_inside_the_last_row_and_crop(tmp_path, monkeypatch):
    ctx = shifted_context(tmp_path, monkeypatch)
    original = list(ctx.lines(1))
    assert [line.text for line in original[-3:-1]] == ["Delta 5 6 -2", "01"]
    ctx.located = table6.locate(ctx)
    core.check_located(ctx, ctx.located)
    line, = ctx.located[1][3]
    assert line.text == "Delta 5 6 -201"
    assert line.box[3] == pytest.approx(133.3)
    mode, reason, boxes = table6.bands(ctx, 1, WIDTH, HEIGHT)
    assert mode == "section" and reason is None
    assert boxes[-1][3] == pytest.approx((line.box[3] + 136) / 2)
    assert ctx.lines(1) == original == ctx.sources.pages(ctx.unit.source)[0]
    assert table6.locate(ctx) == ctx.located


@pytest.mark.parametrize("change", [
    {"unit": "treasury-mts/other"}, {"cell": "r3c2"}, {"value": "-202"},
    {"shift": 2.6}, {"printed": "9"}, {"x": 330},  # out of order
    {"x": 455},  # in order but outside the third column
])
def test_shifted_line_is_not_a_waiver(tmp_path, monkeypatch, change):
    ctx = shifted_context(tmp_path, monkeypatch, **change)
    with pytest.raises(core.UnresolvedRows, match="r3"):
        table6.locate(ctx)


def test_shifted_entry_does_not_override_an_ordinary_match(tmp_path, monkeypatch):
    ctx = shifted_context(tmp_path, monkeypatch, shift=1)
    monkeypatch.setattr(ctx.sources, "pages", lambda *a, **kw: pytest.fail("unexpected reread"))
    assert table6.locate(ctx)[1][3] == [ctx.lines(1)[-2]]


def test_shifted_line_keeps_ambiguous_locations_unresolved(tmp_path, monkeypatch):
    ctx = shifted_context(tmp_path, monkeypatch)
    pages = ctx.sources.pages(ctx.unit.source, False, 2.5)
    pages.append([sourcecheck.line_from_glyphs([("Delta 5 6 -201", 40, 420)], 2, 100)])
    with pytest.raises(core.UnresolvedRows, match="r3 has 2 printed locations"):
        table6.locate(ctx)


def test_shifted_digits_cannot_be_cut_by_an_overlapping_note(tmp_path, monkeypatch):
    ctx = shifted_context(tmp_path, monkeypatch, notes=132)
    ctx.located = table6.locate(ctx)
    mode, reason, boxes = table6.bands(ctx, 1, WIDTH, HEIGHT)
    assert mode == "whole_page" and "shifted" in reason
    assert boxes == [[0, 0, WIDTH, HEIGHT]]


@pytest.mark.parametrize("notes", [136, 127])
def test_shifted_digits_cannot_also_locate_another_row(tmp_path, monkeypatch, notes):
    ctx = shifted_context(tmp_path, monkeypatch, notes=notes)
    ctx.located = table6.locate(ctx)
    # The detached digits can be alone or grouped with the next line.
    ctx.located[1][4] = [next(line for line in ctx.lines(1) if "01" in line.text)]
    with pytest.raises(core.UnresolvedRows, match="overlaps another requested row"):
        table6.bands(ctx, 1, WIDTH, HEIGHT)


def test_published_edition_keeps_the_ordinary_table6_locator(tmp_path, monkeypatch):
    ctx = shifted_context(tmp_path, monkeypatch)
    frozen = bundles._edition_layouts()["table6"]
    current = export.discover_layouts()["table6"]
    assert frozen.description == table6.__doc__.strip()
    assert "shifted_line" in current.description and "shifted_line" not in frozen.description
    with pytest.raises(core.UnresolvedRows, match="r3 has 0 printed locations"):
        frozen.locate(ctx)
    assert current.locate(ctx)[1][3][0].text == "Delta 5 6 -201"
