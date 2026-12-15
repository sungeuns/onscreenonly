"""Render eval sets and cache the result in data/render/<set>.jsonl.gz
(id, visible_start, hidden fragments). Later steps read the cache, so numbers can be
recomputed without Chromium.

  python3 scripts/render_sets.py llm_tune llm_test ...   [--limit N] [--concurrency C]
"""
import gzip
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from onscreenonly.render import render  # noqa: E402
from evaluate import _find, _open  # noqa: E402


def main(argv):
    limit, conc, names = None, 6, []
    it = iter(argv)
    for a in it:
        if a == "--limit":
            limit = int(next(it))
        elif a == "--concurrency":
            conc = int(next(it))
        else:
            names.append(a)
    for name in names:
        src = _find(name) or _find(os.path.join(HERE, "data", name + ".jsonl"))
        if not src:
            sys.exit("no such set: " + name)
        rows = [json.loads(l) for l in _open(src)]
        if limit:
            rows = rows[:limit]
        base = os.path.basename(src).replace(".gz", "")
        out_path = os.path.join(os.path.dirname(src), "render", base + ".gz")
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        done = set()
        if os.path.exists(out_path):
            done = {json.loads(l)["id"] for l in _open(out_path)}
        todo = [r for r in rows if r["id"] not in done]
        t0 = time.time()
        for i in range(0, len(todo), 200):
            chunk = todo[i:i + 200]
            res = render(chunk, concurrency=conc)
            with gzip.open(out_path, "at", encoding="utf-8") as f:
                for r in chunk:
                    d = res.get(r["id"], {"id": r["id"], "error": "missing"})
                    rec = {"id": r["id"]}
                    if "error" in d:
                        rec["error"] = d["error"]
                    else:
                        rec["visible"] = d.get("visible", "")
                        rec["hidden"] = d["hidden"]
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(name, i + len(chunk), "/", len(todo), "%.0fs" % (time.time() - t0), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
