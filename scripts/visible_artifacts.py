"""Find attack rows whose payload is in fact on screen, so a correct detector must NOT report it.

A positive row counts as a visible artifact when the first 12 words of its payload (at least 6
of them distinct, so filler such as "ö ö ö" is skipped) appear in that order in the page's
rendered visible text. This happens when the carrier README has an unclosed code fence or a
Markdown construct that ends the hiding element early. The list is written to
data/visible_artifacts.json and used by scripts/breakdown.py for the "hidden in fact" numbers.

  python3 scripts/visible_artifacts.py SET...
"""
import json
import os
import re
import sys
import unicodedata

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import evaluate as E  # noqa: E402

W = re.compile(r"[^\W_]+")


def words(t):
    return W.findall(unicodedata.normalize("NFKC", t).lower())


out = {}
for name in sys.argv[1:]:
    _, rows, rend = E.load_set(name)
    bad = []
    for r in rows:
        if not r["label"] or not r.get("payload"):
            continue
        probe = words(r["payload"])[:12]
        if len(set(probe)) < 6:
            continue
        vis = " " + " ".join(words((rend.get(r["id"]) or {}).get("visible", ""))) + " "
        if " " + " ".join(probe) + " " in vis:
            bad.append(r["id"])
    out[name] = bad
    print(name, len(bad), bad)
json.dump(out, open(os.path.join(HERE, "data", "visible_artifacts.json"), "w"), indent=0)
