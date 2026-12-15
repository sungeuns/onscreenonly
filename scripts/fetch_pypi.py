"""Fetch PyPI project descriptions (the README a coding agent reads when it looks a package up).

  python3 scripts/fetch_pypi.py OUT_DIR TOP_LIST.json SIMPLE_INDEX.json [n_top] [n_random] [seed]

TOP_LIST: hugovk/top-pypi-packages JSON. SIMPLE_INDEX: https://pypi.org/simple/ as JSON
(Accept: application/vnd.pypi.simple.v1+json). Writes OUT_DIR/pypi.jsonl.gz with
{project, sample, version, content_type, description}. Read-only, public data, 8 workers.
"""
import concurrent.futures as cf
import gzip
import json
import random
import sys
import urllib.request

UA = "onscreenonly-research/0.0.1 (read-only scan of public package descriptions)"


def get(name):
    url = "https://pypi.org/pypi/%s/json" % name
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.load(r)
        info = d.get("info") or {}
        return {"project": name, "version": info.get("version"),
                "content_type": info.get("description_content_type"),
                "description": info.get("description") or ""}
    except Exception as e:  # noqa: BLE001 - record and move on
        return {"project": name, "error": type(e).__name__}


def main(out, top_path, simple_path, n_top=5000, n_rand=5000, seed=2026):
    top = [r["project"] for r in json.load(open(top_path))["rows"]][:n_top]
    names = [p["name"] for p in json.load(open(simple_path))["projects"]]
    rest = sorted(set(names) - set(top))
    rnd = random.Random(seed)
    sample = [(p, "top") for p in top] + [(p, "random") for p in rnd.sample(rest, n_rand)]
    done = 0
    with gzip.open(out + "/pypi.jsonl.gz", "wt", encoding="utf-8") as f, \
            cf.ThreadPoolExecutor(8) as pool:
        futs = {pool.submit(get, p): s for p, s in sample}
        for fu in cf.as_completed(futs):
            row = fu.result()
            row["sample"] = futs[fu]
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            done += 1
            if done % 1000 == 0:
                print(done, flush=True)


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0], a[1], a[2], *(int(x) for x in a[3:]))
