"""Export and score two development examples from the June Treasury statement."""

import argparse
import hashlib
import json
import subprocess
import tempfile
from importlib.metadata import version
from pathlib import Path

from tools.sourcecheck import ROOT, Sources

from .regions import PILOT_UNITS, render_unit
from .scorer import score_unit


CORPUS_SHA = "1d5ff8f3bbc8e9a7f067ee7f768fe76d42759215"
SCHEDULE_E = "treasury-mts/2026-06-table6-schedule-e-guaranteed"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def provenance():
    frozen = ("reconcile.py", "schema", "tables", "sources")
    if git("diff", "--name-only", CORPUS_SHA, "--", *frozen) or git(
        "ls-files", "--others", "--exclude-standard", "--", *frozen
    ):
        raise ValueError(f"Corpus files differ from {CORPUS_SHA}")
    tool_paths = ("benchmark", "tools/sourcecheck.py", "tools/sourcecheck-exceptions.json",
                  "pyproject.toml", "uv.lock")
    return {
        "corpus_commit": CORPUS_SHA,
        "corpus_release": "v1.1.0",
        "tool_checkout_commit": git("rev-parse", "HEAD"),
        "tool_working_tree_changes": git("status", "--porcelain", "--untracked-files=all",
                                          "--", *tool_paths).splitlines(),
        "uv_lock_sha256": hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest(),
        "packages": {name: version(name) for name in ("pdfplumber", "pypdfium2", "pillow")},
    }


def june_source(path):
    # The pilot uses a single PDF. Its ledger row provides the public URL and hash.
    prefix = f"| `{path}` |"
    ledger = (ROOT / "sources/SOURCES.md").read_text(encoding="utf-8").splitlines()
    row, = [line for line in ledger if line.startswith(prefix)]
    _, _, size, origin, digest, _ = row.split("|")
    data = (ROOT / path).read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    if len(data) != int(size) or sha != digest.strip(" `"):
        raise ValueError(f"Source differs from ledger: {path}")
    return {"path": path, "url": "https://" + origin.split()[0], "sha256": sha}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def export_pilot(destination):
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError(f"Choose a new output directory: {destination}")
    manifest = provenance()
    manifest.update(split="development", dpi=150, units=[])
    scores = {}
    sources = Sources()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        bundle = Path(temp) / "pilot"
        for table_id in PILOT_UNITS:
            path = ROOT / "tables" / f"{table_id}.cells.json"
            original = path.read_bytes()
            unit = json.loads(original)
            source = unit["source"]
            input_dir = bundle / "inputs" / table_id
            input_dir.mkdir(parents=True)
            regions = render_unit(path, input_dir, dpi=manifest["dpi"], sources=sources)
            images = [region["image"] for region in regions]
            description = source["table"]
            if source["title"] not in description:
                description += f" ({source['title']})"
            write_json(input_dir / "input.json", {
                "table_id": table_id, "images": images,
                "instruction": (
                    f"Transcribe {description}, {source['period']}. "
                    "Return each number with its published row and column index. "
                    "Remove thousands separators and write parenthesized amounts as negatives. "
                    "Leave dots, dashes and (**) empty."
                ),
                "rows": unit["rows"], "columns": unit["columns"],
            })
            reference = bundle / "references" / f"{table_id}.cells.json"
            reference.parent.mkdir(parents=True, exist_ok=True)
            reference.write_bytes(original)
            manifest["units"].append({
                "table_id": table_id, "source": june_source(source["path"]),
                "input": (input_dir / "input.json").relative_to(bundle).as_posix(),
                "reference": reference.relative_to(bundle).as_posix(),
                "regions": regions,
            })
            exact = [{key: cell[key] for key in ("row", "col", "value")} for cell in unit["cells"]]
            scores[table_id] = {"reference_copy": score_unit(unit, exact)}
            if table_id == SCHEDULE_E:
                edited = [dict(entry, value="3034") if (entry["row"], entry["col"]) == (39, 3)
                          else entry for entry in exact]
                scores[table_id]["r39c3_changed_to_3034"] = score_unit(unit, edited)
        write_json(bundle / "manifest.json", manifest)
        write_json(bundle / "controls.json", scores)
        bundle.rename(destination)
    return scores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="new directory for the pilot bundle")
    args = parser.parse_args()
    scores = export_pilot(args.destination)
    for table_id, controls in scores.items():
        for name, result in controls.items():
            print(f"{table_id} {name}: {result['matches']}/{result['positions']} positions, "
                  f"{result['relations_violated']} violated relations")


if __name__ == "__main__":
    main()
