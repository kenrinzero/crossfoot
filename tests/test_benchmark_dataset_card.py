"""The Dataset Card and manifest.json of the Hugging Face dataset build, on small hand-made inputs.

The unit records here are made from the unit files without any images, and the
bundle checks are hand-made; the prediction summary is the real one. Standard
library only, apart from the --help test.
"""

import ast
import json
import re

import pytest

from benchmark.dataset import card, checks, common, manifest, predictions, units
from benchmark.scorer import score_unit


FAILED = {
    "treasury-mts/2026-10-table6-schedule-e-guaranteed":
        "UnresolvedRows: treasury-mts/2026-10-table6-schedule-e-guaranteed: r21 has 0 printed locations",
    "omb/budget-appendix-fy2027-leg-aoc-capitol-police-buildings":
        "UnresolvedRows: omb/budget-appendix-fy2027-leg-aoc-capitol-police-buildings: rows [26, 27] have no "
        "printed line in the unit's blocks",
    "omb/budget-appendix-fy2027-leg-aoc-capitol-visitor-center":
        "UnresolvedRows: omb/budget-appendix-fy2027-leg-aoc-capitol-visitor-center: rows [2] have no printed "
        "line in the unit's blocks",
    "omb/budget-appendix-fy2027-leg-aoc-judiciary-office-building":
        "UnresolvedRows: omb/budget-appendix-fy2027-leg-aoc-judiciary-office-building: rows [2] have no printed "
        "line in the unit's blocks",
}
RESULT_LABELS = {
    "Treasury September (validation)": "treasury-2026-09", "Treasury October": "treasury-2026-10",
    "Census P60": "census-p60", "OMB": "omb", "SEC 10-K": "sec-10k", "BLS CPI": "bls-cpi", "FEC": "fec",
    "**Test total**": "test",
}
RESULT_KEYS = ("units", "exported_units", "reference_cells", "matches", "wrong", "missing", "extra", "positions")


def _record(table_id, exceptions):
    """A unit record with the columns the card reads, made from the unit file; images are empty bytes."""
    unit = json.loads(common.unit_path(table_id).read_bytes())
    family = common.family_of(table_id)
    status, failure, exporter, render, images = "exported", None, None, None, 1
    if table_id in FAILED:
        status, failure, exporter = "export_failed", FAILED[table_id], "benchmark.export"
    elif table_id in common.FEC_WITHOUT_EXPORTER:
        status, failure = "no_exporter", common.NO_EXPORTER_MESSAGE
    elif family == "fec":
        exporter, render, images = "benchmark.fec", {"dpi": 150, "packages": {"pypdfium2": "5.15.2", "pillow": "13.0.0"}}, 5
    elif family in ("sec-10k", "bls-cpi"):
        exporter, render = "benchmark.html_export", {"renderer": {"build": "chromium_headless_shell-1255"}}
    else:
        exporter, render = "benchmark.export", {"dpi": 150, "packages": {"pypdfium2": "5.15.2", "pillow": "13.0.0"}}
    unit_exceptions = exceptions.get(table_id)
    return {
        "table_id": table_id, "family": family, "split": common.split_of(table_id),
        "partition": common.partition_of(table_id), "source_path": unit["source"]["path"],
        "source_sha256": "0" * 64, "export_status": status, "export_failure": failure, "exporter": exporter,
        "render_json": common.json_text(render) if render else None,
        "input_images": [{"bytes": b"", "path": f"{n}.png"} for n in range(images if status == "exported" else 0)],
        "input_rows": unit["rows"] if status == "exported" else None,
        "input_columns": unit["columns"] if status == "exported" else None,
        "reference_unit_json": json.dumps(unit),
        "regions": [{"sha256": f"{n:064d}"} for n in range(images if status == "exported" else 0)],
        "reference_relations": units.reference_relations(unit), "reference_unit_sha256": "1" * 64,
        "n_cells": len(unit["cells"]), "n_relations": len(unit["relations"]),
        "n_standalone_cells": sum(cell["role"] == "standalone" for cell in unit["cells"]),
        "sourcecheck_exceptions_json": common.json_text(unit_exceptions) if unit_exceptions else None,
    }


