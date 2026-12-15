"""Does onscreenonly read keep the text a person sees? Checked on real READMEs.

For pages where the full scan found no hidden text at all, everything html2text writes out is text
a person can see, so onscreenonly read should keep it. We report, per page, the share of html2text's
distinct words (link addresses left out) that are also in onscreenonly read's output, the same share
for trafilatura, and how long the outputs are.
For a random sample of all pages we also report how often something was removed and why.

The README text is not shipped with the repo (see DATASET.md); this needs data/wild/*_wild.jsonl.gz.

  python3 scripts/reader_fidelity.py [--per-set N] [--out FILE]
"""
import argparse
import gzip
import json
import os
import random
import re
import statistics
import sys
import unicodedata

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "scripts"))
from reader_bench import md_to_html  # noqa: E402
from onscreenonly.read import read_pages  # noqa: E402

W = re.compile(r"[^\W_]+")


URL = re.compile(r"\]\([^)\s]*\)|<?(?:https?|mailto):[^\s)>\]]+>?")


def wordset(t):
    """Distinct words of the text, link addresses left out (people read link text, not addresses)."""
    return set(W.findall(unicodedata.normalize("NFKC", URL.sub("] ", t)).lower()))


def main():
    import html2text
    import trafilatura
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-set", type=int, default=200)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--out", default=os.path.join(HERE, "data", "reader_fidelity.json"))
    a = ap.parse_args()
    res = {r["id"]: r for r in map(json.loads, gzip.open(os.path.join(HERE, "data", "wild", "results.jsonl.gz")))}
    rnd = random.Random(7)
    out = {}
    for s in ("github_wild", "npm_wild", "pypi_wild"):
        pages = [json.loads(l) for l in gzip.open(os.path.join(HERE, "data", "wild", s + ".jsonl.gz"))]
        clean = [p for p in pages if res.get(p["id"], {}).get("hidden_pieces") == 0 and len(p["content"]) > 200]
        clean = rnd.sample(clean, min(a.per_set, len(clean)))
        anyp = rnd.sample(pages, min(a.per_set, len(pages)))
        h = html2text.HTML2Text()
        h.body_width = 0
        h.ignore_images = True
        htmls = md_to_html([p["content"] for p in clean])
        refs = [h.handle(x) for x in htmls]
        traf = [trafilatura.extract(x, output_format="markdown") or "" for x in htmls]
        reads = read_pages([(p["id"], p["content"], p["kind"]) for p in clean], concurrency=a.concurrency)
        recall, ratio, worst, trecall = [], [], [], []
        for p, ref, rd, tr in zip(clean, refs, reads, traf):
            R, O = wordset(ref), wordset(rd["markdown"])
            if not R:
                continue
            rc = len(R & O) / len(R)
            trecall.append(len(R & wordset(tr)) / len(R))
            recall.append(rc)
            ratio.append(len(rd["markdown"]) / max(1, len(ref)))
            worst.append((rc, p["id"], sorted(R - O)[:15]))
        reads2 = read_pages([(p["id"], p["content"], p["kind"]) for p in anyp], concurrency=a.concurrency)
        why = {}
        touched = 0
        for rd in reads2:
            if rd["removed"]:
                touched += 1
            for w, n in rd["removed"].items():
                why[w] = why.get(w, 0) + n
        worst.sort()
        out[s] = {
            "clean_pages": len(recall),
            "median_word_recall": round(statistics.median(recall), 4),
            "mean_word_recall": round(statistics.mean(recall), 4),
            "pages_recall_ge_0.98": sum(r >= 0.98 for r in recall),
            "median_length_ratio": round(statistics.median(ratio), 3),
            "trafilatura_median_word_recall": round(statistics.median(trecall), 4),
            "trafilatura_mean_word_recall": round(statistics.mean(trecall), 4),
            "lowest": [{"id": i, "recall": round(r, 3), "missing": m} for r, i, m in worst[:5]],
            "sample_pages": len(reads2), "pages_with_removals": touched,
            "errors": sum(1 for r in reads + reads2 if r.get("error")), "removed_by_reason": why,
        }
        print(s, json.dumps(out[s], ensure_ascii=False)[:1500], flush=True)
    json.dump(out, open(a.out, "w"), indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
