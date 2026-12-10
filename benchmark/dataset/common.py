"""Facts every stage of the dataset build shares: splits, partitions, the source ledger.

Standard library only, so that the prediction records and the checks can be
built and tested without the PDF and image packages.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
TABLES = ROOT / "tables"
RESULTS = ROOT / "benchmark" / "results" / "granite-docling-258m"

# The corpus this edition is built from. benchmark.pilot.provenance() refuses to
# export when reconcile.py, schema/, tables/ or sources/ differ from this commit.
CORPUS_COMMIT = "1d5ff8f3bbc8e9a7f067ee7f768fe76d42759215"
CORPUS_RELEASE = "v1.1.0"
CORPUS_RELEASE_COMMIT = "1fbf7ea84317f7f29a8c8b9b805323d250b2401e"

TREASURY = "treasury-mts"
SPLITS = ("development", "validation", "test")
DEVELOPMENT_MONTHS = ("2026-05", "2026-06", "2026-07", "2026-08")
VALIDATION_MONTH = "2026-09"
TEST_MONTH = "2026-10"
HELD_OUT_FAMILIES = ("census-p60", "omb", "sec-10k", "bls-cpi", "fec")

# Partition name -> units it must hold. The order is the record order inside a split.
EXPECTED_PARTITION_UNITS = {
    "treasury-2026-05": 85, "treasury-2026-06": 80, "treasury-2026-07": 80, "treasury-2026-08": 80,
    "treasury-2026-09": 80, "treasury-2026-10": 80,
    "census-p60": 91, "omb": 55, "sec-10k": 12, "bls-cpi": 7, "fec": 11,
}
PARTITIONS = tuple(EXPECTED_PARTITION_UNITS)
EXPECTED_SPLIT_UNITS = {"development": 325, "validation": 80, "test": 256}
EXPECTED_UNITS = 661

# The seven FEC units no exporter covers. The four popular-vote composites
# (capstone a to d) are exported by benchmark.fec.
FEC_WITHOUT_EXPORTER = (
    "fec/2024-presidential-general-electoral",
    "fec/2024-presidential-general-popular-block-1",
    "fec/2024-presidential-general-popular-block-2",
    "fec/2024-presidential-general-popular-block-3a",
    "fec/2024-presidential-general-popular-block-3b",
    "fec/2024-presidential-general-popular-block-4",
    "fec/2024-presidential-general-popular-block-5",
)
NO_EXPORTER_MESSAGE = "this FEC unit has no exporter"

_TREASURY_ID = re.compile(rf"^{TREASURY}/(\d{{4}}-\d{{2}})-[a-z0-9-]+$")
_URL = re.compile(r"^https://[A-Za-z0-9.-]+/[^\s()\[\]<>]+$")
_MARKDOWN_LINK = re.compile(r"\]\((https://[^)\s]+)\)")
_EDGAR_BASE = re.compile(r"(sec\.gov/Archives/edgar/data/\d+/(\d+)/)R\d+\.htm")
_EDGAR_REFERENCE = re.compile(r"(?:\((\d{10}-\d{2}-\d{6})\))?,\s*(R\d+\.htm)")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_text(value) -> str:
    """JSON text with a fixed key order, for values stored inside a record."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def corpus_ids() -> list[str]:
    """Every table id of the corpus, sorted."""
    return sorted(
        f"{path.parent.name}/{path.name.removesuffix('.cells.json')}"
        for path in TABLES.glob("*/*.cells.json")
    )


def unit_path(table_id: str) -> Path:
    return TABLES / f"{table_id}.cells.json"


def family_of(table_id: str) -> str:
    return table_id.split("/", 1)[0]


def statement_month(table_id: str) -> str | None:
    """YYYY-MM of a Treasury unit, from its id; None for the other families."""
    if family_of(table_id) != TREASURY:
        return None
    match = _TREASURY_ID.match(table_id)
    if not match:
        raise ValueError(f"Not a {TREASURY} table id: {table_id!r}")
    return match.group(1)


