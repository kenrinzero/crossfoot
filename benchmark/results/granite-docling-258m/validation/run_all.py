"""Run the unchanged pilot inference script one unit at a time, sequentially; resumable.

Each unit gets a one-unit manifest under infer/<unit>/pilot/ pointing at the copied
inputs; the script writes infer/<unit>/raw/<image>.txt and .json per image as it
completes. Finished raw files are then copied to raw/ for the adapter.
"""
import json, os, shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = r"C:/Users/kenrin/Documents/Codex/2026-12-03/hey/work/granite-258m-venv/Scripts/python.exe"
SCRIPT = r"C:/Users/kenrin/Documents/Codex/2026-12-03/hey/outputs/granite-258m-pilot/run_inference.py"
SNAPSHOT = r"C:/Users/kenrin/Documents/Codex/2026-12-03/hey/work/granite-258m-snapshot"

manifest = json.loads((HERE / "export/manifest.json").read_bytes())
env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
(HERE / "raw").mkdir(exist_ok=True)
failures = []
for unit in manifest["units"]:
    short = unit["table_id"].split("/", 1)[1]
    images = [r["image"] for r in unit["regions"]]
    out = HERE / "infer" / short
    done = all((out / "raw" / (Path(i).stem + ".json")).exists() for i in images)
    if not done:
        pilot = out / "pilot"
        pilot.mkdir(parents=True, exist_ok=True)
        one = {k: v for k, v in manifest.items() if k != "units"}
        one["units"] = [{**unit, "input": "../../../export/" + unit["input"]}]
        (pilot / "manifest.json").write_bytes((json.dumps(one, indent=2) + "\n").encode())
        print(f"=== {short} ({len(images)} images)", flush=True)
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
        for ext in (".txt", ".json"):
            shutil.copy2(out / "raw" / (Path(i).stem + ext), HERE / "raw" / (Path(i).stem + ext))
        rec = json.loads((out / "raw" / (Path(i).stem + ".json")).read_bytes())
        print(f"  {i}: {rec['generated_tokens']} tokens {rec['elapsed_seconds']:.1f}s {rec['finish']}", flush=True)
print("failures:", failures)
