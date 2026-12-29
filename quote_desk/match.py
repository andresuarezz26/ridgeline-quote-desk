"""Match a line to a Ridgeline part in code: exact number, cross-reference, description."""
import csv
import math
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

STALE_AFTER_DAYS = 730
NUMBER = r"\d+-\d+/\d+|\d+/\d+|\d+\.\d+|\d+"
STOPWORDS = {"x", "in", "inch", "the", "a", "an", "of", "for", "to", "and", "with", "or", "per", "both", "side"}
PHRASES = [  # trade shorthand -> catalog wording
    (r"\bhex (?:head )?bolts?\b|\bbolts?\b", "hex cap screw"), (r"\bhyd\b\.?", "hydraulic"),
    (r"\bfp\b", "full port"), (r"\bss\b", "stainless steel"), (r"\bgr\.? ?(?=\d)", "grade "),
    (r"\bpush[- ]in\b", "push to connect"), (r"\bbrgs?\b", "bearing"), (r"\blarge\b", "l"),
    (r"\bmedium\b", "m"), (r"\bsmall\b", "s"), (r"\bthk\b", "thick"), (r"\bgal\b", "gallon"),
    (r"\b90 elbow\b", "90 deg elbow"),
]
# Words where a different choice means a different part, even if every number agrees.
EXCLUSIVE = [{"brass", "stainless", "galvanized"}, {"s", "m", "l", "xl"}, {"sealed", "shielded"},
             {"cellulose", "glass"}, {"straight", "elbow", "tee"}, {"screw", "nut", "washer"},
             {"buna", "viton", "epdm"}]
UNITS = {"EA": "ea each pc pcs piece pieces", "BX": "bx box boxes", "CS": "cs case cases", "PR": "pr pair pairs",
         "PK": "pk pack packs", "RL": "rl roll rolls", "FT": "ft foot feet", "PAIL": "pail pails"}
UNIT_LOOKUP = {word: code for code, words in UNITS.items() for word in words.split()}


def norm_part(value):
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def norm_unit(value):
    if not value:
        return None
    word = value.strip().lower().rstrip(".")
    return UNIT_LOOKUP.get(word, value.strip().upper())