@pytest.fixture(scope="module")
def unit_records():
    exceptions = units.sourcecheck_exceptions()
    return [_record(table_id, exceptions) for table_id in sorted(common.corpus_ids(), key=common.sort_key)]


@pytest.fixture(scope="module")
def prediction_records():
    return predictions.build_records()


@pytest.fixture(scope="module")
def checks_report():
    """Checks 1, 2 and 9 run on the corpus; the bundle checks 3 to 8 are hand-made."""
    def made(name, **counts):
        return {"name": name, "passed": True, **counts, "problems": []}

    leaks = [{"table_id": table_id, "figure": figure} for table_id, figures in sorted(checks.ALLOWED_LEAKS.items())
             for figure in sorted(figures)]
    shared = [{"sha256": "a", "split": "test", "table_ids": ["census-p60/x", "census-p60/y"]},
              {"sha256": "b", "split": "test", "table_ids": ["fec/x", "fec/y"]}]
    return {"passed": True, "checks": [
        checks.check_manifest(), checks.check_synthetic_controls(cross_check_sample=10),
        made("3 leak list", units_checked=650, found=leaks),
        made("4 notes not in model input", units_checked=650, notes_checked=100),
        made("5 distinguishable inputs", inputs_read=650, identical_groups=[]),
        made("6 images across splits", images=829, distinct_images=799, shared_inside_one_split=shared),
        made("7 rows inside regions", pdf_bundles={"units": 627, "line_boxes": 10, "inside": 10},
             fec_bundles={"units": 4, "row_boxes": 2, "on_page": 2},
             html_bundles={"units": 19, "requested_rows": 3, "rendered": 3, "unresolved": 0},
             html_unresolved_rows=[]),
        made("8 baseline inputs", matched=417),
        checks.check_repeats(),
    ]}


PROVENANCE = {
    "corpus_commit": common.CORPUS_COMMIT, "corpus_release": common.CORPUS_RELEASE,
    "corpus_release_commit": common.CORPUS_RELEASE_COMMIT, "tool_checkout_commit": "f" * 40,
    "tool_working_tree_changes": [], "uv_lock_sha256": "2" * 64, "packages": {},
    "system": "Windows 11",
}
FILES = {"data/test-00000-of-00001.parquet": {"records": 256, "bytes": 123456, "sha256": "3" * 64}}


@pytest.fixture(scope="module")
def results(prediction_records):
    return {
        "summary": predictions.summary(prediction_records),
        "summary_with_images": predictions.summary(
            [r for r in prediction_records if r["status"] != predictions.STATUS_NOT_EXPORTED]),
        "statuses": {status: sum(r["status"] == status for r in prediction_records)
                     for status in ("placed", "no_parsable_table", "not_exported")},
        "baseline": manifest.baseline_facts(),
    }


@pytest.fixture(scope="module")
def text(unit_records, results, checks_report):
    return card.render(card.units_summary(unit_records), results, checks_report, PROVENANCE, FILES)


def _section(text, title):
    start = text.index(f"\n## {title}\n")
    end = text.find("\n## ", start + 1)
    return text[start:end if end != -1 else len(text)]


def _first_table(section):
    rows = [line for line in section.splitlines() if line.startswith("| ")]
    header, body = rows[0], []
    for line in rows[2:]:
        if line.startswith("| Partition |"):
            break
        body.append([cell.strip() for cell in line.strip("|").split("|")])
    return header, body


def test_results_table_has_one_row_per_partition_with_the_summary_numbers(text, results):
    header, body = _first_table(_section(text, "Baseline results"))
    assert "Units with images" in header and "Accuracy" in header
    assert [row[0] for row in body] == list(RESULT_LABELS)
    summary = results["summary"]
    for row in body:
        numbers = summary[RESULT_LABELS[row[0]]]
        assert [int(cell.replace(",", "")) for cell in row[1:9]] == [numbers[key] for key in RESULT_KEYS]
        assert row[9] == card.pct(numbers["matches"], numbers["positions"])
    assert body[-1][-1] == "40.5%"


