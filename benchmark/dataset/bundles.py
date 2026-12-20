"""Stage 1 of the dataset build: export the page images of every unit.

Every unit is exported through the repository's existing exporters (the same
code that made the images the baseline model ran on) into its own bundle folder
under DEST/bundles/. The index then says, for each of the 661 units, whether it
was exported, whether its export failed (and why), or whether no exporter
covers it.

    export_all(dest)   writes DEST/bundles/ and returns the index
    load_index(dest)   reads the index again from bundles written earlier
    bundle_dirs(dest)  the bundle folders, for the checks stage
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from . import common


BUNDLES = "bundles"
INCOMPLETE = ".bundles-incomplete"
EXPORT = "benchmark.export"
FEC = "benchmark.fec"
HTML = "benchmark.html_export"
STATUSES = ("exported", "export_failed", "no_exporter")
EXPECTED_STATUSES = {"exported": 650, "export_failed": 4, "no_exporter": 7}
FEC_PARTS = ("a", "b", "c", "d")
HTML_FAMILIES = ("sec-10k", "bls-cpi")


def html_bundle_name(table_id: str) -> str:
    """html-<family>-<slug>, the bundle folder of one SEC or BLS unit."""
    family, slug = table_id.split("/", 1)
    return f"html-{family}-{slug}"


def plan() -> list[dict]:
    """Every bundle to write, in a fixed order: name, exporter and what it covers.

    Only names and arguments; no file is read here apart from the list of unit files.
    """
    bundles = [
        {"name": "treasury-development", "exporter": EXPORT, "split": "development", "months": [],
         "layout_names": "tables"},
        {"name": "treasury-2026-09", "exporter": EXPORT, "split": "held-out", "months": ["2026-09"],
         "layout_names": "tables"},
        {"name": "treasury-2026-10", "exporter": EXPORT, "split": "held-out", "months": ["2026-10"],
         "layout_names": "tables"},
        {"name": "census-p60", "exporter": EXPORT, "split": "census-p60", "months": [],
         "layout_names": ["census_p60"]},
        {"name": "omb", "exporter": EXPORT, "split": "omb", "months": [], "layout_names": ["omb"]},
    ]
    bundles += [{"name": f"fec-{part}", "exporter": FEC, "part": part} for part in FEC_PARTS]
    for table_id in common.corpus_ids():
        if common.family_of(table_id) in HTML_FAMILIES:
            bundles.append({"name": html_bundle_name(table_id), "exporter": HTML, "table_id": table_id})
    return bundles


def _write_bundle(spec: dict, path: Path, layouts, log) -> None:
    if spec["exporter"] == EXPORT:
        from benchmark import export

        names = spec["layout_names"]
        if names == "tables":
            names = [name for name in layouts if name.startswith("table")]
        table_ids = export.select_units(layouts, layout_names=names, months=spec["months"], split=spec["split"])
        export.export_bundle(path, table_ids, split=spec["split"], layouts=layouts, keep_going=True, log=log)
    elif spec["exporter"] == FEC:
        from benchmark import fec

        fec.export(path, spec["part"])
        log(f"ok {fec.PREFIX}{spec['part']} [fec]")
    elif spec["exporter"] == HTML:
        from benchmark import html_export

        html_export.export(path, spec["table_id"])
        log(f"ok {spec['table_id']} [html]")
    else:
        raise ValueError(f"Unknown exporter {spec['exporter']!r}")


def _edition_layouts():
    """Reproduce the published inputs, including the original Schedule E export failure."""
    from benchmark import export
    from benchmark.layouts import table6

    layouts = export.discover_layouts()
    layouts["table6"] = replace(layouts["table6"], locate=table6.locate_frozen,
                                description=table6.FROZEN_DESCRIPTION)
    return layouts


def export_all(dest: Path, log=print) -> dict:
    """Export every unit into DEST/bundles/ and return the index (see load_index).

    Refuses to run when DEST/bundles/ already exists, so earlier images are never
    overwritten. The bundles are written into DEST/.bundles-incomplete/ first and
    renamed to DEST/bundles/ only when every bundle is written; if the run stops
    on an error, that folder is left for inspection and must be removed by hand
    before the next run.
    """
    dest = Path(dest).resolve()
    final, work = dest / BUNDLES, dest / INCOMPLETE
    for path in (final, work):
        if path.exists():
            raise FileExistsError(f"Choose a new output directory or remove the old one first: {path}")
    layouts = _edition_layouts()
    work.mkdir(parents=True)
    for spec in plan():
        log(f"bundle {spec['name']} ({spec['exporter']})")
        _write_bundle(spec, work / spec["name"], layouts, log)
    work.rename(final)
    index = load_index(dest)
    counts = index["counts"]
    log(f"{counts['exported']} exported, {counts['export_failed']} export failed, "
        f"{counts['no_exporter']} without exporter")
    return index


def bundle_dirs(dest: Path) -> list[Path]:
    """The bundle folders under DEST/bundles/, in the order of plan()."""
    root = Path(dest).resolve() / BUNDLES
    if not root.is_dir():
        raise FileNotFoundError(f"No bundles folder: {root}")
    expected = [spec["name"] for spec in plan()]
    found = sorted(path.name for path in root.iterdir())
    if sorted(expected) != found:
        raise ValueError(f"Bundles under {root} differ from the plan: "
                         f"missing {sorted(set(expected) - set(found))}, unknown {sorted(set(found) - set(expected))}")
    return [root / name for name in expected]


def _read_json(path: Path):
    return json.loads(path.read_bytes())


def read_bundle(path: Path, exporter: str) -> tuple[dict, list[dict]]:
    """One bundle's description and the index entries of the units it holds."""
    path = Path(path).resolve()
    manifest = _read_json(path / "manifest.json")
    fields = {key: value for key, value in manifest.items() if key not in ("units", "failed_units")}
    base = {"bundle": path.name, "bundle_path": str(path), "exporter": exporter, "bundle_manifest": fields}
    entries = [dict(base, table_id=unit["table_id"], status="exported", message=None,
                    layout=unit.get("layout"), unit=unit) for unit in manifest["units"]]
    entries += [dict(base, table_id=failed["table_id"], status="export_failed", message=failed["error"],
                     layout=failed.get("layout"), unit=None) for failed in manifest.get("failed_units", [])]
    return {"name": path.name, "path": str(path), "exporter": exporter, "manifest": fields}, entries


