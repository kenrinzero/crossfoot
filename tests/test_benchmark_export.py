import hashlib
import importlib
import json
from collections import Counter
from pathlib import Path

import pytest

from benchmark import core, export
from benchmark.regions import PILOT_UNITS
from tools import sourcecheck


ROOT = Path(__file__).resolve().parents[1]

# Bytes of benchmark.pilot's bundle at a3b8c83 (150 dpi, packages pinned by uv.lock).
PILOT_SHA256 = {
    "treasury-mts/2026-06-outlays-epa/2026-06-outlays-epa-p19.png":
        "7b0e282a8423e982a4d249a5728e3a2b80e065dde6a84b44560a840e74eb2e8c",
    "treasury-mts/2026-06-outlays-epa/input.json":
        "1780c9d737723616022fcca87bd650c6abfd05de45d93a5ad4c5c7ee7351f8c1",
    "treasury-mts/2026-06-table6-schedule-e-guaranteed/2026-06-table6-schedule-e-guaranteed-p31.png":
        "53eacceeef870819025b78f38bde4df4d8e5af528315c195d1350fd4c7865bb9",
    "treasury-mts/2026-06-table6-schedule-e-guaranteed/2026-06-table6-schedule-e-guaranteed-p32.png":
        "975398589769c6c898376aa241850ece723a051c8d566f1f0a6d3ffa0e7e2daa",
    "treasury-mts/2026-06-table6-schedule-e-guaranteed/input.json":
        "b19ff9f33381d8fd1620fa24682308dcec3cfe0586efa01bb3c3903776e723f9",
}


def write_package(root, name, modules):
    package = root / name
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    for module, text in modules.items():
        (package / f"{module}.py").write_text(text, encoding="utf-8")
    importlib.invalidate_caches()
    return name


def test_discovery_finds_every_module_without_a_central_list(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(tmp_path))
    name = write_package(tmp_path, "layouts_probe_ok", {
        "alpha": "def handles(t):\n    return t.endswith('-alpha')\n\ndef bands(ctx, page, w, h):\n    pass\n",
        "beta": '"""Beta rule."""\ndef handles(t):\n    return t.endswith(\'-beta\')\n\n'
                "def bands(ctx, page, w, h):\n    pass\n\ndef locate(ctx):\n    return {}\n",
        "_private": "raise RuntimeError('never imported')\n",
    })
    layouts = export.discover_layouts(name)
    assert sorted(layouts) == ["alpha", "beta"]
    assert layouts["alpha"].locate is core.locate_rows
    assert layouts["beta"].locate is not core.locate_rows
    assert layouts["beta"].description == "Beta rule."
    assert export.layout_for("treasury-mts/2026-05-x-beta", layouts).name == "beta"
    with pytest.raises(ValueError, match="No layout"):
        export.layout_for("treasury-mts/2026-05-x-gamma", layouts)


def test_discovery_rejects_incomplete_plugins_and_double_claims(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(tmp_path))
    broken = write_package(tmp_path, "layouts_probe_broken", {"nobands": "def handles(t):\n    return True\n"})
    with pytest.raises(TypeError, match="bands"):
        export.discover_layouts(broken)
    greedy = write_package(tmp_path, "layouts_probe_greedy", {
        name: "def handles(t):\n    return True\n\ndef bands(ctx, page, w, h):\n    pass\n" for name in ("a", "b")
    })
    with pytest.raises(ValueError, match="several layouts"):
        export.layout_for("treasury-mts/2026-05-anything", export.discover_layouts(greedy))


def test_repository_layouts_claim_disjoint_development_units():
    layouts = export.discover_layouts()
    assert "table7" in layouts
    names = sorted(p.name.removesuffix(".cells.json") for p in (ROOT / "tables/treasury-mts").glob("*.cells.json"))
    for name in names:
        if export.TABLE_ID.match(f"treasury-mts/{name}").group(1) in export.SPLITS["development"]:
            claims = [layout.name for layout in layouts.values() if layout.handles(f"treasury-mts/{name}")]
            assert len(claims) <= 1, (name, claims)