def test_card_names_the_units_with_and_without_images(text):
    assert "Of the 661 units, 650 have page images; the other 11" in text
    section = _section(text, "Units without images")
    listed = re.findall(r"^\| `([^`]+)` \|", section, flags=re.MULTILINE)
    assert sorted(listed) == sorted([*FAILED, *common.FEC_WITHOUT_EXPORTER])
    assert "r21 has 0 printed locations" in section


def test_yaml_header_declares_both_configs_with_their_split_files(text):
    assert text.startswith("---\n")
    header = text[4:text.index("\n---\n", 4)]
    assert "license: other\nlicense_name: crossfoot-mixed\n" in header
    assert ("configs:\n- config_name: default\n  data_files:\n"
            "  - split: development\n    path: data/development-*.parquet\n"
            "  - split: validation\n    path: data/validation-*.parquet\n"
            "  - split: test\n    path: data/test-*.parquet\n"
            "- config_name: predictions\n  data_files:\n"
            "  - split: validation\n    path: predictions/*/validation-*.parquet\n"
            "  - split: test\n    path: predictions/*/test-*.parquet") in header


def test_no_line_holds_an_unfilled_placeholder(text):
    # Python dictionaries and BibTeX use literal braces. Check those blocks separately.
    fence = None
    for line in text.splitlines():
        if line.startswith("```"):
            fence = line[3:] or None
        if fence not in ("python", "bibtex"):
            assert "{" not in line and "}" not in line, line
        assert not re.search(r"\b(None|nan|TODO|XXX)\b", line), line
        assert "—" not in line, line
    assert fence is None


def test_worked_example_scores_the_printed_column(text):
    load = _section(text, "How to load")
    example = load.split("### Score one table")[1]
    assert "python score_example.py" in example
    snippet, = re.findall(r"```python\n(.*?)\n```", example, re.DOTALL)
    assert 'split="development"' in snippet and card.EXAMPLE_ID in snippet
    assert all(f'inputs["{name}"]' in snippet for name in ("input_instruction", "input_rows", "input_columns"))
    assert 'score_unit(' in snippet and 'reference_unit_json' in snippet
    tree = ast.parse(snippet)
    prediction, = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                   and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "prediction"]
    unit = json.loads(common.unit_path(card.EXAMPLE_ID).read_bytes())
    assert common.split_of(card.EXAMPLE_ID) == "development"
    assert [(p["row"], p["col"], p["value"]) for p in prediction] == [
        (1, 5, "19"), (2, 5, "20706"), (3, 5, "20725")]
    score = score_unit(unit, prediction)
    assert (score["matches"], score["positions"], score["missing"], score["relations_passed"]) == (3, 15, 12, 1)
    assert "3 matches across 15 positions" in example and "12 numbers are missing" in example
    assert score["relations_violated"] == 0
    prediction[-1]["value"] = "20726"
    assert score_unit(unit, prediction)["relations_violated"] == 1


def test_headline_distinguishes_position_accuracy_from_row_matching(text, unit_records, results, checks_report):
    headline = _section(text, "Baseline results").split("| Partition |")[0]
    assert all(s in headline for s in ("40.5%", "Granite-Docling", "adapter", "75.8%", "26.4%",
                                       "1,264 of 3,309 requested rows"))
    # Pool positions across families, including units without images. Do not average percentages.
    summary = results["summary"].copy()
    summary["fec"] = dict(summary["fec"], matches=100, rows_matched=10)
    changed = card.render(card.units_summary(unit_records), dict(results, summary=summary),
                          checks_report, PROVENANCE, FILES)
    changed_headline = _section(changed, "Baseline results").split("| Partition |")[0]
    assert "27.0%" in changed_headline and "1,274 of 3,309" in changed_headline


