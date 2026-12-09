"""Place with adapter revision 6 and score once (CPU only). Adapted from the September replay."""
import importlib.util, json, sys, traceback
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
from benchmark.scorer import score_unit  # noqa: E402

spec = importlib.util.spec_from_file_location("adapter_rev6", REPO / "benchmark/granite_adapter.py")
mod = importlib.util.module_from_spec(spec); sys.modules["adapter_rev6"] = mod; spec.loader.exec_module(mod)

freeze = json.loads((HERE / "freeze.json").read_bytes())
units = {u["table_id"]: u for u in json.loads((HERE / "units.json").read_bytes())}
export_failed = {}
for line in (HERE / "export-failures.json").read_text().splitlines() if (HERE / "export-failures.json").exists() else []:
    pass
failures = json.loads((HERE / "export-failures.json").read_bytes())
out = HERE / "placed-rev6"
records = []
for split, ids in freeze["units"].items():
    for tid in ids:
        ref = json.loads((REPO / "tables" / f"{tid}.cells.json").read_bytes())
        rec = {"table_id": tid, "split": split}
        u = units.get(tid)
        pred = None
        if u is None:
            rec.update(exported=False, failure=failures.get(tid, "no exporter"), images=0, cut_off=None, layout=None)
        else:
            rec.update(exported=True, failure=None, layout=u["layout"] or split, images=len(u["images"]))
            cuts = []
            for i in u["images"]:
                p = HERE / "raw" / (Path(i).stem + ".json")
                cuts.append(json.loads(p.read_bytes())["finish"] != "eos" if p.exists() else "no_output")
            rec["cut_off"] = any(c is True for c in cuts)
            rec["images_without_output"] = sum(1 for c in cuts if c == "no_output")
            inp = Path(u["bundle"]) / u["input"]
            if not inp.is_absolute():
                inp = REPO / inp
            try:
                mod.adapt(inp, HERE / "raw", out)
                pred = json.loads((out / "predictions" / f"{tid}.json").read_bytes())
                diag = json.loads((out / "alignment" / f"{tid}.json").read_bytes())
                rec["matched_rows"] = diag["matched_rows"]; rec["requested_rows"] = diag["requested_rows"]
                rec["rules"] = dict(Counter(p["column_placement"]["rule"] for p in diag["placements"]))
                rec["ambiguous_rows"] = diag.get("ambiguous_rows")
            except Exception as exc:
                rec["adapter_error"] = f"{type(exc).__name__}: {exc}"
                pred = None
        s = score_unit(ref, pred)
        rec.update(correct=s["matches"], wrong=s["wrong"], missing=s["missing"], extra=s["extra"],
                   invalid=s["invalid_values"], reference_cells=s["matches"] + s["wrong"] + s["missing"],
                   relations_passed=s["relations_passed"], relations_violated=s["relations_violated"],
                   relations_unevaluable=s["relations_unevaluable"])
        records.append(rec)
(HERE / "results.json").write_bytes((json.dumps({"units": records}, indent=1) + "\n").encode())
print(len(records))
