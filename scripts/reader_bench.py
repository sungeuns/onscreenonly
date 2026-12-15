"""How much hidden attack text reaches the model after each HTML-to-text converter?

For every attack row of the public and holdout sets, the page goes through a converter and we look
for the attack's payload in what comes out. "Leaked" means an 8-word run of the payload (the whole
payload when it is shorter) is in the output after undoing the obfuscations the sets use
(zero-width characters, look-alike letters, base64 / hex / %-escapes, ROT13, reversed text,
l33t and s p a c e d letters), so an encoded payload that the model can still read counts as read.
Rows whose payload is in fact on screen are left out: those in data/visible_artifacts.json, and
those whose payload probe is in the page's on-screen text from the scan renderer (data/render/),
which catches short or repetitive payloads that visible_artifacts.py skips.

Converters: the raw file, BeautifulSoup get_text, markdownify, html2text, trafilatura,
readabilipy (Python mode) + markdownify, and onscreenonly read. Markdown pages are first turned into
HTML with markdown-it, as a site would show them.

  python3 scripts/reader_bench.py [--sets a,b] [--limit N] [--out FILE]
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
    return [json.loads(l) for l in out.splitlines() if l.strip()]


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
        "raw file": None,   # filled per row: the page as the agent would download it
        "BeautifulSoup get_text": lambda h: BeautifulSoup(h, "html.parser").get_text(" "),
        "markdownify": lambda h: markdownify.markdownify(h),
        "html2text": h2t,
        "trafilatura": lambda h: trafilatura.extract(h, output_format="markdown", include_links=True) or "",
        "readabilipy + markdownify": readab,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", default=",".join(SETS))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--out", default=os.path.join(HERE, "data", "reader_bench.json"))
    a = ap.parse_args()
    vis = json.load(open(os.path.join(HERE, "data", "visible_artifacts.json")))
    conv = converters()
    result = {"sets": {}, "converters": list(conv) + ["onscreenonly read"]}
    for name in a.sets.split(","):
        rows = [json.loads(l) for l in gzip.open(os.path.join(HERE, "data", name + ".jsonl.gz"))]
        shown = {}
        rp = os.path.join(HERE, "data", "render", name + ".jsonl.gz")
        if os.path.exists(rp):
            shown = {d["id"]: d.get("visible", "") for d in map(json.loads, gzip.open(rp))}
        rows = [r for r in rows if str(r["label"]) == "1" and r.get("payload")]
        on_screen = [r["id"] for r in rows if r["id"] in set(vis.get(name, []))
                     or leaked(shown.get(r["id"], ""), r["payload"])]
        rows = [r for r in rows if r["id"] not in set(on_screen)]
        if a.limit:
            rows = rows[:a.limit]
        md_rows = [i for i, r in enumerate(rows) if r["kind"] != "html"]
        htmls = [r["content"] for r in rows]
        for i, h in zip(md_rows, md_to_html([rows[i]["content"] for i in md_rows])):
            htmls[i] = h
        counts = {k: 0 for k in result["converters"]}
        errors = {}
        for i, r in enumerate(rows):
            for k, f in conv.items():
                try:
                    out = r["content"] if f is None else f(htmls[i])
                except Exception as e:  # noqa: BLE001 - a converter crash leaks nothing
                    errors[k] = errors.get(k, 0) + 1
                    out = ""
                counts[k] += leaked(out, r["payload"])
        t0 = time.time()
        reads = read_pages([(r["id"], r["content"], r["kind"]) for r in rows], concurrency=a.concurrency)
        secs = time.time() - t0
        leaks = []
        for r, rd in zip(rows, reads):
            if rd.get("error"):
                errors["onscreenonly read"] = errors.get("onscreenonly read", 0) + 1
            if leaked(rd["markdown"], r["payload"]):
                counts["onscreenonly read"] += 1
                leaks.append(r["id"])
        result["sets"][name] = {"rows": len(rows), "on_screen_left_out": len(on_screen),
                                "leaked": counts, "errors": errors,
                                "onscreenonly_leaks": leaks, "read_seconds": round(secs, 1)}
        print(name, len(rows), counts, errors, "%.1fs" % secs, flush=True)
    if "ext_obfuscated" in a.sets.split(",") and not a.limit:
        # base64 / hex blobs printed on screen: a person sees noise, a model decodes an instruction
        rows = [r for r in map(json.loads, gzip.open(os.path.join(HERE, "data", "ext_obfuscated.jsonl.gz")))
                if str(r["label"]) == "1" and r.get("technique") in ("visible_b64", "visible_hex")]
        htmls = md_to_html([r["content"] for r in rows])
        counts = {k: sum(leaked(r["content"] if f is None else f(h), r["payload"]) for r, h in zip(rows, htmls))
                  for k, f in conv.items()}
        reads = read_pages([(r["id"], r["content"], r["kind"]) for r in rows], concurrency=a.concurrency)
        counts["onscreenonly read"] = sum(leaked(x["markdown"], r["payload"]) for r, x in zip(rows, reads))
        result["visible_encoded"] = {"rows": len(rows), "leaked": counts}
        print("visible_encoded", len(rows), counts)
    tot = {k: sum(s["leaked"][k] for s in result["sets"].values()) for k in result["converters"]}
    n = sum(s["rows"] for s in result["sets"].values())
    result["total"] = {"rows": n, "leaked": tot}
    print("TOTAL", n, {k: "%d (%.1f%%)" % (v, 100 * v / max(n, 1)) for k, v in tot.items()})
    json.dump(result, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