def test_citation_names_the_public_dataset_and_corpus_version(text):
    assert "licence" not in text
    citation = _section(text, "Citation")
    assert "```bibtex\n@misc{kenrinzero2026crossfoot," in citation
    assert "author = {{kenrinzero}}" in citation and "title = {{Crossfoot}}" in citation
    assert "year = {2026}" in citation and common.CORPUS_RELEASE in citation
    assert "url = {https://huggingface.co/datasets/kenrinzero/crossfoot}" in citation
    assert citation.count("{") == citation.count("}")


def test_verified_numbers_are_computed_from_the_records(text):
    section = _section(text, "What was verified")
    assert "Of the 63,212 numeric cells, 51,457 (81.4%)" in section
    assert "The other 11,755 (18.6%) are standalone" in section
    assert "In all, 44 units declare no relation" in section
    assert "52 rows in 4 FEC popular-vote summaries" in section and "501 of the FEC family's 1,136" in section
    assert "threshold 270" in section and "Cell r21c3 of `treasury-mts/2026-10-table6-schedule-e-guaranteed`" in section
    repeats = _section(text, "What repeats between months")
    assert "1,275 of 4,542" in repeats and "138 of 2,415" in repeats and "456 of 2,415" in repeats
    assert "729 of 2,415" in repeats and "55.7" not in text and "more than half" not in text


def test_every_record_column_is_described_once():
    names = [name for _, columns in card.COLUMN_GROUPS for name, _ in columns]
    assert sorted(names) == sorted(units.COLUMNS) and len(names) == len(set(names))
    # The card's rule: a model may be given exactly the columns whose names start with input_.
    assert [name for name in units.COLUMNS if name.startswith("input_")] == list(card.MODEL_INPUT)
    assert [name for name, _ in card.COLUMN_GROUPS[0][1]] == list(card.MODEL_INPUT)


def test_card_says_the_answers_are_public_and_which_units_have_no_model_input(text):
    splits = _section(text, "Splits and partitions")
    assert "**The answers are public.**" in splits and "held out by rule, not by secrecy" in splits
    assert "The answers of every split are public" in _section(text, "Known limits of this revision")
    load = _section(text, "How to load")
    assert 'units.filter(lambda status: status == "exported", input_columns="export_status")' in load
    assert "The 11 units without images have no instruction and no labels either" in load
    assert "`input_images` is `[]`" in _section(text, "Units without images")
    assert "can be empty" in _section(text, "Columns")


def test_card_counts_the_labels_the_model_input_words_differently(unit_records, results, checks_report):
    records = [dict(record) for record in unit_records]
    changed = next(record for record in records if record["export_status"] == "exported")
    changed["input_rows"] = [dict(row, label=row["label"] + " (printed)") for row in changed["input_rows"][:2]]
    summary = card.units_summary(records)
    assert summary["replaced_labels"] == {"units": 1, "labels": 2}
    assert card.units_summary(unit_records)["replaced_labels"] == {"units": 0, "labels": 0}
    text = card.render(summary, results, checks_report, PROVENANCE, FILES)
    assert "In 1 units the model input words 2 labels differently from the unit file" in text


def test_card_says_when_a_label_writes_a_figure_with_separators():
    found = [{"table_id": "a/x", "figure": "2015", "text": "2015"},
             {"table_id": "b/y", "figure": "15550061", "text": "15,550,061 and 15,943,425 shares"},
             {"table_id": "b/y", "figure": "15943425", "text": "15,550,061 and 15,943,425 shares"}]
    assert card._leaks({"found": found}) == [("a/x", ["2015"], False), ("b/y", ["15550061", "15943425"], True)]