def test_held_out_ids_are_refused_before_any_file_is_read(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("a file was read before the split guard")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    monkeypatch.setattr(Path, "read_text", forbidden)
    monkeypatch.setattr(core.UnitContext, "load", forbidden)
    monkeypatch.setattr(export, "provenance", forbidden)
    for fake in ("treasury-mts/2026-09-guard-probe", "treasury-mts/2026-10-guard-probe",
                 "treasury-mts/2025-12-guard-probe"):
        with pytest.raises(PermissionError):
            export.check_split(fake)
        with pytest.raises(PermissionError):
            export.export_bundle(tmp_path / "out", ["treasury-mts/2026-05-guard-ok", fake], layouts={})
        with pytest.raises(PermissionError):
            export.main([str(tmp_path / "out"), "--units", fake])
    with pytest.raises(PermissionError):
        export.select_units({}, layout_names=["table7"], months=["2026-09"])
    with pytest.raises(ValueError):
        export.check_split("treasury-mts/2026-05-guard-ok", split="everything")
    with pytest.raises(ValueError):
        export.check_split("fec/2024-president")
    assert not (tmp_path / "out").exists()
    assert export.check_split("treasury-mts/2026-05-guard-ok") == "2026-05"
    assert export.check_split("treasury-mts/2026-09-guard-probe", split="held-out") == "2026-09"


@pytest.mark.parametrize("month", ["202605", "202606", "202607", "202608", "202609", "202610"])
def test_ledger_source_treasury_statements(month):
    # October uses a Markdown link. The earlier statements use bare addresses.
    path = f"sources/treasury-mts/mts-{month}.pdf"
    assert core.ledger_source(path) == {
        "path": path,
        "url": f"https://fiscaldata.treasury.gov/static-data/published-reports/mts/MonthlyTreasuryStatement_{month}.pdf",
        "sha256": hashlib.sha256((ROOT / path).read_bytes()).hexdigest(),
    }


def test_ledger_source_rejects_broken_markdown_link(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "ROOT", tmp_path)
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources/report.pdf").write_bytes(b"pdf")
    digest = hashlib.sha256(b"pdf").hexdigest()
    (tmp_path / "sources/SOURCES.md").write_text(
        f"| `sources/report.pdf` | 3 | [Report title](https://example.org/report.pdf | `{digest}` |\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="sources/report.pdf"):
        core.ledger_source("sources/report.pdf")


def test_label_line_must_be_unique_in_its_window():
    def line(pos, text):
        return sourcecheck.Line(34, pos, text, Counter(), [], (0, pos, 10, pos + 5))

    lines = [line(1, "Department of Labor:"), line(2, "Other 5"), line(3, "Postal Service:")]
    assert core.find_label_line(lines, "Outlays / Department of Labor").pos == 1
    assert core.find_label_line(lines, "Outlays / Independent Agencies: Postal Service").pos == 3
    with pytest.raises(core.UnresolvedRows, match="no line"):
        core.find_label_line(lines, "Outlays / Department of Energy")
    with pytest.raises(core.UnresolvedRows, match="2 lines"):
        core.find_label_line(lines + [line(4, "Postal Service: - Continued")], "Outlays / Postal Service")


def with_label_only_row(ctx, after, label):
    labels = {}
    for row, text in ctx.unit.labels.items():
        labels[row] = text
        if row == after:
            labels[99] = label
    ctx.unit.labels = labels
    return ctx


def test_default_locator_finds_label_only_rows_between_their_neighbours():
    sources = sourcecheck.Sources()
    ctx = with_label_only_row(core.UnitContext.load("treasury-mts/2026-05-table7-outlays-edu-labor", sources),
                              2, "Outlays / Department of Health and Human Services")
    located = core.locate_rows(ctx)
    assert list(located) == [34]
    assert list(located[34])[:4] == [1, 2, 99, 3]
    (heading,) = located[34][99]
    assert heading.text == "Department of Health and Human Services:"
    assert located[34][2][0].key < heading.key < located[34][3][0].key

    # A heading printed elsewhere on the page is outside the window between rows 2 and 3.
    ctx = with_label_only_row(core.UnitContext.load("treasury-mts/2026-05-table7-outlays-edu-labor", sources),
                              2, "Outlays / Department of Labor")
    with pytest.raises(core.UnresolvedRows, match="r99"):
        core.locate_rows(ctx)


def test_an_unlocated_row_stops_the_unit(tmp_path):
    def drop_last_row(ctx):
        located = core.locate_rows(ctx)
        page = max(located)
        located[page].pop(list(located[page])[-1])
        return located

    layout = export.Layout("dropper", PILOT_UNITS.__contains__, core.pilot_bands, drop_last_row, "test")
    with pytest.raises(core.UnresolvedRows, match="rows not located"):
        export.export_bundle(tmp_path / "out", [PILOT_UNITS[0]], layouts={"dropper": layout}, log=lambda _: None)
    assert not (tmp_path / "out").exists()
    manifest = export.export_bundle(tmp_path / "kept", [PILOT_UNITS[0]], layouts={"dropper": layout},
                                    keep_going=True, log=lambda _: None)
    assert manifest["units"] == [] and manifest["failed_units"][0]["table_id"] == PILOT_UNITS[0]
    assert not (tmp_path / "kept/inputs" / PILOT_UNITS[0]).exists()


def test_whole_page_needs_a_reason_and_the_full_page():
    assert core.check_bands("t", 1, core.whole_page(612, 792, "why"), 612, 792).mode == "whole_page"
    for bad in (core.Bands("whole_page", None, [[0, 0, 612, 792]]),
                core.Bands("whole_page", "why", [[0, 0, 612, 400]]),
                core.Bands("section", "why", [[0, 0, 612, 400]]),
                core.Bands("section", None, [[0, 10, 600, 400]]),
                core.Bands("section", None, [[0, 0, 612, 400], [0, 300, 612, 500]])):
        with pytest.raises(ValueError):
            core.check_bands("t", 1, bad, 612, 792)


def test_general_exporter_reproduces_the_pilot_bytes(tmp_path):
    manifest = export.export_bundle(tmp_path / "out", list(PILOT_UNITS), log=lambda _: None)
    # A Table 5 or Table 6 plug-in may take these units over; the bytes must not change.
    assert [unit["table_id"] for unit in manifest["units"]] == list(PILOT_UNITS)
    assert manifest["corpus_commit"] == "1d5ff8f3bbc8e9a7f067ee7f768fe76d42759215"
    for name, digest in PILOT_SHA256.items():
        assert hashlib.sha256((tmp_path / "out/inputs" / name).read_bytes()).hexdigest() == digest, name
    for unit in manifest["units"]:
        assert (tmp_path / "out" / unit["reference"]).read_bytes() == (
            ROOT / "tables" / f"{unit['table_id']}.cells.json").read_bytes()
        assert unit["source"]["sha256"] == hashlib.sha256((ROOT / unit["source"]["path"]).read_bytes()).hexdigest()
        model_input = json.loads((tmp_path / "out" / unit["input"]).read_bytes())
        assert set(model_input) == {"table_id", "images", "instruction", "rows", "columns"}


def test_family_splits_export_only_when_named(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("a file was read before the split guard")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    monkeypatch.setattr(Path, "read_text", forbidden)
    for fake, split in (("census-p60/guard-probe", "census-p60"), ("omb/guard-probe", "omb")):
        assert export.check_split(fake, split=split) is None
        for other in ("development", "held-out", *({"census-p60", "omb"} - {split})):
            with pytest.raises(PermissionError):
                export.check_split(fake, split=other)
        with pytest.raises(PermissionError):
            export.main([str(tmp_path / "out"), "--units", fake])
        with pytest.raises(PermissionError):
            export.export_bundle(tmp_path / "out", [fake], split="held-out", layouts={})
    for split in ("census-p60", "omb"):
        with pytest.raises(PermissionError):
            export.check_split("treasury-mts/2026-05-guard-probe", split=split)
        with pytest.raises(PermissionError):
            export.check_split("treasury-mts/2026-09-guard-probe", split=split)
    with pytest.raises(ValueError):
        export.check_split("fec/guard-probe", split="omb")
    assert not (tmp_path / "out").exists()


def test_selection_by_layout_follows_the_split(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("selection read a unit file")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    monkeypatch.setattr(Path, "read_text", forbidden)
    probe = export.Layout("probe", lambda t: t.startswith(("census-p60/", "omb/")), None, None, "test")
    layouts = {"probe": probe}
    census = export.select_units(layouts, layout_names=["probe"], split="census-p60")
    omb = export.select_units(layouts, layout_names=["probe"], split="omb")
    assert len(census) == len(list((ROOT / "tables/census-p60").glob("*.cells.json"))) > 0
    assert len(omb) == len(list((ROOT / "tables/omb").glob("*.cells.json"))) > 0
    assert all(t.startswith("census-p60/") for t in census) and all(t.startswith("omb/") for t in omb)
    assert export.select_units(layouts, layout_names=["probe"]) == []
    with pytest.raises(ValueError, match="Treasury"):
        export.select_units(layouts, layout_names=["probe"], months=["2026-05"], split="omb")
    with pytest.raises(PermissionError):
        export.select_units(layouts, units=["omb/guard-probe"], split="census-p60")
    table7 = export.select_units(export.discover_layouts(), layout_names=["table7"], months=["2026-06"])
    assert len(table7) == 8 and all(t.startswith("treasury-mts/2026-06-table7-") for t in table7)


def test_free_boxes_and_crop_rotation():
    from PIL import Image

    raster = Image.new("RGB", (200, 100), "white")
    raster.paste((255, 0, 0), (0, 0, 50, 100))
    image, crops, pixel_boxes = core.stack_boxes(raster, [[0, 0, 25, 50], [50, 0, 100, 50]], 2, 100, 90)
    assert crops == [[0, 0, 50, 100], [100, 0, 200, 100]]
    assert image.size == (100, 50 + 100 + 8) and pixel_boxes == [[0, 0, 100, 50], [0, 58, 100, 158]]
    assert image.getpixel((0, 0)) == (255, 0, 0) and image.getpixel((0, 60)) == (255, 255, 255)
    half = core.Bands("left_column", None, [[0, 10, 306, 400], [306, 10, 612, 300]])
    assert core.check_bands("t", 1, half, 612, 792, free=True) == half
    with pytest.raises(ValueError):
        core.check_bands("t", 1, half, 612, 792)
    with pytest.raises(ValueError, match="overlap"):
        core.check_bands("t", 1, core.Bands("x", None, [[0, 0, 400, 400], [300, 300, 612, 500]]), 612, 792, free=True)


def test_plugin_options_and_cached_words(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(tmp_path))
    name = write_package(tmp_path, "layouts_probe_options", {
        "turned": "FREE_BOXES = True\n\ndef handles(t):\n    return False\n\n"
                  "def bands(ctx, page, w, h):\n    pass\n\ndef rotation(ctx, page):\n    return 90\n",
    })
    layout = export.discover_layouts(name)["turned"]
    assert layout.free_boxes and layout.rotation(None, 1) == 90
    assert not export.discover_layouts()["table7"].free_boxes
    sources = sourcecheck.Sources()
    ctx = core.UnitContext.load(PILOT_UNITS[0], sources)
    assert not ctx.two_columns
    words = ctx.words(19)
    assert words == ctx.words(19) and any(word.text == "Classification" for word in words)
    assert all(0 <= word.x0 < word.x1 <= 612 and 0 <= word.top < word.bottom <= 792 for word in words)