def load_index(dest: Path) -> dict:
    """Read the index of every unit from bundles written by export_all.

    Returns {"bundles": [...], "units": {table_id: entry}, "counts": {status: n}}.
    Each unit entry holds: table_id, status (exported, export_failed or
    no_exporter), message (the failure, else None), bundle (folder name),
    bundle_path, exporter, layout, unit (the manifest's entry for the unit, else
    None) and bundle_manifest (the manifest's bundle-level fields).
    Raises if a corpus unit is covered by no bundle or by more than one.
    """
    specs = {spec["name"]: spec for spec in plan()}
    bundles, entries = [], {}

    def add(table_id, entry):
        if table_id in entries:
            raise ValueError(f"{table_id} is covered twice: {entries[table_id]['bundle']} and {entry['bundle']}")
        entries[table_id] = entry

    for path in bundle_dirs(dest):
        bundle, unit_entries = read_bundle(path, specs[path.name]["exporter"])
        bundles.append(bundle)
        for entry in unit_entries:
            add(entry["table_id"], entry)
    for table_id in common.FEC_WITHOUT_EXPORTER:
        add(table_id, {"table_id": table_id, "bundle": None, "bundle_path": None, "exporter": None,
                       "bundle_manifest": None, "status": "no_exporter", "message": common.NO_EXPORTER_MESSAGE,
                       "layout": None, "unit": None})
    corpus = common.corpus_ids()
    unknown = sorted(set(entries) - set(corpus))
    missing = sorted(set(corpus) - set(entries))
    if unknown or missing:
        raise ValueError(f"Bundles do not cover the corpus exactly: missing {missing}, unknown {unknown}")
    counts = {status: sum(entry["status"] == status for entry in entries.values()) for status in STATUSES}
    return {"bundles": bundles, "units": {table_id: entries[table_id] for table_id in corpus}, "counts": counts}

