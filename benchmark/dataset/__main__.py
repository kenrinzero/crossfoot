"""Build the Crossfoot Hugging Face dataset into a local folder. Nothing is uploaded.

    uv run --locked --group benchmark --group baseline python -m benchmark.dataset DEST
        [--reuse-bundles] [--dataset-revision REV]

Steps: check that the corpus equals the pinned commit; export the page images of
every unit into DEST/bundles (about three minutes, needs the pinned browser for
the HTML units); build the 661 unit records and the 336 prediction records; run
the acceptance checks and write DEST/checks.json; write the Dataset Card and
manifest.json. DEST/repo is what would be uploaded. It is written into
DEST/.repo-incomplete first and renamed at the end, so a stopped run never
leaves a half-written DEST/repo.

--reuse-bundles skips the export and uses the bundles of an earlier run in
DEST/bundles (remove DEST/repo first). --dataset-revision fills the predictions'
dataset_revision; leave it out for a local build.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

REPO = "repo"
INCOMPLETE = ".repo-incomplete"


class BuildError(Exception):
    """A step found something wrong; the message says what."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise BuildError(message)


def _count(values) -> dict:
    out: dict = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return out


def _verify_counts(index: dict, unit_records: list, prediction_records: list) -> None:
    """The fixed counts of this edition: 661 units, 336 predictions, statuses 650 / 4 / 7."""
    from . import bundles, common

    _require(index["counts"] == bundles.EXPECTED_STATUSES,
             f"Export statuses {index['counts']}, expected {bundles.EXPECTED_STATUSES}")
    _require(len(unit_records) == common.EXPECTED_UNITS,
             f"{len(unit_records)} unit records, expected {common.EXPECTED_UNITS}")
    splits = _count(record["split"] for record in unit_records)
    _require(splits == common.EXPECTED_SPLIT_UNITS, f"Unit records per split {splits}, "
             f"expected {common.EXPECTED_SPLIT_UNITS}")
    statuses = _count(record["export_status"] for record in unit_records)
    _require(statuses == bundles.EXPECTED_STATUSES, f"Unit record statuses {statuses}")
    expected_predictions = {split: common.EXPECTED_SPLIT_UNITS[split] for split in ("validation", "test")}
    got = _count(record["split"] for record in prediction_records)
    _require(got == expected_predictions, f"Prediction records per split {got}, expected {expected_predictions}")

    by_id = {record["table_id"]: record for record in unit_records}
    for prediction in prediction_records:
        unit = by_id[prediction["table_id"]]
        _require(unit["split"] == prediction["split"], f"{prediction['table_id']}: split differs")
        exported = unit["export_status"] == "exported"
        _require(exported == (prediction["status"] != "not_exported"),
                 f"{prediction['table_id']}: export status {unit['export_status']}, prediction {prediction['status']}")
        if exported:
            images = [image["image_sha256"] for image in prediction["images"]]
            dataset = [region["sha256"] for region in unit["regions"]]
            _require(images == dataset, f"{prediction['table_id']}: the images the baseline ran on differ "
                                        "from the dataset's images")


def _plain_size(size: int) -> str:
    return f"{size / 1048576:.1f} MiB" if size >= 1048576 else f"{size / 1024:.0f} KiB"


