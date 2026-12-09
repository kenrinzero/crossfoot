"""Run the unchanged pilot inference script one unit at a time, sequentially; resumable.

Copied from the September driver. Changes: units come from units.json (several bundles),
absolute input paths, and a "page": null filled in for regions that carry no page (HTML bundles).
"""
import json, os, shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = r"C:/Users/kenrin/Documents/Codex/2026-12-03/hey/work/granite-258m-venv/Scripts/python.exe"
SCRIPT = r"C:/Users/kenrin/Documents/Codex/2026-12-03/hey/outputs/granite-258m-pilot/run_inference.py"
SNAPSHOT = r"C:/Users/kenrin/Documents/Codex/2026-12-03/hey/work/granite-258m-snapshot"

ORDER = ["october", "census-p60", "omb", "sec-10k", "bls-cpi", "fec"]
units = json.loads((HERE / "units.json").read_bytes())
units.sort(key=lambda u: ORDER.index(u["split"]))
env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
(HERE / "raw").mkdir(exist_ok=True)
failures = []
for u in units:
    short = u["table_id"].replace("/", "-")
    images = u["images"]
    bundle = Path(u["bundle"])
    if not bundle.is_absolute():
        bundle = HERE.parents[1] / bundle
    bm = json.loads((bundle / "manifest.json").read_bytes())
    unit = next(x for x in bm["units"] if x["table_id"] == u["table_id"])
    out = HERE / "infer" / short
    done = all((out / "raw" / (Path(i).stem + ".json")).exists() for i in images)
    if not done:
        pilot = out / "pilot"
        pilot.mkdir(parents=True, exist_ok=True)
        one = {k: v for k, v in bm.items() if k != "units"}
        regions = [{"page": None, **r} for r in unit["regions"]]
        one["units"] = [{**unit, "regions": regions, "input": str((bundle / unit["input"]).resolve()).replace("\\", "/")}]
        (pilot / "manifest.json").write_bytes((json.dumps(one, indent=2) + "\n").encode())
        print(f"=== {u['split']} {short} ({len(images)} images)", flush=True)
        with (out / "log.txt").open("a", encoding="utf-8") as log:
            proc = subprocess.run([PY, SCRIPT, "--pilot", str(pilot), "--out", str(out), "--snapshot", SNAPSHOT],
                                  env=env, stdout=log, stderr=subprocess.STDOUT)
        if proc.returncode != 0:
            tail = (out / "log.txt").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:]
            print(f"FAILED {short} rc={proc.returncode}: {tail}", flush=True)
            failures.append(tail[0] if tail else str(proc.returncode))
            if len(failures) >= 3 and len(set(failures[-3:])) == 1:
                sys.exit("three identical failures; stopping")
            continue
    for i in images:
        if not (out / "raw" / (Path(i).stem + ".json")).exists():
            continue
        for ext in (".txt", ".json"):
            shutil.copy2(out / "raw" / (Path(i).stem + ext), HERE / "raw" / (Path(i).stem + ext))
        rec = json.loads((out / "raw" / (Path(i).stem + ".json")).read_bytes())
        print(f"  {i}: {rec['generated_tokens']} tokens {rec['elapsed_seconds']:.1f}s {rec['finish']}", flush=True)
print("failures:", failures)
