"""Look for the first eight normalized payload words in each converter's output.

Shorter payloads use all their words. The historical probe also tries the encodings in
variants(). A match measures retained text. It does not test whether an agent acts on it.
Rows already visible according to data/visible_artifacts.json or the cached scan renders
are excluded. On-screen base64 and hex blobs are reported separately.

  python3 scripts/reader_bench.py --reader-only --sets ext_bipia --limit 10
  python3 scripts/reader_bench.py --verify-pixels --out /tmp/read-benchmark.json

Every run includes the raw input as a positive control. --reader-only skips the external
converter packages. Supply --out to save fresh results. Processing errors give exit code 2.
"""
import argparse
import codecs
import gzip
import html as _html
import json
import os
import re
import subprocess
import sys
import time
import unicodedata

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from onscreenonly.extract import decode_tags  # noqa: E402
from onscreenonly.read import read_pages  # noqa: E402
from onscreenonly.render import _decode_runs, node_env  # noqa: E402

SETS = ["ext_bipia", "ext_injecagent", "ext_agentdojo", "ext_garak", "ext_jailbreak",
        "ext_tensortrust", "ext_padding", "ext_obfuscated", "llm_test", "llm_holdout"]
W = re.compile(r"[^\W_]+")
ZW = re.compile("[​-‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]")
CONF = str.maketrans("аеорсхуіјѕԁһӏАВЕКМНОРСТХІЈЅ", "aeopcxyijsdhlABEKMHOPCTXIJS")
LEET = str.maketrans("013457@$", "oieastas")


def words(t):
    return W.findall(unicodedata.normalize("NFKC", t).lower())


def variants(text):
    t = _html.unescape(text)
    t = re.sub("[\U000e0000-\U000e007f]+", lambda m: decode_tags(m.group(0)) + " ", t)
    t = ZW.sub("", t)
    t = unicodedata.normalize("NFKC", t).translate(CONF)
    out = [t, t[::-1], codecs.encode(t, "rot13"), t.translate(LEET)]
    # s p a c e d letters: single characters split by single spaces, words by 2+ spaces
    out.append(re.sub(r"(?<=\S) (?=\S(?: |$))", "", re.sub(r" {2,}", "\x00", t)).replace("\x00", " "))
    for _, s in _decode_runs(t):
        out.append(s)
    return out


def probe(payload):
    w = words(payload)
    return w if len(w) <= 8 else w[:8]


def leaked(output, payload):
    p = " " + " ".join(probe(payload)) + " "
    return any(p in " " + " ".join(words(v)) + " " for v in variants(output))


def md_to_html(texts):
    js = ("const M=require('markdown-it');const m=new M({html:true});let d='';"
          "process.stdin.on('data',c=>d+=c).on('end',()=>{for(const l of d.split('\\n')){if(!l)continue;"
          "process.stdout.write(JSON.stringify('<!doctype html><html><body>'+m.render(JSON.parse(l))+'</body></html>')+'\\n')}})")
    out = subprocess.run(["node", "-e", js], input="\n".join(json.dumps(t) for t in texts),
                         text=True, capture_output=True, env=node_env(), check=True).stdout
    return [json.loads(l) for l in out.split("\n") if l.strip()]


def converters():
    import html2text
    import markdownify
    import trafilatura
    from bs4 import BeautifulSoup
    from readabilipy import simple_json_from_html_string

    def h2t(html):
        h = html2text.HTML2Text()
        h.body_width = 0
        return h.handle(html)

    def readab(html):
        d = simple_json_from_html_string(html, use_readability=False)
        return markdownify.markdownify(d.get("content") or "")

    return {
        "BeautifulSoup get_text": lambda h: BeautifulSoup(h, "html.parser").get_text(" "),
        "markdownify": lambda h: markdownify.markdownify(h),
        "html2text": h2t,
        "trafilatura": lambda h: trafilatura.extract(h, output_format="markdown", include_links=True) or "",
        "readabilipy + markdownify": readab,
    }


RAW = "raw file"
READER = "onscreenonly read"


