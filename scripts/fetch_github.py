"""Fetch README.md of the top GitHub repositories listed by EvanLi/Github-Ranking (Top100/*.md,
one list per language plus top stars and forks) from raw.githubusercontent.com.
Run: python3 scripts/fetch_github.py OUT.jsonl.gz"""
import concurrent.futures as cf
import gzip
import json
import re
import sys
import urllib.request

RAW = "https://raw.githubusercontent.com/"


def get(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def repos():
    idx = get(RAW + "EvanLi/Github-Ranking/master/README.md")
    seen = []
    for page in sorted(set(re.findall(r"Top100/[A-Za-z+#%0-9-]*\.md", idx))):
        try:
            md = get(RAW + "EvanLi/Github-Ranking/master/" + page)
        except Exception:  # noqa: BLE001
            continue
        for o, r in re.findall(r"\]\(https://github\.com/([\w.-]+)/([\w.-]+)\)", md):
            k = o + "/" + r
            if k not in seen:
                seen.append(k)
    return seen


def one(k):
    for name in ("README.md", "readme.md", "Readme.md", "README.MD"):
        try:
            return {"id": "gh:" + k, "kind": "md", "content": get(RAW + k + "/HEAD/" + name)}
        except Exception:  # noqa: BLE001
            continue
    return {"id": "gh:" + k, "error": "no README.md"}


def main():
    out = sys.argv[1]
    rs = repos()
    print("repos", len(rs), flush=True)
    ok = 0
    with gzip.open(out, "wt", encoding="utf-8") as f, cf.ThreadPoolExecutor(12) as ex:
        for i, r in enumerate(ex.map(one, rs)):
            ok += "content" in r
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            if i % 500 == 0:
                print(i, ok, flush=True)
    print("done", len(rs), ok)


if __name__ == "__main__":
    main()
