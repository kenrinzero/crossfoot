"""Place and score the fresh sample under two adapter files (CPU only). Adapted from the rev6 replay script."""
import importlib.util, json, sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
from benchmark.scorer import score_unit  # noqa: E402

ADAPTERS = {"rev5": HERE / "adapter_rev5.py", "rev6": REPO / "benchmark/granite_adapter.py"}


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); sys.modules[name] = m; spec.loader.exec_module(m); return m


freeze = json.loads((HERE / "freeze.json").read_bytes())
mods = {n: load_module(f"adapter_{n}", p) for n, p in ADAPTERS.items()}
records = []
LAY=dict(l.split() for l in open(HERE/"list.txt").read().splitlines() if l.strip())
for tid in freeze["units"]:
    lay=LAY[tid]
    if True:
        ref = json.loads((REPO / "tables" / f"{tid}.cells.json").read_bytes())
        inp = HERE / "export/inputs" / tid / "input.json"
        rec = {"table_id": tid, "layout": lay}
        spec = json.loads(inp.read_bytes())
        rec["images"] = len(spec["images"])
        cut = [json.loads((HERE / "raw" / (Path(i).stem + ".json")).read_bytes())["finish"] != "eos" for i in spec["images"]]
        rec["cut_off"] = any(cut)
        for n, m in mods.items():
            out = HERE / f"placed-{n}"
            m.adapt(inp, HERE / "raw", out)
            pred = json.loads((out / "predictions" / f"{tid}.json").read_bytes())
            s = score_unit(ref, pred)
            diag = json.loads((out / "alignment" / f"{tid}.json").read_bytes())
            rec[n] = {"correct": s["matches"], "wrong": s["wrong"], "missing": s["missing"], "extra": s["extra"],
                      "invalid": s["invalid_values"], "reference_cells": s["matches"] + s["wrong"] + s["missing"],
                      "matched_rows": diag["matched_rows"], "requested_rows": diag["requested_rows"],
                      "relations_passed": s["relations_passed"], "relations_unevaluable": s["relations_unevaluable"],
                      "relations_violated": s["relations_violated"],
                      "rules": dict(Counter(p["column_placement"]["rule"] for p in diag["placements"])),
                      "ambiguous_rows": diag.get("ambiguous_rows"), "diag_keys": sorted(diag)}
        records.append(rec)
(HERE / "results.json").write_bytes((json.dumps({"units": records}, indent=1) + "\n").encode())
print(len(records))
