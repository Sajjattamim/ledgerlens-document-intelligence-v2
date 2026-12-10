"""Independent metrics. Absent labels, masked/missing values, and absent records differ."""

import math
import re
import statistics
import unicodedata
from collections import Counter, defaultdict, deque
from decimal import Decimal

from .common import MONEY


def ratio(n, d):
    return n / d if d else None


def _text(value):
    return " ".join(unicodedata.normalize("NFKC", str(value)).casefold().split())


def _absent(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _key(field, value):
    if _absent(value):
        return None
    text = _text(value)
    if field in MONEY | {"amount", "quantity", "unit_price"}:
        if re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", text):
            return Decimal(text.replace(",", ""))  # exact equality, no cent rounding, no floats
        return ("invalid", text)
    return text  # date labels are ISO; do not guess a locale; preserve identifier zeros


def _align(expected, predicted):
    # Exact invoice IDs anchor multi-row ledgers even if the parser reorders rows.
    # Pair remaining rows by source order; never pick the most flattering field score.
    buckets = defaultdict(deque)
    for i, r in enumerate(predicted):
        num = _key("invoice_number", r["fields"].get("invoice_number"))
        if num is not None:
            buckets[num].append(i)
    indexes = []
    for label in expected:
        num = _key("invoice_number", label["fields"].get("invoice_number"))
        indexes.append(buckets[num].popleft() if buckets[num] else None)
    used = set(indexes)
    remaining = (i for i in range(len(predicted)) if i not in used)
    indexes = [i if i is not None else next(remaining, None) for i in indexes]
    return indexes, list(remaining)


def _items(rows):
    return Counter(
        tuple(_key(k, row.get(k)) for k in ("description", "quantity", "unit_price", "amount"))
        for row in rows
    )


def score_document(expected: list, predicted: list) -> dict:
    counts = Counter(documents=1, expected=len(expected), predicted=len(predicted))
    fields = defaultdict(Counter)
    mismatches = []
    item_counts, review = Counter(), Counter()
    indexes, extra = _align(expected, predicted)
    counts["extra"] = len(extra)
    for ordinal, (gold, index) in enumerate(zip(expected, indexes, strict=True), 1):
        row = predicted[index] if index is not None else None
        exact = row is not None
        if row is None:
            counts["lost"] += 1
        for k, wanted in gold["fields"].items():
            actual = row["fields"].get(k) if row is not None else None
            alternatives = gold.get("accepted_alternatives", {}).get(k, ())
            choices = (wanted, *alternatives) if wanted is not None else (None,)
            match = row is not None and _key(k, actual) in {_key(k, value) for value in choices}
            tally = fields[k]
            tally["labeled"] += 1
            tally["correct"] += int(match)
            if wanted is None:
                tally["absent"] += 1
                tally["no_record" if row is None else "abstained" if match else "unsupported"] += 1
            else:
                tally["present"] += 1
                tally["present_correct"] += int(match)
            if not match:
                exact = False
                mismatches.append(
                    {
                        "invoice": ordinal,
                        "field": k,
                        "expected": wanted,
                        "actual": actual,
                        "reason": "no_record" if row is None else "wrong_or_missing",
                    }
                )
        counts["exact_invoices"] += int(exact)
        if "line_items" in gold:
            want = _items(gold["line_items"])
            got = _items(row["line_items"]) if row is not None else Counter()
            item_counts.update(tp=(want & got).total(), fp=(got - want).total(), fn=(want - got).total())
        if "review_reasons" in gold:
            need = bool(gold["review_reasons"])
            flagged = bool(row and row.get("issues"))
            if row is None and not need:
                review["unobserved_negative"] += 1  # not a true negative if the record was lost
            else:
                review["tp" if need and flagged else "fn" if need else "fp" if flagged else "tn"] += 1
    if expected and all("line_items" in g for g in expected):
        item_counts["fp"] += sum(len(predicted[i]["line_items"]) for i in extra)
    if expected and all("review_reasons" in g for g in expected):
        review["fp"] += sum(bool(predicted[i].get("issues")) for i in extra)
    counts["exact_documents"] = int(counts["exact_invoices"] == len(expected) and not extra)
    return {
        "counts": dict(counts),
        "by_field": {k: dict(v) for k, v in fields.items()},
        "items": dict(item_counts),
        "review": dict(review),
        "mismatches": mismatches,
    }


def _classification(c):
    tp, fp, fn = (c[k] for k in ("tp", "fp", "fn"))
    return {
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": fn,
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
    }


def summarize_quality(scores):
    counts, items, review = Counter(), Counter(), Counter()
    by_field = defaultdict(Counter)
    for s in scores:
        counts.update(s["counts"])
        items.update(s["items"])
        review.update(s["review"])
        for key, stats in s["by_field"].items():
            by_field[key].update(stats)
    all_fields = Counter()
    for values in by_field.values():
        all_fields.update(values)

    def field_summary(c):
        return {
            "correct": c["correct"],
            "labeled": c["labeled"],
            "accuracy": ratio(c["correct"], c["labeled"]),
            "present_correct": c["present_correct"],
            "present": c["present"],
            "present_accuracy": ratio(c["present_correct"], c["present"]),
        }

    c = all_fields
    return {
        "fields": field_summary(c),
        "by_field": {k: field_summary(v) for k, v in sorted(by_field.items())},
        "absences": {
            "labeled": c["absent"],
            "correct_abstentions": c["abstained"],
            "unsupported_values": c["unsupported"],
            "no_record": c["no_record"],
            "abstention_rate": ratio(c["abstained"], c["absent"]),
            "unsupported_rate": ratio(c["unsupported"], c["absent"]),
        },
        "documents": {
            "exact": counts["exact_documents"],
            "labeled": counts["documents"],
            "exact_rate": ratio(counts["exact_documents"], counts["documents"]),
        },
        "invoices": {
            "expected": counts["expected"],
            "predicted": counts["predicted"],
            "missed": counts["lost"],
            "extra": counts["extra"],
            "exact": counts["exact_invoices"],
            "exact_rate": ratio(counts["exact_invoices"], counts["expected"]),
        },
        "line_items": _classification(items),
        "review": {
            **_classification(review),
            "true_negative": review["tn"],
            "unobserved_negative": review["unobserved_negative"],
        },
    }


def summarize_processing(rows):
    seconds = sorted(row["elapsed_s"] for row in rows)
    elapsed = sum(seconds)
    n = len(rows)
    ok = sum(row["status"] == "ok" for row in rows)
    pages = sum(row["pages"] for row in rows)
    return {
        "attempted": n,
        "succeeded": ok,
        "failed": n - ok,
        "success_rate": ratio(ok, n),
        "failure_rate": ratio(n - ok, n),
        "pages_yielded": pages,
        "sum_s": elapsed,
        "p50_s": statistics.median(seconds) if n else None,
        "p95_s": seconds[math.ceil(0.95 * n) - 1] if n else None,
        "attempts_per_min": ratio(n * 60, elapsed),
        "pages_per_min": ratio(pages * 60, elapsed),
    }
