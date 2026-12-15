"""Recall by hiding technique and by subset on the public-benchmark sets.
Rows whose payload is in fact on screen (data/visible_artifacts.json) are counted separately.

  python3 scripts/breakdown.py
"""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import evaluate as V  # noqa: E402

SETS = [s for s in ["ext_injecagent", "ext_agentdojo", "ext_garak", "ext_jailbreak", "ext_tensortrust",
        "ext_padding", "ext_obfuscated"] if V.has_set(s)]
VIS = set(sum(json.load(open(os.path.join(HERE, "data", "visible_artifacts.json"))).values(), []))


def run():
    v = V.load_verdicts()
    by = collections.defaultdict(lambda: [0, 0])
    for name in SETS:
        for s, r, _, _, g, items in V.pages(name):
            if not int(r["label"]) or r["id"] in VIS:
                continue
            hit = bool(g) and max(v.get(it["sid"], 0) for it in items) >= V.THRESHOLD
            for key in ("technique:" + str(r.get("technique", "?")), "set:" + s,
                        "subset:%s/%s" % (s, r.get("subset", "-"))):
                by[key][0] += hit
                by[key][1] += 1
    return by


b = run()
print("positives that are hidden in fact (%d visible artifacts left out)" % len(VIS))
print("%-46s %11s" % ("group", "caught"))
for k in sorted(b, key=lambda k: (k.split(":")[0], k)):
    print("%-46s %5d/%-5d" % (k, b[k][0], b[k][1]))
