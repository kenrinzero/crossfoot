"""Export units as image-benchmark bundles through layout plug-ins.

    python -m benchmark.export DEST --units treasury-mts/2026-07-table7-receipts-detail
    python -m benchmark.export DEST --layout table7 --months 2026-05 2026-06
    python -m benchmark.export DEST --split omb --units omb/<unit>

Only Treasury development-month units are exported unless --split names another
split. Census P60 and OMB units are exported only under --split census-p60 / omb.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import pkgutil
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from tools.sourcecheck import ROOT, Sources

from . import core, text
from .pilot import provenance
from .regions import PILOT_UNITS


FAMILY = "treasury-mts"
# Treasury splits by statement month.
SPLITS = {
    "development": ("2026-05", "2026-06", "2026-07", "2026-08"),
    "held-out": ("2026-09", "2026-10"),
}
TABLE_ID = re.compile(rf"^{FAMILY}/(\d{{4}}-\d{{2}})-[a-z0-9-]+$")
# Whole-family splits: every unit of the family, and nothing else, under the split of the same name.
FAMILY_SPLITS = {"census-p60": "census-p60", "omb": "omb"}
SPLIT_NAMES = tuple(SPLITS) + tuple(FAMILY_SPLITS.values())
ANY_ID = re.compile(r"^([a-z0-9-]+)/([A-Za-z0-9._-]+)$")


@dataclass(frozen=True)
class Layout:
    name: str
    handles: Callable[[str], bool]
    bands: Callable
    locate: Callable
    description: str
    free_boxes: bool = False
    rotation: Callable | None = None


PILOT_LAYOUT = Layout(
    "pilot", PILOT_UNITS.__contains__, core.pilot_bands, core.locate_rows,
    "June pilot rule: Classification header plus the unit's colon-terminated section heading "
    "(benchmark.core.header_and_section_bands). Used only when no plug-in claims the unit.",
)


def layout_from_module(name: str, module) -> Layout:
    for required in ("handles", "bands"):
        if not callable(getattr(module, required, None)):
            raise TypeError(f"Layout plug-in {name} must define a function {required}()")
    locate = getattr(module, "locate", core.locate_rows)
    description = getattr(module, "DESCRIPTION", None) or (module.__doc__ or "").strip()
    rotation = getattr(module, "rotation", None)
    if rotation is not None and not callable(rotation):
        raise TypeError(f"Layout plug-in {name}: rotation must be a function rotation(ctx, page)")
    return Layout(name, module.handles, module.bands, locate, description,
                  bool(getattr(module, "FREE_BOXES", False)), rotation)


def discover_layouts(package: str = "benchmark.layouts") -> dict[str, Layout]:
    """Import every module of the layouts package; key each Layout by its module name."""
    root = importlib.import_module(package)
    layouts = {}
    for info in sorted(pkgutil.iter_modules(root.__path__), key=lambda info: info.name):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{package}.{info.name}")
        layouts[info.name] = layout_from_module(info.name, module)
    return layouts


def layout_for(table_id: str, layouts: dict[str, Layout]) -> Layout:
    claims = [layout for layout in layouts.values() if layout.handles(table_id)]
    if len(claims) > 1:
        raise ValueError(f"{table_id} is claimed by several layouts: {[c.name for c in claims]}")
    if claims:
        return claims[0]
    if PILOT_LAYOUT.handles(table_id):
        return PILOT_LAYOUT
    raise ValueError(f"No layout plug-in handles {table_id}")


def split_of(table_id: str) -> str | None:
    """The split a unit belongs to, from its id alone (None when it belongs to none)."""
    match = ANY_ID.match(table_id)
    if not match:
        raise ValueError(f"Not a table id: {table_id!r}")
    family = match.group(1)
    if family in FAMILY_SPLITS:
        return FAMILY_SPLITS[family]
    if family == FAMILY:
        month = TABLE_ID.match(table_id)
        if not month:
            raise ValueError(f"Not a {FAMILY} table id: {table_id!r}")
        return next((name for name, months in SPLITS.items() if month.group(1) in months), None)
    raise ValueError(f"No split covers the {family} family: {table_id!r}")


def check_split(table_id: str, split: str = "development") -> str | None:
    """Refuse a unit outside the split by its id alone, before any file is read.

    Returns the statement month of a Treasury unit and None for a whole-family split.
    """
    if split not in SPLIT_NAMES:
        raise ValueError(f"Unknown split {split!r}; choose one of {sorted(SPLIT_NAMES)}")
    belongs = split_of(table_id)
    if belongs != split:
        raise PermissionError(f"{table_id} is outside the {split} split; refusing to export it")
    month = TABLE_ID.match(table_id)
    return month.group(1) if month else None


def family_of_split(split: str) -> str:
    return next((family for family, name in FAMILY_SPLITS.items() if name == split), FAMILY)


def select_units(layouts, *, units=(), layout_names=(), months=(), split="development") -> list[str]:
    """Table ids to export. Ids outside the split are refused by name before any unit file is opened."""
    if split not in SPLIT_NAMES:
        raise ValueError(f"Unknown split {split!r}; choose one of {sorted(SPLIT_NAMES)}")
    if months and split not in SPLITS:
        raise ValueError(f"--months applies to Treasury splits only, not {split}")
    for month in months:
        if month not in SPLITS.get(split, ()):
            raise PermissionError(f"Month {month} is outside the {split} split")
    chosen = list(units)
    for table_id in chosen:
        check_split(table_id, split)
    if layout_names:
        unknown = [name for name in layout_names if name not in layouts and name != PILOT_LAYOUT.name]
        if unknown:
            raise ValueError(f"Unknown layout(s) {unknown}; found {sorted(layouts)}")
        family = family_of_split(split)
        names = sorted(path.name.removesuffix(".cells.json") for path in (ROOT / "tables" / family).glob("*.cells.json"))
        for name in names:
            table_id = f"{family}/{name}"
            if not ANY_ID.match(table_id) or split_of(table_id) != split:
                continue
            if months and TABLE_ID.match(table_id).group(1) not in months:
                continue
            if layout_for_or_none(table_id, layouts) in layout_names and table_id not in chosen:
                chosen.append(table_id)
    for table_id in chosen:
        check_split(table_id, split)
    if len(set(chosen)) != len(chosen):
        raise ValueError("A unit is named twice")
    return chosen


def layout_for_or_none(table_id, layouts):
    try:
        return layout_for(table_id, layouts).name
    except ValueError:
        return None


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export_unit(table_id: str, layout: Layout, bundle: Path, *, sources=None, dpi: int = core.DPI) -> dict:
    """Render one unit into bundle/inputs/<table_id>/ and copy its reference. Returns its manifest entry."""
    ctx = core.UnitContext.load(table_id, sources)
    located = layout.locate(ctx)
    core.check_located(ctx, located)
    ctx.located = located
    input_dir = bundle / "inputs" / table_id
    regions = core.render_pages(ctx, input_dir, layout.bands, dpi=dpi,
                                free=layout.free_boxes, rotation=layout.rotation)
    input_path = input_dir / "input.json"
    core.write_json(input_path, core.input_document(ctx, [region["image"] for region in regions]))
    reference = bundle / "references" / f"{table_id}.cells.json"
    reference.parent.mkdir(parents=True, exist_ok=True)
    reference.write_bytes(ctx.path.read_bytes())
    return {
        "table_id": table_id, "layout": layout.name, "source": core.ledger_source(ctx.source["path"]),
        "input": input_path.relative_to(bundle).as_posix(), "input_sha256": sha(input_path),
        "reference": reference.relative_to(bundle).as_posix(), "reference_sha256": sha(reference),
        "regions": regions,
    }


def export_bundle(destination: Path, table_ids, *, split="development", layouts=None, keep_going=False,
                  dpi: int = core.DPI, log=print) -> dict:
    """Write a new bundle directory. A failed unit stops the run unless keep_going,
    in which case its files are removed and it is listed under failed_units."""
    for table_id in table_ids:
        check_split(table_id, split)
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(f"Choose a new output directory: {destination}")
    layouts = discover_layouts() if layouts is None else layouts
    chosen = {table_id: layout_for(table_id, layouts) for table_id in table_ids}
    manifest = provenance()
    manifest.update(split=split, dpi=dpi, layouts={}, units=[], failed_units=[])
    sources = Sources()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        bundle = Path(temp) / "bundle"
        bundle.mkdir()
        for table_id, layout in chosen.items():
            try:
                entry = export_unit(table_id, layout, bundle, sources=sources, dpi=dpi)
            except Exception as error:
                if not keep_going:
                    raise
                shutil.rmtree(bundle / "inputs" / table_id, ignore_errors=True)
                (bundle / "references" / f"{table_id}.cells.json").unlink(missing_ok=True)
                manifest["failed_units"].append({"table_id": table_id, "layout": layout.name,
                                                 "error": f"{type(error).__name__}: {error}"})
                log(f"FAILED {table_id} [{layout.name}]: {type(error).__name__}: {error}")
                continue
            manifest["layouts"][layout.name] = layout.description
            manifest["units"].append(entry)
            log(f"ok {table_id} [{layout.name}] " + ", ".join(
                f"p{r['page']} {r['mode']}" for r in entry["regions"]))
        # Two units with identical images, labels and instruction cannot be told apart.
        manifest["indistinguishable_units"] = text.indistinguishable([bundle])
        for group in manifest["indistinguishable_units"]:
            log("INDISTINGUISHABLE " + ", ".join(group))
        core.write_json(bundle / "manifest.json", manifest)
        bundle.rename(destination)
    return manifest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("destination", type=Path, help="new directory for the bundle")
    parser.add_argument("--units", nargs="+", default=[], metavar="TABLE_ID")
    parser.add_argument("--layout", nargs="+", default=[], metavar="NAME", help="every unit a layout handles")
    parser.add_argument("--months", nargs="+", default=[], metavar="YYYY-MM",
                        help="limit --layout to Treasury statement months")
    parser.add_argument("--split", default="development", choices=sorted(SPLIT_NAMES),
                        help="only units of this split are exported (default: development)")
    parser.add_argument("--keep-going", action="store_true", help="record a failed unit and continue")
    parser.add_argument("--list", action="store_true", help="print the selected units and their layouts, then stop")
    args = parser.parse_args(argv)
    if not args.units and not args.layout:
        parser.error("name --units or --layout")
    layouts = discover_layouts()
    table_ids = select_units(layouts, units=args.units, layout_names=args.layout, months=args.months,
                             split=args.split)
    if args.list:
        for table_id in table_ids:
            print(table_id, layout_for(table_id, layouts).name)
        return 0
    manifest = export_bundle(args.destination, table_ids, split=args.split, layouts=layouts,
                             keep_going=args.keep_going)
    print(f"{len(manifest['units'])} exported, {len(manifest['failed_units'])} failed, "
          f"{len(manifest['indistinguishable_units'])} indistinguishable group(s)")
    return 1 if manifest["failed_units"] or manifest["indistinguishable_units"] else 0


if __name__ == "__main__":
    sys.exit(main())
