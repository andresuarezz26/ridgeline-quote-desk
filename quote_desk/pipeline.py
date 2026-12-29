"""One RFQ in, one draft out. A person approves every draft; nothing is sent from here."""
import re
import time

from .extract import check_against_source, extract
from .readers import NeedsReview, read_rfq

THRESHOLD = 0.8  # below this, a person must look at the line (see README, Evaluation)
# These go to a person however good the part match is.
ALWAYS_REVIEW = {"missing_quantity", "changed_in_thread", "unit_unclear", "unit_mismatch", "not_in_source",
                 "quantity_not_in_source", "part_number_not_in_source", "discontinued_replaced", "needs_human_review"}
PART_LIKE = r"\b(?:RL\d{6}|APX-[A-Z0-9-]+|NF-\d+|MRD\d+)\b"


def whole_rfq_review(rfq_id, reason, flag):
    return {"rfq_id": rfq_id, "customer_id": None, "lines": [{
        "line": 1, "as_written": "entire RFQ", "quantity": None, "unit": None, "ridgeline_part_number": None,
        "match_method": None, "confidence": 0.0, "needs_review": True, "flags": [flag], "note": reason}]}


def build_line(n, line, text, matcher):
    flags = check_against_source(line, text)
    part, method, conf, match_flags, notes = matcher.match(line)
    unit, unit_flags, unit_notes = matcher.unit(line.unit, part, method)
    flags += match_flags + unit_flags
    notes = ([line.note] if line.note else []) + notes + unit_notes
    if line.quantity is None:
        flags.append("missing_quantity")
    if line.changed_in_thread:
        flags.append("changed_in_thread")
    conf = round(max(0.0, min(1.0, conf)), 2)
    qty = line.quantity
    return {
        "line": n, "as_written": line.as_written,
        "quantity": int(qty) if qty is not None and qty == int(qty) else qty,
        "unit": unit, "ridgeline_part_number": part, "match_method": method, "confidence": conf,
        "needs_review": conf < THRESHOLD or bool(ALWAYS_REVIEW & set(flags)),
        "flags": flags, "note": "; ".join(notes) or None}


def process(path, matcher):
    """Return (draft, stats). Any failure becomes a draft marked for review, never a lost RFQ."""
    start, usage, rfq = time.time(), None, None
    try:
        text = read_rfq(path)
        rfq, usage = extract(text)
        lines = [build_line(i, l, text, matcher) for i, l in enumerate(rfq.lines, 1)]
        if not lines:
            raise NeedsReview("no line items found", "extraction_failed")
        seen = " ".join(f"{l.part_number or ''} {l.as_written}" for l in rfq.lines).upper()
        for number in sorted(set(re.findall(PART_LIKE, text.upper()))):
            if number not in seen:
                extra = whole_rfq_review("", "part number in the RFQ but in no extracted line", "possibly_missed")["lines"][0]
                lines.append({**extra, "line": len(lines) + 1, "as_written": number})
        customer = matcher.customer(rfq.customer_name, rfq.sender_email)
        draft = {"rfq_id": path.stem, "customer_id": customer["customer_id"] if customer else None,
                 "customer_name": customer["name"] if customer else rfq.customer_name,
                 "lines": lines, "non_item_rows": rfq.non_item_rows}
    except NeedsReview as e:
        draft = whole_rfq_review(path.stem, str(e), e.flag)
    except Exception as e:  # API error, cut-off or invalid answer
        draft = whole_rfq_review(path.stem, f"extraction failed ({type(e).__name__})", "extraction_failed")
    stats = {"seconds": round(time.time() - start, 1),
             "input_tokens": usage.input_tokens if usage else 0,
             "output_tokens": usage.output_tokens if usage else 0,
             "inference_geo": getattr(usage, "inference_geo", None) if usage else None,
             "extracted": rfq.model_dump() if rfq else None}
    return draft, stats