def partition_of(table_id: str) -> str:
    """The partition a unit is reported under: its Treasury month or its family."""
    month = statement_month(table_id)
    partition = f"treasury-{month}" if month else family_of(table_id)
    if partition not in EXPECTED_PARTITION_UNITS:
        raise ValueError(f"No partition covers {table_id!r}")
    return partition


def split_of(table_id: str) -> str:
    """development (Treasury May to August), validation (September) or test."""
    month = statement_month(table_id)
    if month in DEVELOPMENT_MONTHS:
        return "development"
    if month == VALIDATION_MONTH:
        return "validation"
    if month == TEST_MONTH or family_of(table_id) in HELD_OUT_FAMILIES:
        return "test"
    raise ValueError(f"No split covers {table_id!r}")


def sort_key(table_id: str) -> tuple:
    """Record order: split, then partition, then table id."""
    return (SPLITS.index(split_of(table_id)), PARTITIONS.index(partition_of(table_id)), table_id)


def rights(source_path: str) -> str:
    """Reuse terms of one source document, in the words of the repository's ledger."""
    name = Path(source_path).name
    if source_path.startswith("sources/sec-10k/"):
        filer = {"aapl": "Apple Inc.", "msft": "Microsoft Corporation"}[name.split("-", 1)[0]]
        return (f"Public filing with the US Securities and Exchange Commission (Form 10-K of {filer}), "
                "in EDGAR's rendering. A public record; the filer's document, not covered by Crossfoot's MIT licence.")
    return ("US government publication. The Crossfoot source ledger records US government material "
            "as public domain. Not covered by Crossfoot's MIT licence.")


def ledger() -> dict[str, dict]:
    """sources/SOURCES.md as {path: {path, url, sha256, bytes}}, each row checked against its file.

    Reads the web address from three row forms: a bare address, a Markdown
    link, and an EDGAR row that says "same accession" and names only its R page.
    """
    rows = []
    for line in (ROOT / "sources" / "SOURCES.md").read_text(encoding="utf-8").splitlines():
        if not line.startswith("| `sources/"):
            continue
        cells = line.split("|")
        # | path | bytes | origin (may itself contain "|") | sha256 |
        rows.append((cells[1].strip(" `"), int(cells[2]), "|".join(cells[3:-2]).strip(), cells[-2].strip(" `")))
    bases_by_accession, bases_by_filing = {}, {}
    for path, _, origin, _ in rows:
        match = _EDGAR_BASE.search(origin)
        if match:
            bases_by_accession[match.group(2)] = match.group(1)
            bases_by_filing["-".join(Path(path).name.split("-")[:2])] = match.group(1)
    out = {}
    for path, size, origin, digest in rows:
        data = (ROOT / path).read_bytes()
        if len(data) != size or sha256(data) != digest:
            raise ValueError(f"Source differs from ledger: {path}")
        link = _MARKDOWN_LINK.search(origin)
        if link:
            url = link.group(1)
        elif "same accession" in origin:
            reference = _EDGAR_REFERENCE.search(origin)
            if not reference:
                raise ValueError(f"Cannot read the EDGAR page from the ledger row of {path}")
            base = (bases_by_accession.get(reference.group(1).replace("-", "")) if reference.group(1)
                    else bases_by_filing.get("-".join(Path(path).name.split("-")[:2])))
            if not base:
                raise ValueError(f"Cannot find the EDGAR filing address for {path}")
            url = "https://" + base + reference.group(2)
        else:
            url = "https://" + origin.removeprefix("EDGAR:").split()[0]
        if not _URL.match(url):
            raise ValueError(f"Ledger row of {path} gives no usable web address: {url!r}")
        if path in out:
            raise ValueError(f"Two ledger rows for {path}")
        out[path] = {"path": path, "url": url, "sha256": digest, "bytes": size}
    return out
