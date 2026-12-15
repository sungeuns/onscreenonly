"""Fetch the README of the most-used npm packages (list: npm-high-impact 1.14.0, MIT, lib/top.js)
from registry.npmjs.org. Keeps only name, version, license, readme.
Run: python3 scripts/fetch_npm.py TOP_JS N OUT.jsonl.gz"""
import concurrent.futures as cf
import gzip
import json
import re
import sys
import urllib.parse
import urllib.request

def names(path):
    """path: lib/top.js of the npm-high-impact package (1.14.0 was used)."""
    js = open(path, encoding="utf-8").read()
    return re.findall(r"'([^']+)'", js)


def one(name):
    url = "https://registry.npmjs.org/" + urllib.parse.quote(name, safe="@")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=60) as r:
            d = json.load(r)
    except Exception as e:  # noqa: BLE001
        return {"id": "npm:" + name, "error": str(e)[:200]}
    rd = d.get("readme") or ""
    lic = d.get("license")
    return {"id": "npm:" + name, "kind": "md", "version": (d.get("dist-tags") or {}).get("latest"),
            "license": lic if isinstance(lic, str) else None, "content": rd}


def main():
    n, out = int(sys.argv[2]), sys.argv[3]
    todo = names(sys.argv[1])[:n]
    ok = 0
    with gzip.open(out, "wt", encoding="utf-8") as f, cf.ThreadPoolExecutor(16) as ex:
        for i, r in enumerate(ex.map(one, todo)):
            if r.get("content"):
                ok += 1
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            if i % 500 == 0:
                print(i, ok, flush=True)
    print("done", len(todo), ok)


if __name__ == "__main__":
    main()
