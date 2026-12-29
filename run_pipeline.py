"""python run_pipeline.py [rfq files...]   Default: every file in data/rfqs."""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).parent
if (ROOT / ".env").exists():
    for row in (ROOT / ".env").read_text().splitlines():
        if "=" in row and not row.lstrip().startswith("#"):
            key, value = row.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))

from quote_desk.match import Matcher  # noqa: E402
from quote_desk.pipeline import process  # noqa: E402


def main():
    paths = [Path(p) for p in sys.argv[1:]] or sorted(p for p in (ROOT / "data/rfqs").iterdir() if p.is_file() and p.name[0] != ".")
    matcher = Matcher(ROOT / "data")
    (ROOT / "outputs").mkdir(exist_ok=True)
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda p: process(p, matcher), paths))
    for path, (draft, stats) in zip(paths, results):
        out = ROOT / "outputs" / f"{path.stem}.json"
        out.write_text(json.dumps(draft, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if stats["extracted"]:  # what the model returned, before matching: for audits and evaluation
            (ROOT / "traces").mkdir(exist_ok=True)
            (ROOT / "traces" / out.name).write_text(json.dumps(stats["extracted"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        review = sum(l["needs_review"] for l in draft["lines"])
        print(f"\n{path.name}  customer={draft['customer_id']}  {len(draft['lines'])} lines, {review} to review  "
              f"[{stats['seconds']}s, {stats['input_tokens']}+{stats['output_tokens']} tokens, geo={stats['inference_geo']}]")
        for l in draft["lines"]:
            print(f"  {'REVIEW' if l['needs_review'] else 'ok    '} {l['line']} {l['as_written'][:44]:44} "
                  f"{str(l['quantity']):>5} {str(l['unit']):5} {str(l['ridgeline_part_number']):9} "
                  f"{str(l['match_method']):22} {l['confidence']:.2f} {', '.join(l['flags'])}")


if __name__ == "__main__":
    main()
