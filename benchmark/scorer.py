"""Position and arithmetic scores for a single, upstream-validated Crossfoot unit."""

import re
from decimal import Decimal
from fractions import Fraction


_NUMBER = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?")


def _number(text: str) -> Decimal | None:
    """Accept signed decimal strings and accounting negatives with optional grouping."""
    text = text.strip(" \t\r\n")
    if text.startswith("(") and text.endswith(")"):
        sign, digits = "-", text[1:-1]
    elif text.startswith(("-", "+")):
        sign, digits = text[0], text[1:]
    else:
        sign, digits = "", text
    if not _NUMBER.fullmatch(digits):
        return None
    return Decimal(sign + digits.replace(",", ""))


def _parse_prediction(prediction):
    """On a structural failure, discard the entire prediction."""
    if prediction is None:
        return {}, 0, "absent prediction"
    if not isinstance(prediction, list):
        return {}, 0, "prediction must be a list"

    values = {}
    seen = set()
    invalid = 0
    for i, entry in enumerate(prediction):
        if not isinstance(entry, dict):
            return {}, 0, f"entry {i} must be an object"
        row, col, value = entry.get("row"), entry.get("col"), entry.get("value")
        if type(row) is not int or type(col) is not int or not isinstance(value, str):
            return {}, 0, f"entry {i} requires integer row and col and a string value"
        position = (row, col)
        if position in seen:
            return {}, 0, f"duplicate coordinate ({row}, {col})"
        seen.add(position)
        number = _number(value)
        if number is None:
            invalid += 1
        else:
            values[position] = number
    return values, invalid, None


def score_unit(unit: dict, prediction: list[dict] | None) -> dict:
    """Score entries {'row': int, 'col': int, 'value': str} at published indices.

    Omit an empty position. Any supplied nonnumeric string counts in invalid_values
    and leaves its position empty. An invalid shape, duplicate coordinate, or absent
    output discards the whole unit prediction and counts every reference cell as
    missing. The pooled accuracy numerator is matches and its denominator is positions,
    the union of occupied reference and prediction positions. Out-of-grid numbers
    count as extras. Violated relation indices use the reference list's zero-based order.
    """
    predicted, invalid, failure = _parse_prediction(prediction)
    reference = {(c["row"], c["col"]): c for c in unit["cells"]}
    shared = reference.keys() & predicted.keys()
    wrong_ids = {
        reference[pos]["id"] for pos in shared
        if predicted[pos] != Decimal(reference[pos]["value"])
    }

    # Fraction(Decimal) preserves every digit even for model outputs that would
    # exceed the precision of the default Decimal arithmetic context.
    values = {reference[pos]["id"]: Fraction(predicted[pos]) for pos in shared}
    flagged = set()
    violated = []
    passed = unevaluable = 0
    for index, relation in enumerate(unit["relations"]):
        sources = relation["sources"]
        if relation["type"] == "sum":
            participants = [*sources, relation["target"]]
            expected = values.get(relation["target"])
            default_tol = "0"
        elif relation["type"] == "percent-closure":
            participants = sources
            expected = Fraction(relation.get("total", "100"))
            default_tol = "0.05"
        else:
            raise ValueError(f"unknown reference relation type: {relation['type']}")
        if any(cid not in values for cid in participants):
            unevaluable += 1
            continue
        total = sum(values[cid] for cid in sources)
        if abs(total - expected) > Fraction(relation.get("tol", default_tol)):
            violated.append(index)
            flagged.update(participants)
        else:
            passed += 1

    standalone = {cell["id"] for cell in unit["cells"] if cell["role"] == "standalone"}
    return {
        "matches": len(shared) - len(wrong_ids),
        "wrong": len(wrong_ids),
        "missing": len(reference) - len(shared),
        "extra": len(predicted) - len(shared),
        "positions": len(reference) + len(predicted) - len(shared),
        "structural_failure": failure,
        "invalid_values": invalid,
        "relations_passed": passed,
        "relations_violated": len(violated),
        "relations_unevaluable": unevaluable,
        "violated_relation_indices": violated,
        "wrong_in_violated_relation": len(wrong_ids & flagged),
        "wrong_standalone": len(wrong_ids & standalone),
        "wrong_unflagged": len(wrong_ids - flagged - standalone),
    }