def build(dest: Path, reuse_bundles: bool, dataset_revision, log=print) -> dict:
    """Run every step. Returns the stage times and file sizes; raises BuildError on a problem."""
    from benchmark import pilot

    from . import bundles, card, checks, common, manifest, predictions, units

    dest = Path(dest).resolve()
    repo, work = dest / REPO, dest / INCOMPLETE
    _require(not repo.exists(), f"{repo} exists already. Choose a new DEST, or remove that folder first.")
    if reuse_bundles:
        _require((dest / bundles.BUNDLES).is_dir(), f"--reuse-bundles needs {dest / bundles.BUNDLES}")
    else:
        _require(not (dest / bundles.BUNDLES).exists(),
                 f"{dest / bundles.BUNDLES} exists. Use --reuse-bundles to build from it, or choose a new DEST.")
    times = {}

    started = time.perf_counter()
    try:
        provenance = pilot.provenance()
    except ValueError as error:
        raise BuildError(f"{error}. The dataset is built only from the pinned corpus.") from None
    provenance["corpus_release_commit"] = common.CORPUS_RELEASE_COMMIT
    provenance["system"] = manifest.build_system()
    provenance["dataset_revision"] = dataset_revision
    times["provenance"] = time.perf_counter() - started

    started = time.perf_counter()
    if reuse_bundles:
        log(f"Using the bundles in {dest / bundles.BUNDLES}")
    else:
        log(f"Exporting every unit into {dest / bundles.BUNDLES} (about three minutes)")
        bundles.export_all(dest, log=lambda line: log(line) if line.startswith("bundle ") else None)
    index = bundles.load_index(dest)
    times["bundles"] = time.perf_counter() - started

    if work.exists():
        log(f"Removing the unfinished folder of an earlier run: {work}")
        shutil.rmtree(work)
    work.mkdir(parents=True)

    started = time.perf_counter()
    unit_records = units.build_records(index)
    unit_files = units.write(unit_records, work)
    files = {f"data/{info['file']}": {key: info[key] for key in ("records", "bytes", "sha256")}
             for info in unit_files.values()}
    times["units"] = time.perf_counter() - started

    started = time.perf_counter()
    prediction_records = predictions.build_records(dataset_revision)
    for path, info in predictions.write(prediction_records, work).items():
        files[path] = {key: info[key] for key in ("records", "bytes", "sha256")}
    times["predictions"] = time.perf_counter() - started

    _verify_counts(index, unit_records, prediction_records)

    started = time.perf_counter()
    report = checks.run_all(bundles.bundle_dirs(dest), log=log)
    (dest / "checks.json").write_bytes(
        (json.dumps(report, ensure_ascii=False, indent=1, allow_nan=False) + "\n").encode("utf-8"))
    times["checks"] = time.perf_counter() - started
    if not report["passed"]:
        try:
            checks.require(report)
        except SystemExit as stop:
            raise BuildError(str(stop)) from None

    started = time.perf_counter()
    summary = predictions.summary(prediction_records)
    results = {
        "summary": summary,
        "summary_with_images": predictions.summary(
            [record for record in prediction_records if record["status"] != predictions.STATUS_NOT_EXPORTED]),
        "statuses": _count(record["status"] for record in prediction_records),
        "baseline": manifest.baseline_facts(),
    }
    documented = {name for _, columns in card.COLUMN_GROUPS for name, _ in columns}
    _require(documented == set(units.COLUMNS), "The card's column list differs from the unit records' columns: "
             f"{sorted(documented ^ set(units.COLUMNS))}")
    text = card.render(card.units_summary(unit_records), results, report, provenance, files)
    (work / "README.md").write_bytes(text.encode("utf-8"))
    document = manifest.build(provenance, unit_records, files, report, dataset_revision)
    manifest_info = manifest.write(document, work / "manifest.json")
    times["card and manifest"] = time.perf_counter() - started

    work.rename(repo)
    sizes = {path: info["bytes"] for path, info in files.items()}
    sizes["manifest.json"] = manifest_info["bytes"]
    sizes["README.md"] = len(text.encode("utf-8"))
    return {"times": times, "sizes": sizes, "repo": repo, "checks": dest / "checks.json",
            "units": len(unit_records), "predictions": len(prediction_records), "statuses": index["counts"],
            "summary": summary}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmark.dataset", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dest", type=Path, metavar="DEST", help="output folder; DEST/repo must not exist")
    parser.add_argument("--reuse-bundles", action="store_true",
                        help="use the export bundles already in DEST/bundles instead of exporting again")
    parser.add_argument("--dataset-revision", default=None, metavar="REV",
                        help="the Hub revision that holds the inputs, written into every prediction record")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    try:
        result = build(args.dest, args.reuse_bundles, args.dataset_revision)
    except BuildError as error:
        print(f"Build stopped: {error}", file=sys.stderr)
        return 1
    print()
    print(f"Built {result['units']} unit records ({result['statuses']['exported']} with images, "
          f"{result['statuses']['export_failed']} export failed, {result['statuses']['no_exporter']} without "
          f"exporter) and {result['predictions']} prediction records. All checks passed.")
    test = result["summary"]["test"]
    print(f"Baseline test accuracy: {test['matches']:,} of {test['positions']:,} positions.")
    print("Time per stage: " + ", ".join(f"{name} {seconds:.0f} s" for name, seconds in result["times"].items())
          + f"; total {time.perf_counter() - started:.0f} s.")
    print(f"Files in {result['repo']}:")
    for path, size in result["sizes"].items():
        print(f"  {path}  {_plain_size(size)}")
    print(f"Check report: {result['checks']}")
    print("Nothing was uploaded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
