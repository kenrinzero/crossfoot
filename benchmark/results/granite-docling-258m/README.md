# Granite-Docling-258M baseline: saved runs and results

This folder holds the two scored runs of the release 1 baseline and everything needed to recount them: the rules each run fixed in advance, the raw model output for every image, the placed predictions and the scores.

## What was run

The baseline is IBM Granite-Docling-258M with its table instruction, `Convert table to OTSL.`, followed by the alignment adapter `benchmark/granite_adapter.py` at revision 6 ([benchmark/README.md](../../README.md#granite-docling-alignment-adapter)). The model sees one image at a time and no row or column labels. The adapter places its output on the published row and column indices. The adapter is part of the baseline, and a figure it misplaces or leaves out counts as a baseline error.

The adapter was developed on the Treasury statements of May to August 2026 only. It was then run twice, both times at commit `6c3b1bf9d283abd0a88bd8c3bc7d109acfe89de9`:

- **Validation.** The 80 Treasury units of September 2026, on 2026-12-09, as the one check before the freeze.
- **Test.** After that check the baseline was frozen as it stood. On the same day it was run once on the 256 test units: Treasury October 2026 and the five held-out families (Census P60, OMB, SEC 10-K, BLS CPI and FEC).

Each run wrote its `freeze.json` before its first page was rendered (2026-12-09 15:20:47 and 2026-12-09 16:32:14, local time). The file names the commit, the fingerprints below, every expected unit id and the rules for failures. The rules of the test run are:

- All 256 expected ids count. A unit that has no exporter, or fails to export, is recorded as an export failure and all its reference cells count as missing. Nothing is re-cropped, fixed or retried with changed code or settings.
- An image whose inference fails on its content, or a unit on which the adapter raises an error, is recorded as such and its cells count as missing.
- A process that dies for a reason unrelated to the input (machine sleep, out of memory at load, a killed process) is resumed with unchanged settings from the first image without a saved output; each resume is recorded.
- Outputs cut off at the token limit or looping stand as they are.
- No file under benchmark/ changes between this freeze and scoring. Adapter revision 6 places each unit once and it is scored once.
- Saved FEC predictions from earlier runs are not opened. FEC is run afresh under the frozen settings.
- Totals are reported per split over all expected ids, and separately over exported units.

No model had been run on a Census, OMB, SEC or BLS image before the test run. Raw model outputs for FEC images exist from an earlier run. They were never opened or scored and are not part of this record.

## Frozen configuration

| Part | Value |
| --- | --- |
| Exporter, rendering and model input | commit `6c3b1bf9d283abd0a88bd8c3bc7d109acfe89de9`, 150 dpi; `benchmark/text.py` SHA-256 `547fe2da5da05b6534ff3a88c0f701c9b986d5b86f881af829bcc5392366f8e6` |
| Corpus | commit `1d5ff8f3bbc8e9a7f067ee7f768fe76d42759215`; release v1.1.0, tagged on `1fbf7ea84317f7f29a8c8b9b805323d250b2401e`, holds the same corpus |
| Model and processor | `ibm-granite/granite-docling-258M` at revision `982fe3b40f2fa73c365bdb1bcacf6c81b7184bfe` |
| Instruction | `Convert table to OTSL.` |
| Decoding | no sampling, one beam, `bfloat16`, `sdpa` attention, one image per call; at most 8,192 new tokens, less the prompt's share of the 8,192-token context |
| Inference script | [`run_inference.py`](run_inference.py), SHA-256 `92a619d29e5726b19e8c8d771f93a5a40602c80daa90326d8788d99786f37808` |
| Model environment | Python 3.13.5, torch 2.10.0+cu130, transformers 4.57.6; all 27 packages in [`inference-versions.txt`](inference-versions.txt) |
| Adapter | revision 6, `benchmark/granite_adapter.py` SHA-256 `c559d1bea704dc815d513b8d1e9867665ee75508f85e7db1f6fa135861f74a20`, with `docling-core` 2.109.0 |
| Scorer | `benchmark/scorer.py` SHA-256 `3abc9d2d95253e91ac50bb82f3c68ca559f99fb7e35a3d9cb0d24d7809d5bd00` |
| Dependency lock | `uv.lock` SHA-256 `49ee36686500cf4efd0ffeddd23de81a4483c9ecb91885eee65ef50355e979e0` |
| Hardware | NVIDIA GeForce RTX 3070 Ti (8 GB), driver 616.64, CUDA 13.0, Windows 11 |

## Results

A position is a place in a unit's grid that holds a reference number or a predicted number. **Accuracy is the share of positions where the predicted number equals the reference number.** A wrong number, a missing number and an extra number each count against it. Every expected unit is counted. A unit that could not be exported, or whose output gave no parsable table, has all its reference cells counted as missing.

| Split | Units | Exported | Reference cells | Matches | Wrong | Missing | Extra | Positions | Accuracy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Treasury September (validation) | 80 | 80 | 8,072 | 6,673 | 376 | 1,023 | 291 | 8,363 | 79.8% |
| Treasury October | 80 | 79 | 6,383 | 5,271 | 177 | 935 | 574 | 6,957 | 75.8% |
| Census P60 | 91 | 91 | 10,454 | 2,381 | 109 | 7,964 | 478 | 10,932 | 21.8% |
| OMB | 55 | 52 | 3,984 | 1,179 | 20 | 2,785 | 97 | 4,081 | 28.9% |
| SEC 10-K | 12 | 12 | 596 | 393 | 31 | 172 | 1 | 597 | 65.8% |
| BLS CPI | 7 | 7 | 658 | 640 | 10 | 8 | 0 | 658 | 97.3% |
| FEC | 11 | 4 | 1,136 | 0 | 0 | 1,136 | 0 | 1,136 | 0.0% |
| **Test total** | 256 | 245 | 23,211 | 9,864 | 347 | 13,000 | 1,150 | 24,361 | 40.5% |

Most positions that do not match are empty. Over the test units 13,000 reference cells are missing, 347 hold a wrong number and 1,150 predicted numbers are extra. The adapter was developed on the Treasury layouts only: in the five other families it matched 1,264 of 3,309 requested rows, and 52 of the 109 Census outputs stopped at the output limit (see [Inference and placement](#inference-and-placement)).

The same counts over the exported units only, for the three splits that have units without an export:

| Split | Exported units | Reference cells | Matches | Wrong | Missing | Extra | Positions | Accuracy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Treasury October | 79 | 6,227 | 5,271 | 177 | 779 | 574 | 6,801 | 77.5% |
| OMB | 52 | 3,708 | 1,179 | 20 | 2,509 | 97 | 3,805 | 31.0% |
| FEC | 4 | 501 | 0 | 0 | 501 | 0 | 501 | 0.0% |
| **Test total** | 245 | 22,144 | 9,864 | 347 | 11,933 | 1,150 | 23,294 | 42.3% |

### Treasury by layout

September and October are the same nine layouts of the Monthly Treasury Statement. Table 7 lists each month of the fiscal year, so it has twelve month columns in September and one in October.

| Layout | Sept. units | Sept. reference cells | Sept. matches | Sept. wrong | Sept. extra | Oct. units | Oct. reference cells | Oct. matches | Oct. wrong | Oct. extra |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Table 1 | 1 | 78 | 77 | 1 | 0 | 1 | 45 | 45 | 0 | 0 |
| Table 2 | 1 | 51 | 48 | 0 | 0 | 1 | 51 | 45 | 0 | 0 |
| Table 3 | 3 | 214 | 212 | 2 | 0 | 3 | 214 | 213 | 0 | 0 |
| Table 4 | 1 | 30 | 0 | 0 | 0 | 1 | 30 | 1 | 18 | 68 |
| Table 5 | 49 | 4,540 | 4,074 | 163 | 240 | 49 | 4,121 | 3,743 | 107 | 437 |
| Table 6 | 14 | 1,624 | 1,425 | 120 | 17 | 14 | 1,404 | 901 | 51 | 67 |
| Table 7 | 8 | 1,269 | 601 | 90 | 34 | 8 | 257 | 93 | 0 | 2 |
| Table 8 | 2 | 176 | 176 | 0 | 0 | 2 | 171 | 170 | 1 | 0 |
| Table 9 | 1 | 90 | 60 | 0 | 0 | 1 | 90 | 60 | 0 | 0 |

### Arithmetic review

The reference relations (sums and percent closures) are applied to the predicted numbers at their placed positions. A relation with a missing operand cannot be evaluated. A unit is exact when every position matches. The percentage is the share of units that are not exact in which at least one relation is violated.

| Split | Units | Exact | Not exact | Not exact with a violated relation | Relations passed | Violated | Not evaluable | Units without relations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Treasury September (validation) | 80 | 27 | 53 | 28 (52.8%) | 1,347 | 84 | 334 | 1 |
| Treasury October | 80 | 26 | 54 | 18 (33.3%) | 1,056 | 35 | 277 | 7 |
| Census P60 | 91 | 0 | 91 | 5 (5.5%) | 186 | 8 | 936 | 22 |
| OMB | 55 | 2 | 53 | 0 (0.0%) | 182 | 0 | 558 | 7 |
| SEC 10-K | 12 | 0 | 12 | 1 (8.3%) | 49 | 1 | 94 | 2 |
| BLS CPI | 7 | 6 | 1 | 1 (100.0%) | 198 | 2 | 10 | 0 |
| FEC | 11 | 0 | 11 | 0 (0.0%) | 0 | 0 | 77 | 0 |
| **Test total** | 256 | 34 | 222 | 25 (11.3%) | 1,671 | 46 | 1,952 | 38 |

Of the reference positions that received a wrong number:

| Split | Wrong cells | In a violated relation | Standalone | Neither |
| --- | ---: | ---: | ---: | ---: |
| Treasury September (validation) | 376 | 183 (48.7%) | 54 | 139 |
| Treasury October | 177 | 70 (39.5%) | 9 | 98 |
| Census P60 | 109 | 24 (22.0%) | 74 | 11 |
| OMB | 20 | 0 (0.0%) | 3 | 17 |
| SEC 10-K | 31 | 1 (3.2%) | 0 | 30 |
| BLS CPI | 10 | 4 (40.0%) | 0 | 6 |
| FEC | 0 | 0 (N/A) | 0 | 0 |
| **Test total** | 347 | 99 (28.5%) | 86 | 162 |

### Inference and placement

| Split | Images | Stopped at the output limit | GPU minutes | Exported units | Units with no parsable table | Units with no match | Rows matched | Rows requested |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Treasury September (validation) | 100 | 2 | 43.6 | 80 | 1 | 5 | 1,234 | 1,296 |
| Treasury October | 94 | 8 | 61.8 | 79 | 1 | 6 | 1,135 | 1,217 |
| Census P60 | 109 | 52 | 279.2 | 91 | 23 | 56 | 256 | 1,291 |
| OMB | 75 | 3 | 32.3 | 52 | 0 | 15 | 455 | 1,389 |
| SEC 10-K | 12 | 0 | 3.4 | 12 | 0 | 2 | 228 | 248 |
| BLS CPI | 7 | 0 | 2.8 | 7 | 0 | 0 | 325 | 329 |
| FEC | 20 | 0 | 8.5 | 4 | 0 | 4 | 0 | 52 |
| **Test total** | 317 | 63 | 388.0 | 245 | 24 | 83 | 2,399 | 4,526 |

The output limit is the token budget in the table above; an output that reaches it is cut off and stands as it is. A unit with no parsable table has `null` as its prediction. A requested row is matched when the adapter found its label in the model's output. The validation run took 43.6 GPU minutes and the test run 388.0 GPU minutes, with a wall time of 6 hours 56 minutes for the test run (`test/inference-start.txt`, `test/inference-end.txt`). Peak reserved GPU memory was 1,178 MiB and 1,256 MiB.

### Units that were not exported

Eleven test units have no page images, so the model never saw them. Their 1,067 reference cells count as missing.

| Unit | Reference cells | Reason |
| --- | ---: | --- |
| `treasury-mts/2026-10-table6-schedule-e-guaranteed` | 156 | r21 has 0 printed locations |
| `omb/budget-appendix-fy2027-leg-aoc-capitol-police-buildings` | 107 | rows [26, 27] have no printed line in the unit's blocks |
| `omb/budget-appendix-fy2027-leg-aoc-capitol-visitor-center` | 78 | rows [2] have no printed line in the unit's blocks |
| `omb/budget-appendix-fy2027-leg-aoc-judiciary-office-building` | 91 | rows [2] have no printed line in the unit's blocks |
| `fec/2024-presidential-general-electoral` | 108 | this FEC unit has no exporter |
| `fec/2024-presidential-general-popular-block-1` | 75 | this FEC unit has no exporter |
| `fec/2024-presidential-general-popular-block-2` | 107 | this FEC unit has no exporter |
| `fec/2024-presidential-general-popular-block-3a` | 63 | this FEC unit has no exporter |
| `fec/2024-presidential-general-popular-block-3b` | 78 | this FEC unit has no exporter |
| `fec/2024-presidential-general-popular-block-4` | 79 | this FEC unit has no exporter |
| `fec/2024-presidential-general-popular-block-5` | 125 | this FEC unit has no exporter |

## Files

| Path | Content |
| --- | --- |
| `scores.json` | The scores above for each split and each unit, as written by `benchmark.rescore` |
| `run_inference.py` | The inference script, byte for byte as both runs used it |
| `inference-versions.txt` | Package versions of the environment the model ran in |
| `validation/`, `test/` | One folder per run, with the files below |
| `freeze.json` | Written before the run: commit, fingerprints, expected ids, rules |
| `raw/<image>.txt` | The model's output for one image, UTF-8 text with its special tokens (100 and 317 files) |
| `raw/<image>.json` | Unit, image and output SHA-256, token counts, `finish` (`eos` or `token_limit`), seconds and GPU memory for that image |
| `predictions/<table_id>.json` | The adapter's entries for one unit, each a row index, a column index and a decimal string (80 and 245 files) |
| `results.json` | The scores and placement counts the run itself recorded for each unit |
| `inference-run.json` | The model, decoding and hardware record the inference script wrote for one unit of the run |
| `run_all.py`, `replay.py`, `run_all.log` | The two driver scripts as run, and the inference log |
| `test/export-failures.json` | The exporter's message for each unit that failed to export |
| `test/inference-start.txt`, `test/inference-end.txt` | Local time at the start and end of the test run's inference |

Files under this folder are stored as the bytes the runs wrote (`.gitattributes`).

## Reproduce

**Recount the scores.** CPU only, a few seconds. This reads the saved predictions and the corpus, prints the counts for each split and rewrites `scores.json`:

```console
uv run --locked python -m benchmark.rescore benchmark/results/granite-docling-258m/validation benchmark/results/granite-docling-258m/test --json benchmark/results/granite-docling-258m/scores.json
```

`tests/test_benchmark_results.py` runs the same recount and compares it with `scores.json`, with the counts each run recorded in `results.json` and with the figures in the first table.

**Regenerate the predictions from the saved raw outputs.** CPU only. Export the page images and model inputs, then run the adapter on each bundle with the saved raw outputs:

```console
uv run --locked --group benchmark python -m benchmark.export OUT/september --split held-out --months 2026-09 --layout table1 table2 table3 table4 table5 table6 table7 table8 table9
uv run --locked --group benchmark python -m benchmark.export OUT/october --split held-out --months 2026-10 --keep-going --layout table1 table2 table3 table4 table5 table6 table7 table8 table9
uv run --locked --group benchmark python -m benchmark.export OUT/census --split census-p60 --layout census_p60 --keep-going
uv run --locked --group benchmark python -m benchmark.export OUT/omb --split omb --layout omb --keep-going
uv run --locked --group benchmark python -m benchmark.fec OUT/fec-a --part a
uv run --locked --group benchmark python -m benchmark.html_export OUT/html-1 --unit sec-10k/aapl-fy2023-balance-sheet
uv run --locked --group baseline python -m benchmark.granite_adapter --inputs OUT/october/inputs --bundle OUT/placed --raw-dir benchmark/results/granite-docling-258m/test/raw
```

The adapter runs once per exported bundle, with `validation/raw` for September. The October and OMB exports end with exit status 1 because of the four units listed above. The FEC exporter takes parts `a` to `d`, and the HTML exporter takes one of the 19 SEC and BLS units per call and needs the pinned browser ([benchmark/README.md](../../README.md#html-units-sec-10-k-and-bls-cpi)). On 2026-12-10 these commands gave input files and predictions identical to those of the two runs for all 325 exported units.

**Regenerate the raw outputs.** This needs the GPU and the model environment of `inference-versions.txt`, which is separate from this repository's `uv` environment. The script reads a bundle's `manifest.json` and writes `raw/<image>.txt` and `raw/<image>.json`:

```console
python benchmark/results/granite-docling-258m/run_inference.py --pilot BUNDLE --out OUT --snapshot SNAPSHOT
```

`SNAPSHOT` is a local copy of the pinned model revision. The drivers `run_all.py` called the script once per unit, with a manifest cut down to that unit, so that an interrupted run could resume. The saved raw outputs were not regenerated for this record, and a different GPU or library version may not reproduce them byte for byte.

## Limits of this record

- **The drivers are a record, not a tool.** `run_all.py` and `replay.py` are the scripts as run and contain paths of the machine they ran on. The test driver read an index of the exported units (`units.json`: id, split, bundle, input path, images) that is not kept here. `replay.py` wrote placements under `placed-rev6/`, of which the `predictions/` folder is kept here.
- **HTML bundles.** The regions of SEC and BLS bundles carry no page number, which the inference script expects. The test driver added `"page": null` to them. The script itself was not changed.
- **Alignment records are not stored.** The adapter's per-unit diagnostics (matched rows, column rule, issues) are regenerated by the adapter command above.
- **Revision 5.** `validation/results.json` also holds the scores of adapter revision 5 on September, as a secondary comparison recorded by that run. Its predictions are not kept here. Revision 5 is `benchmark/granite_adapter.py` at commit `a3b8c83`.
- **No dataset revision yet.** The runs predate the Hugging Face dataset, so the records name the exporter commit and the SHA-256 of each image in place of a dataset revision.
- **One run.** Each split was run and scored once. Outputs cut off at the limit, units with no parsable table and units that failed to export were not retried.