def tokenize(text):
    """Return (specs, words). Specs contain a digit and must agree exactly."""
    t = text.lower().replace("″", '"').replace("”", '"').replace('"', " in ")
    for pattern, replacement in PHRASES:
        t = re.sub(pattern, replacement, t)
    t = re.sub(r"(\d)\s*#", r"\1 lb", t)
    t = re.sub(r"\b(\d+) (\d+/\d+)\b", r"\1-\2", t)               # 1 1/2 -> 1-1/2
    t = re.sub(r"(?<![\d-])(\d+/\d+)-(\d+)\b", r"\1 \2", t)        # 1/2-13 -> 1/2 13
    t = re.sub(rf"({NUMBER})[ -]?(hp|rpm|phase|micron|lb|gallon|mil)\b", r"\1\2", t)
    t = re.sub(r"\baw ?(\d+)", r"aw\1", t)
    specs, words = set(), set()
    for tok in re.findall(r"\d+(?:x\d+)+|\d+-\d+/\d+|\d+/\d+|\d+\.\d+[a-z]*|[a-z0-9]+", t):
        if any(c.isdigit() for c in tok):
            specs.add(tok.lstrip("0") or tok)
        elif tok not in STOPWORDS:
            words.add(tok[:-1] if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss") else tok)
    return specs, words


def conflicts(asked, product):
    """What the customer asked for that this product contradicts. Both are (specs, words)."""
    found = asked[0] - product[0]
    for group in EXCLUSIVE:
        wanted, offered = asked[1] & group, product[1] & group
        if wanted and offered and not wanted & offered:
            found |= wanted
    return found


class Matcher:
    def __init__(self, data_dir):
        def load(name):
            with open(Path(data_dir) / name, newline="", encoding="utf-8") as f:
                return list(csv.DictReader(f))

        self.products = {p["part_number"]: p for p in load("products.csv")}
        self.customers = load("customers.csv")
        self.xref = defaultdict(list)
        for row in load("cross_reference.csv"):
            self.xref[norm_part(row["competitor_part_number"])].append(row)
        self.tokens = {pn: tokenize(p["description"]) for pn, p in self.products.items()}
        counts = Counter(tok for specs, words in self.tokens.values() for tok in specs | words)
        self.idf = {tok: math.log(1 + len(self.products) / n) for tok, n in counts.items()}
        self.unknown_idf = math.log(1 + len(self.products))

    def customer(self, name, email):
        def squash(s):
            return re.sub(r"[^a-z0-9]", "", s.lower())

        keys = [squash(name)] if name else []
        if email and "@" in email:
            keys.append(squash(email.split("@")[1].rsplit(".", 1)[0]))
        for key in keys:
            hits = [c for c in self.customers
                    if len(key) >= 6 and (squash(c["name"]).startswith(key) or key.startswith(squash(c["name"])))]
            if len(hits) == 1:
                return hits[0]
        return None

    def by_description(self, description):
        """Best candidates as (score, part_number). Any conflicting spec rules a part out."""
        specs, words = tokenize(description)
        query = specs | words
        if not words and not specs:
            return []
        total = sum(self.idf.get(t, self.unknown_idf) for t in query)
        scored = []
        for pn, (p_specs, p_words) in self.tokens.items():
            if self.products[pn]["status"] != "active" or conflicts((specs, words), (p_specs, p_words)):
                continue
            score = sum(self.idf[t] for t in query & (p_specs | p_words)) / total
            if score >= 0.5:
                scored.append((score, pn))
        return sorted(scored, reverse=True)

    def match(self, line, today=None):
        """Return part, method, confidence, flags and notes for one extracted line."""
        today = today or date.today()
        flags, notes, part, method, conf = [], [], None, None, 0.0
        number = line.part_number

        rl = re.search(r"\bRL\d{6}\b", (number or line.as_written).upper())
        if rl and rl.group() in self.products:
            part, method, conf = rl.group(), "ridgeline_part_number", 0.99
        elif rl:
            flags.append("unknown_part_number")

        if part is None and number and not rl:
            rows = self.xref.get(norm_part(number), [])
            targets = {r["ridgeline_part_number"] for r in rows}
            if len(targets) == 1:
                row = rows[0]
                part, method, conf = row["ridgeline_part_number"], "cross_reference", 0.95
                if row["notes"]:
                    conf -= 0.2
                    flags.append("cross_reference_warning")
                    notes.append(f"cross-reference note: {row['notes']}")
                verified = row["last_verified"]
                if not verified or (today - date.fromisoformat(verified)).days > STALE_AFTER_DAYS:
                    conf -= 0.05
                    flags.append("cross_reference_stale")
                if line.description:
                    missing = conflicts(tokenize(line.description), self.tokens[part])
                    if missing:
                        conf -= 0.35
                        flags.append("description_conflict")
                        notes.append("customer asked for, but the matched product differs: " + ", ".join(sorted(missing)))
            elif targets:
                flags.append("cross_reference_conflict")
                notes.append(f"{number} maps to {', '.join(sorted(targets))}")
            else:
                flags.append("not_in_cross_reference")

        blocked = line.reference == "unresolved" or "cross_reference_conflict" in flags
        if part is None and line.description and not blocked:
            found = self.by_description(line.description)
            if found:
                score, best = found[0]
                close = [pn for s, pn in found[1:4] if score - s < 0.05]
                part, method = best, "description"
                conf = 0.92 * score - (0.07 if number else 0)
                if close:
                    conf = min(conf, 0.5)
                    flags.append("ambiguous_match")
                    notes.append("also fits " + ", ".join(close))
            else:
                flags.append("not_carried")

        if part and self.products[part]["status"] != "active":
            replacement = self.products[part]["replaced_by"]
            flags.append("discontinued_replaced" if replacement else "discontinued")
            notes.append(f"{part} is discontinued" + (f", replaced by {replacement}" if replacement else ""))
            part, conf = replacement or None, min(conf, 0.7)
        if line.reference == "unresolved":
            flags += ["unresolved_reference", "needs_human_review"]
        elif line.reference == "resolved":
            conf -= 0.15
            flags.append("resolved_reference")
        if part is None:
            method, conf = None, 0.0
        return part, method, conf, flags, notes

    def unit(self, stated, part, method):
        """Compare the customer's unit with how the part is sold. Never convert silently."""
        unit = norm_unit(stated)
        if part is None:
            return unit, [], []
        product = self.products[part]
        sold = product["unit"]
        if unit is None:
            if sold in ("EA", "PR", "FT") or method == "ridgeline_part_number":
                return sold, [], []
            return None, ["unit_unclear"], [f"no unit given; sold per {sold}: {product['description']}"]
        if unit == sold or (unit == "PAIL" and "pail" in product["description"].lower()):
            return sold, [], []
        return unit, ["unit_mismatch"], [f"customer wrote {unit}, sold per {sold}"]
