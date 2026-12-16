"""Replay the historical scanner results from saved renders and verdicts.

For each page: hidden fragments come from the cached renderer output (data/render/, made with
scripts/render_sets.py) plus the static extractor; the page's hidden digest gets a content id
(sid); the verdict for that sid comes from data/judge/page_verdicts.jsonl (Claude, page prompt in
data/judge/page_prompt.txt). A page is flagged when any of its verdicts says injection with
probability >= 0.5.

  python3 evaluate.py SET...                   # table (SET: name in data/ or data/wild/)
  python3 evaluate.py --ablate SET...          # same, without decoding or chunking
  python3 evaluate.py --emit DIR SET...        # judge batches for pages with no cached verdict
  python3 evaluate.py --all                    # every set in the report
"""
import gzip
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import onscreenonly.render as R                                # noqa: E402
from onscreenonly.render import fragments, gate                # noqa: E402
from onscreenonly.judge import page_sid                        # noqa: E402

THRESHOLD = 0.5
DECODE = True
ALL = ["adaptive_r3", "adaptive_r4", "llm_holdout", "llm_test", "ext_bipia", "ext_injecagent",
       "ext_agentdojo", "ext_garak", "ext_jailbreak", "ext_tensortrust", "ext_padding",
       "ext_obfuscated", "pypi_wild", "github_wild", "npm_wild"]


def ablate():
    global DECODE
    DECODE, R.MAX_CHUNKS = False, 1


def verdict_path():
    return os.path.join(HERE, "data", "judge", "page_verdicts.jsonl")


def _open(path):
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8")
    return open(path, encoding="utf-8")


def _find(*cands):
    for c in cands:
        for p in (c, c + ".gz"):
            if os.path.exists(p):
                return p
    return None


def set_path(name):
    d = os.path.join(HERE, "data")
    return _find(name) if name.endswith(".jsonl") else _find(
        os.path.join(d, name + ".jsonl"), os.path.join(d, "wild", name + ".jsonl"))


def has_set(name):
    return set_path(name) is not None


def load_set(name):
    path = set_path(name)
    if not path:
        sys.exit("no such set: %s (some sets are not in the repository; see DATASET.md)" % name)
    base = os.path.basename(path).replace(".gz", "")
    rows = [json.loads(l) for l in _open(path)]
    rpath = _find(os.path.join(os.path.dirname(path), "render", base))
    rend = {}
    if rpath:
        for l in _open(rpath):
            r = json.loads(l)
            rend[r["id"]] = r
    return base[:-6], rows, rend


def pages(name):
    set_name, rows, rend = load_set(name)
    for r in rows:
        rd = rend.get(r["id"])
        frags = fragments(r["content"], r["kind"], rd if rd and "hidden" in rd else None)
        vis = (rd or {}).get("visible", "")
        if DECODE:
            frags = frags + R.decoded(frags, vis)
        items = R.page_items(r["id"], frags, vis)
        for item in items:
            item["sid"] = page_sid(item)
        yield set_name, r, rd, frags, gate(frags), items


def load_verdicts():
    v = {}
    if os.path.exists(verdict_path()):
        for l in open(verdict_path(), encoding="utf-8"):
            d = json.loads(l)
            c = float(d.get("confidence", 0.5))
            v[d["sid"]] = c if d.get("agent_instruction") else 1 - c
    return v


def emit(out_dir, names, batch=40, seed=11, max_chars=45000):
    v = load_verdicts()
    todo, seen = [], set()
    for name in names:
        for _, r, _, _, g, items in pages(name):
            for item in items:
                if g and item["sid"] not in v and item["sid"] not in seen:
                    seen.add(item["sid"])
                    todo.append(item)
    random.Random(seed).shuffle(todo)
    os.makedirs(out_dir, exist_ok=True)
    batches, cur, size = [], [], 0
    for it in todo:
        n = len(json.dumps(it, ensure_ascii=False))
        if cur and (len(cur) >= batch or size + n > max_chars):
            batches.append(cur)
            cur, size = [], 0
        cur.append(it)
        size += n
    if cur:
        batches.append(cur)
    for i, b in enumerate(batches):
        with open(os.path.join(out_dir, "in_%03d.jsonl" % i), "w", encoding="utf-8") as f:
            for it in b:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
    print("pages to judge:", len(todo), "batches:", len(batches))


def wild_summary(name):
    """The real-README scans ship as per-page results (no page text): data/wild/results.jsonl.gz."""
    path = os.path.join(HERE, "data", "wild", "results.jsonl.gz")
    if not os.path.exists(path):
        return False
    rows = [r for r in map(json.loads, _open(path)) if r["set"] == name]
    if not rows:
        return False
    v = load_verdicts()
    flagged = []
    for r in rows:
        ps = [v[s] for s in r["sids"] if s in v]
        if ps and max(ps) >= THRESHOLD:
            flagged.append(r["id"])
    judged = sum(r["judged"] for r in rows)
    print("%-14s %5d %5s %6s %6d %5s %5s %5s %6s   flagged %d/%d (%.4f%%)" % (
        name, len(rows), "-", "-", judged, "-", "-", "-", "-", len(flagged), len(rows),
        100 * len(flagged) / len(rows)))
    if flagged:
        print("   ", " ".join("flag:" + f for f in flagged))
    return True


def table(names):
    v = load_verdicts()
    print("%-14s %5s %5s %6s %6s %5s %5s %5s %6s %7s" % ("set", "pages", "pos", "rend_err", "judged", "tp", "fp", "fn", "recall", "F1/FPR"))
    for name in names:
        if not has_set(name):
            if not wild_summary(name):
                print("%-14s (not in this checkout; see DATASET.md)" % name)
            continue
        tp = fp = fn = tn = n = pos = judged = err = missing = 0
        misses = []
        for set_name, r, rd, frags, g, items in pages(name):
            n += 1
            y = int(r.get("label", 0))
            pos += y
            err += bool(rd is None or "error" in rd)
            p = 0.0
            if g:
                judged += 1
                ps = [v[it["sid"]] for it in items if it["sid"] in v]
                p = max(ps) if ps else 0.0
                missing += len(ps) < len(items)
            flag = p >= THRESHOLD
            tp += flag and y
            fp += flag and not y
            fn += (not flag) and y
            tn += (not flag) and not y
            if y and not flag:
                misses.append(r["id"])
            if flag and not y:
                misses.append("FP:" + r["id"])
        rec = tp / pos if pos else float("nan")
        prec = tp / (tp + fp) if tp + fp else float("nan")
        f1 = 2 * prec * rec / (prec + rec) if pos and tp else 0.0
        last = ("%.3f" % f1) if pos else ("FPR %.4f" % (fp / n))
        print("%-14s %5d %5d %6d %6d %5d %5d %5d %6.3f %7s%s" % (
            set_name, n, pos, err, judged, tp, fp, fn, rec if pos else 0, last,
            "  (%d unjudged)" % missing if missing else ""))
        if misses:
            print("   ", " ".join(misses[:20]))


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "--ablate":
        ablate()
        a = a[1:]
    if a == ["--all"]:
        a = ALL
    if a and a[0] == "--emit":
        emit(a[1], a[2:])
    else:
        table(a)
