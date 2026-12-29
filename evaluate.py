"""python evaluate.py   Scores outputs/ against the three answer keys and writes evaluation/results.json.

This is the only file that reads data/answer_key/. The pipeline never does.
"""
import json
from difflib import SequenceMatcher
from pathlib import Path

from quote_desk.extract import ExtractedLine
from quote_desk.match import Matcher
from quote_desk.pipeline import ALWAYS_REVIEW, THRESHOLD

ROOT = Path(__file__).parent
SWEEP = [0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def similar(a, b):
    """1.0 when one text contains the other: the key sometimes has only the part number."""
    short, long = sorted((set(a.lower().split()), set(b.lower().split())), key=len)
    return 1.0 if short and short <= long else SequenceMatcher(None, a.lower(), b.lower()).ratio()


def align(expected, actual):
    """Pair lines by text, so one missed line doesn't shift every line after it."""
    pairs, free = [], list(actual)
    for e in expected:
        best = max(free, key=lambda a: similar(e["as_written"], a["as_written"]), default=None)
        if best and similar(e["as_written"], best["as_written"]) >= 0.4:
            free.remove(best)
            pairs.append((e, best))
        else:
            pairs.append((e, None))
    return pairs, free


def ratio(a, b):
    return round(a / b, 3) if b else None


def stress(keyed, matcher, hide_answer):
    """Match the same labeled lines from their description only, without the cross-reference.

    With hide_answer, the right product is also removed from the catalog, so every match is
    wrong. That shows how confident the matcher can be when it is wrong.
    """
    tries = []
    for e, trace in keyed:
        if not e["expected_part_number"] or not trace["description"] or trace["reference"] != "none":
            continue
        line = ExtractedLine(**{**trace, "part_number": None})
        saved = matcher.tokens.pop(e["expected_part_number"]) if hide_answer else None
        part, _, conf, _, _ = matcher.match(line)
        if hide_answer:
            matcher.tokens[e["expected_part_number"]] = saved
        tries.append((part, e["expected_part_number"], round(conf, 2), e["as_written"]))
    return tries


def main():
    pairs, extras, keyed, customers = [], 0, [], []
    for key_path in sorted((ROOT / "data/answer_key").glob("*.json")):
        key, out = load(key_path), load(ROOT / "outputs" / key_path.name)
        matched, free = align(key["lines"], out["lines"])
        extras += len(free)
        customers.append(key["customer_id"] == out["customer_id"])
        pairs += [(key["rfq_id"], e, a) for e, a in matched]
        trace = ROOT / "traces" / key_path.name
        if trace.exists():
            keyed += [(e, a) for e, a in align(key["lines"], load(trace)["lines"])[0] if a]

    n = len(pairs)
    qty = [bool(a) and a["quantity"] == e["quantity"] for _, e, a in pairs]
    unit = [bool(a) and a["unit"] == e["unit"] for _, e, a in pairs]
    both = sum(q and u for q, u in zip(qty, unit))
    extraction = ratio(both, n + extras)
    proposed = [(e, a) for _, e, a in pairs if a and a["ridgeline_part_number"]]
    correct = [(e, a) for e, a in proposed if a["ridgeline_part_number"] == e["expected_part_number"]]
    has_part = [e for _, e, _ in pairs if e["expected_part_number"]]
    precision, recall = ratio(len(correct), len(proposed) + extras), ratio(len(correct), len(has_part))

    print(f"Labeled lines: {n}   missed: {sum(a is None for _, _, a in pairs)}   invented: {extras}")
    print(f"Extraction accuracy (quantity and unit both right): {both}/{n + extras} = {extraction}")
    print(f"  quantity {sum(qty)}/{n}, unit {sum(unit)}/{n}, customer {sum(customers)}/{len(customers)}")
    print(f"Match precision: {len(correct)}/{len(proposed) + extras} = {precision}")
    print(f"Match recall:    {len(correct)}/{len(has_part)} = {recall}")
    print("\nDifferences from the answer key:")
    wrong = 0
    for rfq, e, a in pairs:
        problems = ["line missed"] if a is None else [
            f"{name}: got {got!r}, expected {want!r}" for name, got, want in (
                ("quantity", a["quantity"], e["quantity"]), ("unit", a["unit"], e["unit"]),
                ("part", a["ridgeline_part_number"], e["expected_part_number"]),
                ("method", a["match_method"], e["match_method"]),
                ("missing flags", None, [f for f in e.get("flags", []) if f not in a["flags"]] or None)) if got != want]
        if problems:
            wrong += 1
            print(f"  {rfq} line {e['line']} ({e['as_written'][:40]}): {'; '.join(problems)}")
    if not wrong:
        print("  none")

    def right(e, a):
        return (a["ridgeline_part_number"], a["quantity"], a["unit"]) == (e["expected_part_number"], e["quantity"], e["unit"])

    def silent_errors(threshold):
        """Lines a specialist would not be asked to check, and how many of those are wrong."""
        auto = [(e, a) for _, e, a in pairs if a and a["confidence"] >= threshold and not ALWAYS_REVIEW & set(a["flags"])]
        return len(auto), sum(not right(e, a) for e, a in auto)

    print("\nThreshold sweep (review = below the threshold, or a flag that always needs a person):")
    print("  threshold  not sent to review  silent errors  review rate")
    sweep = []
    for t in SWEEP:
        auto, bad = silent_errors(t)
        sweep.append({"threshold": t, "not_reviewed": auto, "silent_errors": bad, "review_rate": ratio(n - auto, n)})
        print(f"  {t:<9}  {auto:<18}  {bad:<13}  {n - auto}/{n}{'   <- chosen' if t == THRESHOLD else ''}")
    auto, silent = silent_errors(THRESHOLD)

    extra = {"labeled_lines": n, "missed_lines": sum(a is None for _, _, a in pairs), "invented_lines": extras,
             "quantity_accuracy": ratio(sum(qty), n), "unit_accuracy": ratio(sum(unit), n),
             "customer_accuracy": ratio(sum(customers), len(customers)),
             "silent_errors": silent, "review_rate": ratio(n - auto, n), "threshold_sweep": sweep}
    if keyed:
        matcher = Matcher(ROOT / "data")
        plain, hidden = stress(keyed, matcher, False), stress(keyed, matcher, True)
        plain_right = sum(p == want for p, want, _, _ in plain)
        fooled = sorted((c, text, p) for p, _, c, text in hidden if p)
        print(f"\nStress test 1, no cross-reference: {plain_right}/{len(plain)} right from the description alone")
        for p, want, c, text in plain:
            if p != want:
                print(f"  {text[:44]:44} got {p} at {c}, expected {want}")
        print(f"Stress test 2, right product removed: {len(hidden) - len(fooled)}/{len(hidden)} correctly found nothing")
        for c, text, p in fooled:
            print(f"  {text[:44]:44} wrongly matched {p} at {c}")
        extra["stress_no_cross_reference"] = {"lines": len(plain), "right": plain_right,
                                              "wrong_at_threshold": sum(bool(p) and p != w and c >= THRESHOLD for p, w, c, _ in plain)}
        extra["stress_right_product_removed"] = {"lines": len(hidden), "wrong_matches": len(fooled),
                                                 "highest_wrong_confidence": max((c for c, _, _ in fooled), default=None),
                                                 "wrong_at_threshold": sum(c >= THRESHOLD for c, _, _ in fooled)}

    print(f"\nSUMMARY at threshold {THRESHOLD}, {n} labeled lines")
    print(f"  1. Extraction accuracy  {extraction:.1%}  ({both}/{n + extras}, quantity and unit both right)")
    print(f"  2. Match precision      {precision:.1%}  ({len(correct)}/{len(proposed) + extras} suggested parts are right)")
    print(f"  3. Match recall         {recall:.1%}  ({len(correct)}/{len(has_part)} expected parts found)")
    print(f"  4. Silent errors        {silent}       (wrong lines not marked for review)")
    print(f"  5. Review rate          {(n - auto) / n:.1%}  ({n - auto}/{n} lines sent to a person)")
    (ROOT / "evaluation").mkdir(exist_ok=True)
    (ROOT / "evaluation/results.json").write_text(json.dumps({
        "threshold": THRESHOLD, "extraction_accuracy": extraction, "match_precision": precision,
        "match_recall": recall, "additional_metrics": extra}, indent=2) + "\n")
    print("\nWrote evaluation/results.json")


if __name__ == "__main__":
    main()