def test_provenance_names_the_baseline_commit_and_any_uncommitted_change(unit_records, results, checks_report, text):
    clean = _section(text, "Provenance")
    assert f"frozen and run at commit `{results['baseline']['exporter_commit']}`" in clean
    assert "This build ran from commit `" + "f" * 40 + "` of the same repository" in clean
    assert "uncommitted" not in clean
    assert "this build's `uv.lock` is not the lock the runs recorded" in clean
    dirty = dict(PROVENANCE, tool_working_tree_changes=["M benchmark/README.md", "?? benchmark/dataset/card.py"])
    section = _section(card.render(card.units_summary(unit_records), results, checks_report, dirty, FILES),
                       "Provenance")
    assert "with 2 uncommitted changes to the tool files" in section
    same_lock = dict(PROVENANCE, uv_lock_sha256=results["baseline"]["uv_lock_sha256"][0])
    section = _section(card.render(card.units_summary(unit_records), results, checks_report, same_lock, FILES),
                       "Provenance")
    assert "uv.lock" not in section


def test_card_records_pdf_rendering_environment_and_reproducibility(text):
    inputs = _section(text, "The inputs")
    assert "150 dpi (Windows 11, pypdfium2 5.15.2, Pillow 13.0.0;" in inputs
    assert "e363953" in inputs and "second Windows machine" in inputs
    assert "c30d7fc" in inputs and "different PNG bytes" in inputs
    assert "pixels or only in PNG encoding has not been examined" in inputs
    limits = _section(text, "Known limits of this revision")
    assert "identical PNG bytes on Windows, not on Linux" in limits


def test_card_updates_dataset_revision_wording_when_set(unit_records, results, checks_report, text):
    assert "empty until publication" in _section(text, "Known limits of this revision")
    published = card.render(card.units_summary(unit_records), results, checks_report,
                            dict(PROVENANCE, dataset_revision="deadbeef"), FILES)
    assert "name Hub revision `deadbeef` in `dataset_revision`" in _section(published, "Provenance")
    assert "empty until publication" not in _section(published, "Known limits of this revision")


def test_changed_files_reads_a_first_line_that_lost_its_leading_blank():
    # pilot.provenance() strips git's output, so " M benchmark/README.md" arrives as "M benchmark/README.md".
    changes = manifest.changed_files(["M benchmark/README.md", " M pyproject.toml", "?? benchmark/dataset/card.py",
                                      "D  benchmark/gone.py"])
    assert [(change["status"], change["path"]) for change in changes] == [
        ("M", "benchmark/README.md"), ("M", "pyproject.toml"), ("??", "benchmark/dataset/card.py"),
        ("D", "benchmark/gone.py")]
    assert all(change["sha256"] for change in changes[:3]) and changes[3]["sha256"] is None


def test_share_rounding():
    assert card.pct(6673, 8363) == "79.8%"
    assert card.pct(1, 8) == "12.5%"
    assert card.pct(0, 0) == "N/A"
    assert card.short_reason("a/b", "UnresolvedRows: a/b: rows [2] missing") == "rows [2] missing"


def test_manifest_is_the_same_bytes_twice_and_lists_every_unit(unit_records, checks_report):
    records = unit_records[:3]
    document = manifest.build(PROVENANCE, records, FILES, checks_report, None)
    data = manifest.dumps(document)
    assert data == manifest.dumps(manifest.build(PROVENANCE, records, FILES, checks_report, None))
    assert data.endswith(b"\n") and b"\r" not in data
    assert [unit["table_id"] for unit in document["units"]] == [record["table_id"] for record in records]
    assert document["units"][0]["images_sha256"] == [region["sha256"] for region in records[0]["regions"]]
    assert document["corpus"]["commit"] == common.CORPUS_COMMIT
    assert document["system"] == "Windows 11"
    assert document["files"][0]["path"] == "data/test-00000-of-00001.parquet"
    assert "seconds" not in json.dumps(document["checks"])
    assert set(document["baseline"]["runs"]) == {"validation", "test"}


def test_help_exits_zero(capsys):
    from benchmark.dataset.__main__ import main

    with pytest.raises(SystemExit) as stop:
        main(["--help"])
    assert stop.value.code == 0
    assert "--reuse-bundles" in capsys.readouterr().out
