"""Reproduce the three-image Granite-Docling pilot. See inference-versions.txt."""

import argparse
import hashlib
import importlib.metadata
import json
import platform
import subprocess
import time
from pathlib import Path

import torch
from huggingface_hub import snapshot_download
from PIL import Image
from transformers import AutoModelForImageTextToText, AutoProcessor


MODEL = "ibm-granite/granite-docling-258M"
REVISION = "982fe3b40f2fa73c365bdb1bcacf6c81b7184bfe"
PROMPT = "Convert table to OTSL."
MAX_NEW_TOKENS = 8192


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save_json(path, value):
    pending = path.with_suffix(".pending")
    pending.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    pending.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    here = Path(__file__).resolve().parent
    parser.add_argument("--pilot", type=Path, default=here.parent / "crossfoot-pilot")
    parser.add_argument("--out", type=Path, default=here)
    parser.add_argument("--snapshot", type=Path, help="Local copy of the exact pinned revision")
    args = parser.parse_args()
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("The pilot requires CUDA with bfloat16 support.")
    snapshot = args.snapshot or Path(snapshot_download(
        MODEL, revision=REVISION, allow_patterns=["*.json", "*.safetensors", "*.jinja", "*.txt"]
    ))
    args.out.mkdir(parents=True, exist_ok=True)
    raw_dir = args.out / "raw"
    raw_dir.mkdir(exist_ok=True)
    manifest_path = args.pilot / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    driver = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
        text=True,
    ).strip()
    startup_free, gpu_total = torch.cuda.mem_get_info()
    processor = AutoProcessor.from_pretrained(snapshot, local_files_only=True)
    model = AutoModelForImageTextToText.from_pretrained(
        snapshot, local_files_only=True, attn_implementation="sdpa", dtype=torch.bfloat16
    ).eval().to("cuda")
    chat = [{"role": "user", "content": [
        {"type": "image"}, {"type": "text", "text": PROMPT}
    ]}]
    formatted = processor.apply_chat_template(chat, add_generation_prompt=True)
    eos = model.generation_config.eos_token_id
    eos_ids = eos if isinstance(eos, list) else [eos]
    context_length = model.config.text_config.max_position_embeddings
    packages = {dist.metadata["Name"]: dist.version for dist in importlib.metadata.distributions()}
    version_text = "".join(f"{key}=={packages[key]}\n" for key in sorted(packages, key=str.casefold))
    (args.out / "inference-versions.txt").write_text(version_text, encoding="utf-8")
    run = {
        "model": MODEL, "revision": REVISION, "processor_revision": REVISION,
        "snapshot_sha256": {p.name: sha256(p) for p in sorted(snapshot.iterdir()) if p.is_file()},
        "prompt": PROMPT, "rendered_chat_template": formatted,
        "attention": "sdpa", "dtype": "bfloat16", "do_sample": False,
        "num_beams": 1, "use_cache": True, "max_new_tokens": MAX_NEW_TOKENS,
        "context_length": context_length, "eos_token_ids": eos_ids, "gpu_name": torch.cuda.get_device_name(),
        "gpu_total_bytes": gpu_total, "gpu_free_before_model_bytes": startup_free,
        "gpu_driver": driver, "torch_cuda": torch.version.cuda,
        "python": platform.python_version(), "system": platform.platform(),
        "input_manifest_sha256": sha256(manifest_path), "corpus_commit": manifest["corpus_commit"],
        "exporter_commit": manifest["tool_checkout_commit"],
    }
    save_json(args.out / "inference-run.json", run)
    for unit in manifest["units"]:
        input_path = args.pilot / unit["input"]
        model_input = json.loads(input_path.read_bytes())
        geometry = {r["image"]: r for r in unit["regions"]}
        for filename in model_input["images"]:
            path = input_path.parent / filename
            image_hash = sha256(path)
            if image_hash != geometry[filename]["sha256"]:
                raise ValueError(f"Image hash differs from manifest: {path}")
            print(f"Starting {filename}", flush=True)
            torch.cuda.synchronize()
            torch.cuda.reset_peak_memory_stats()
            free_before = torch.cuda.mem_get_info()[0]
            started = time.perf_counter()
            with Image.open(path) as source:
                encoded = processor(
                    text=formatted, images=[source.convert("RGB")], return_tensors="pt"
                ).to(device="cuda", dtype=torch.bfloat16)
            prompt_length = encoded.input_ids.shape[1]
            output_budget = min(MAX_NEW_TOKENS, context_length - prompt_length)
            if output_budget <= 0:
                raise ValueError(f"No generation capacity available for {filename}")
            with torch.inference_mode():
                sequence = model.generate(
                    **encoded, do_sample=False, num_beams=1, use_cache=True,
                    max_new_tokens=output_budget, eos_token_id=eos,
                )
            generated = sequence[0, prompt_length:].tolist()
            text = processor.tokenizer.decode(
                generated, skip_special_tokens=False, clean_up_tokenization_spaces=False
            )
            torch.cuda.synchronize()
            wall_time = time.perf_counter() - started
            raw_path = raw_dir / (path.stem + ".txt")
            raw_path.write_bytes(text.encode("utf-8"))
            finish = "eos" if generated[-1:] and generated[-1] in eos_ids else "token_limit"
            save_json(raw_dir / (path.stem + ".json"), {
                "table_id": unit["table_id"], "image": filename, "page": geometry[filename]["page"],
                "image_sha256": image_hash, "raw_sha256": sha256(raw_path),
                "prompt_tokens": prompt_length, "max_new_tokens": output_budget,
                "generated_tokens": len(generated),
                "finish": finish, "last_token_id": generated[-1] if generated else None,
                "elapsed_seconds": wall_time, "gpu_free_before_image_bytes": free_before,
                "gpu_peak_allocated_bytes": torch.cuda.max_memory_allocated(),
                "gpu_peak_reserved_bytes": torch.cuda.max_memory_reserved(),
            })
            print(f"Saved {raw_path.name}: {len(generated)} tokens, {wall_time:.1f}s, {finish}", flush=True)
            del sequence, encoded


if __name__ == "__main__":
    main()
