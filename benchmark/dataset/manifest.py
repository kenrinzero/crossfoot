"""manifest.json of the dataset repository, and the frozen baseline's facts.

The manifest lists what the build used and what it wrote: the corpus and tool
commits, package versions, the baseline's fingerprints, every unit with the
SHA-256 of its source, images and unit file, every Parquet file and the
checks. It holds no time stamps, so a rebuild of the same checkout gives the
same bytes.
"""

from __future__ import annotations

import json
import platform
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from . import common

PACKAGES = ("pdfplumber", "pypdfium2", "pillow", "pyarrow", "docling-core")
RUN_SPLITS = ("validation", "test")
# Files whose SHA-256 the freeze recorded; the manifest also gives their SHA-256 now.
FROZEN_FILES = ("benchmark/granite_adapter.py", "benchmark/scorer.py", "benchmark/text.py")


def build_system() -> str:
    """Operating system name and release (for example, 'Windows 11'), without build numbers."""
    return " ".join(part for part in (platform.system(), platform.release()) if part)


def package_versions() -> dict:
    out = {"python": ".".join(str(part) for part in sys.version_info[:3])}
    for name in PACKAGES:
        try:
            out[name] = version(name)
        except PackageNotFoundError:
            out[name] = None
    return out


def changed_files(status_lines) -> list[dict]:
    """The tool checkout's uncommitted changes (``git status --porcelain`` lines) with each file's SHA-256.

    A line is two status characters, a blank and the path. The caller strips the
    whole output, so the first line can arrive without its leading blank
    (``M path`` for `` M path``); the blank is put back here.
    """
    out = []
    for line in status_lines:
        if len(line) > 2 and line[2] != " ":
            line = " " + line
        path = line[3:].strip().strip('"')
        file = common.ROOT / path
        out.append({"status": line[:2].strip(), "path": path,
                    "sha256": common.sha256(file.read_bytes()) if file.is_file() else None})
    return out


def _freeze(split: str) -> tuple[dict, bytes]:
    data = (common.RESULTS / split / "freeze.json").read_bytes()
    return json.loads(data), data


def baseline_facts() -> dict:
    """What the card says about the frozen baseline, read from the runs' freeze.json files."""
    from .predictions import ADAPTER_REVISION

    freezes = {split: _freeze(split)[0] for split in RUN_SPLITS}
    first = freezes["validation"]
    for key in ("model", "model_revision", "instruction", "commit"):
        if len({freeze[key] for freeze in freezes.values()}) != 1:
            raise ValueError(f"The two baseline runs name different values for {key}")
    return {
        "model": first["model"], "model_revision": first["model_revision"], "instruction": first["instruction"],
        "adapter_revision": ADAPTER_REVISION, "exporter_commit": first["commit"],
        "scorer_sha256": first["hashes"]["benchmark/scorer.py"],
        "uv_lock_sha256": sorted({freeze["hashes"]["uv.lock"] for freeze in freezes.values()}),
        "frozen_dates": {split: freeze["written"][:10] for split, freeze in freezes.items()},
    }


def baseline_fingerprints() -> dict:
    """The fingerprints of both saved runs, and the files they name as they are now."""
    runs = {}
    for split in RUN_SPLITS:
        freeze, data = _freeze(split)
        runs[split] = {
            "freeze_sha256": common.sha256(data), "written": freeze["written"], "commit": freeze["commit"],
            "model": freeze["model"], "model_revision": freeze["model_revision"],
            "instruction": freeze["instruction"], "decoding": freeze["decoding"], "hashes": freeze["hashes"],
            "inference_script_sha256": freeze["inference_script_sha256"],
            "adapter_revision": freeze.get("adapter_revision", 6),
        }
    return {
        "system": "granite-docling-258m+adapter-rev6",
        "runs": runs,
        "scores_json_sha256": common.sha256((common.RESULTS / "scores.json").read_bytes()),
        "files_now": {path: common.sha256((common.ROOT / path).read_bytes()) for path in FROZEN_FILES},
    }


def _check_entry(check: dict) -> dict:
    return {key: value for key, value in check.items() if key != "seconds"}


def build(provenance: dict, unit_records, files: dict, checks_report: dict, dataset_revision) -> dict:
    """The manifest document. ``files`` maps each Parquet file's repository path to {records, bytes, sha256}."""
    units = []
    for record in unit_records:
        units.append({
            "table_id": record["table_id"], "split": record["split"], "partition": record["partition"],
            "export_status": record["export_status"], "source_path": record["source_path"],
            "source_sha256": record["source_sha256"],
            "images_sha256": [region["sha256"] for region in record["regions"]],
            "unit_sha256": record["reference_unit_sha256"],
        })
    return {
        "dataset": "kenrinzero/crossfoot",
        "corpus": {"commit": provenance["corpus_commit"], "release": provenance["corpus_release"],
                   "release_commit": common.CORPUS_RELEASE_COMMIT},
        "tools": {"checkout_commit": provenance["tool_checkout_commit"],
                  "working_tree_changes": changed_files(provenance["tool_working_tree_changes"]),
                  "uv_lock_sha256": provenance["uv_lock_sha256"]},
        "system": provenance.get("system") or build_system(),
        "packages": package_versions(),
        "dataset_revision_in_predictions": dataset_revision,
        "baseline": baseline_fingerprints(),
        "files": [{"path": path, **info} for path, info in files.items()],
        "checks": {"passed": checks_report["passed"],
                   "checks": [_check_entry(check) for check in checks_report["checks"]]},
        "units": units,
    }


def dumps(document: dict) -> bytes:
    """The manifest as UTF-8 JSON bytes with LF newlines and a final newline."""
    return (json.dumps(document, ensure_ascii=False, indent=1, allow_nan=False) + "\n").encode("utf-8")


def write(document: dict, path: Path) -> dict:
    data = dumps(document)
    Path(path).write_bytes(data)
    return {"bytes": len(data), "sha256": common.sha256(data)}