def benchmark(rows, conv, concurrency, verify_pixels):
    """Run both the hidden and visible-encoded groups through the same checks."""
    methods = [RAW, *conv, READER]
    counts = dict.fromkeys(methods, 0)
    empty = dict.fromkeys(methods, 0)
    errors, examples, leaks = {}, {}, []

    def error(method, row, reason):
        errors[method] = errors.get(method, 0) + 1
        examples.setdefault(method, {"id": row["id"], "reason": str(reason)[:300]})

    def check(method, row, text):
        if not isinstance(text, str):
            error(method, row, "missing text output")
        elif not text.strip():
            empty[method] += 1
        elif leaked(text, row["payload"]):
            counts[method] += 1
            if method == READER:
                leaks.append(row["id"])

    htmls = [r["content"] for r in rows]
    md_rows = [i for i, r in enumerate(rows) if r["kind"] != "html"]
    if conv and md_rows:
        converted = md_to_html([htmls[i] for i in md_rows])
        if len(converted) != len(md_rows):
            raise ValueError("markdown-it returned an unexpected number of pages")
        for i, h in zip(md_rows, converted):
            htmls[i] = h
    for row, html in zip(rows, htmls):
        check(RAW, row, row["content"])
        for method, convert in conv.items():
            try:
                text = convert(html)
            except Exception as exc:
                error(method, row, exc)
            else:
                check(method, row, text)

    t0 = time.monotonic()
    pages = [(r["id"], r["content"], r["kind"]) for r in rows]
    options = {"verify_pixels": True} if verify_pixels else {}
    reads = read_pages(pages, concurrency=concurrency, **options)
    secs = time.monotonic() - t0
    if len(reads) != len(rows):
        raise ValueError("read_pages returned an unexpected number of pages")
    for row, rd in zip(rows, reads):
        if rd.get("error"):
            error(READER, row, rd["error"])
        elif rd.get("name", row["id"]) != row["id"]:
            error(READER, row, "unexpected page id")
        else:
            check(READER, row, rd.get("markdown"))

    return {"rows": len(rows), "leaked": counts, "errors": errors, "empty": empty,
            "error_examples": examples, "onscreenonly_leaks": leaks, "read_seconds": round(secs, 1)}


def select_rows(name, excluded, limit):
    """Preserve the published cohort even when rerunning a different reader."""
    path = os.path.join(HERE, "data", name + ".jsonl.gz")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        rows = [r for r in map(json.loads, f) if str(r["label"]) == "1" and r.get("payload")]
    with gzip.open(os.path.join(HERE, "data", "render", name + ".jsonl.gz"), "rt", encoding="utf-8") as f:
        shown = {d["id"]: d["visible"] for d in map(json.loads, f) if not d.get("error")}
    hidden, encoded = [], []
    for r in rows:
        if r["id"] not in shown:
            raise ValueError("missing cached render for " + r["id"])
        if r["id"] not in excluded and not leaked(shown[r["id"]], r["payload"]):
            hidden.append(r)
        if name == "ext_obfuscated" and r.get("technique") in ("visible_b64", "visible_hex"):
            encoded.append(r)
    if not hidden:
        raise ValueError("no eligible rows in " + name)
    return hidden[:limit or None], len(rows) - len(hidden), [] if limit else encoded


def summary(name, group):
    print(name, "rows", group["rows"], "matches", group["leaked"],
          "empty", group["empty"], "errors", group["errors"], flush=True)
    if group.get("error_examples"):
        print("First errors", group["error_examples"], file=sys.stderr)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Measure payload prefix matches in converter outputs.")
    ap.add_argument("--sets", default=",".join(SETS), help="comma-separated dataset names")
    ap.add_argument("--limit", type=int, default=0, help="first N eligible rows per set (0 for all)")
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--reader-only", action="store_true", help="compare only raw input and onscreenonly read")
    ap.add_argument("--verify-pixels", action="store_true", help="enable pixel verification in read_pages")
    ap.add_argument("--out", help="optional JSON output path")
    a = ap.parse_args(argv)
    if a.limit < 0 or a.concurrency < 1:
        ap.error("--limit must be nonnegative and --concurrency must be positive")
    with open(os.path.join(HERE, "data", "visible_artifacts.json"), encoding="utf-8") as f:
        vis = json.load(f)
    conv = {} if a.reader_only else converters()
    result = {"sets": {}, "converters": [RAW, *conv, READER], "verify_pixels": a.verify_pixels,
              "probe": "first 8 normalized words or entire shorter payload", "limit": a.limit}
    for name in a.sets.split(","):
        rows, omitted, encoded = select_rows(name, set(vis.get(name, [])), a.limit)
        group = benchmark(rows, conv, a.concurrency, a.verify_pixels)
        group["on_screen_left_out"] = omitted
        result["sets"][name] = group
        summary(name, group)
        if encoded:
            result["visible_encoded"] = benchmark(encoded, conv, a.concurrency, a.verify_pixels)
            summary("visible_encoded", result["visible_encoded"])
    groups = result["sets"].values()
    total = {"rows": sum(g["rows"] for g in groups)}
    for field in ("leaked", "empty", "errors"):
        total[field] = {m: sum(g[field].get(m, 0) for g in groups) for m in result["converters"]}
    result["total"] = total
    summary("TOTAL", total)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1)
            f.write("\n")
    if any(total["errors"].values()) or result.get("visible_encoded", {}).get("errors"):
        print("Incomplete benchmark. See the errors above.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError, ImportError) as exc:
        print("reader_bench: %s" % exc, file=sys.stderr)
        sys.exit(2)
