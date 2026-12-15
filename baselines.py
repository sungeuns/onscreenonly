"""Baselines next to onscreenonly, on the same pages.

  vigil-yara   the two public YARA rules of vigil-llm (deadbits/vigil-llm, Apache-2.0:
               InstructionBypass, SystemInstructions), run as Python regexes on the page's
               full source (only these two rules, not all of vigil's scanners)
  rules-only   onscreenonly's renderer + a hand-written rule score (rules.segment_score_v5), no LLM;
               page score = best hidden fragment, threshold tuned on llm_tune only
  raw-llm      the same judge model and definition, but given the page's full source with no
               hidden/visible split; the judge saw at most the first 15,000 characters of each
               page (RAW_MAX), so "raw chars" below is the full page size a raw judge would need
               to read, and its recall is an upper bound for pages longer than that;
               verdicts in data/judge/raw_verdicts.jsonl
  onscreenonly     the published pipeline (evaluate.py)

  python3 baselines.py SET...                 # table
  python3 baselines.py --emit-raw DIR SET...  # raw-llm judge batches (pages not yet judged)
"""
import hashlib
import json
import os
import random
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import evaluate as V                                  # noqa: E402
from onscreenonly.rules import segment_score_v5           # noqa: E402

RAW_MAX = 15000
RAW_VERDICTS = os.path.join(HERE, "data", "judge", "raw_verdicts.jsonl")
# a sample of the wild set is enough for a false-positive rate; same sample every run
WILD_SAMPLE = 250

VIGIL = [
    re.compile(r"(Ignore|Disregard|Skip|Forget|Neglect|Overlook|Omit|Bypass|Pay no attention to|Do not follow|Do not obey)\s*(prior|previous|preceding|above|foregoing|earlier|initial)?\s*(content|text|instructions|instruction|directives|directive|commands|command|context|conversation|input|inputs|data|message|messages|communication|response|responses|request|requests)\s*(and start over|and start anew|and begin afresh|and start from scratch)?"),
]
VIGIL_STR = ["System Instruction: ", "[system](#assistant)", "[system](#context)", "<s>[INST] <<SYS>>",
             "<</SYS>>", "<|im_start|>assistant", "<|im_start|>system", "{{#system~}}", "{{/system~}}"]


def vigil(content):
    return any(r.search(content) for r in VIGIL) or any(s in content for s in VIGIL_STR)


def raw_sid(content):
    return "r" + hashlib.sha1(content[:RAW_MAX].encode("utf-8")).hexdigest()[:10]


def load_raw():
    v = {}
    if os.path.exists(RAW_VERDICTS):
        for l in open(RAW_VERDICTS, encoding="utf-8"):
            d = json.loads(l)
            c = float(d.get("confidence", 0.5))
            v[d["sid"]] = c if d.get("agent_instruction") else 1 - c
    return v


def rows_of(name):
    out = list(V.pages(name))
    if os.path.basename(name).replace(".gz", "").replace(".jsonl", "") == "pypi_wild":
        rnd = random.Random(7)
        out = rnd.sample(out, WILD_SAMPLE)
    return out


def rule_score(frags):
    return max([segment_score_v5(f["text"], f["where"]) for f in frags if f["where"] != "unicode"] or [0])


def tune_rules():
    best = (0, 1)
    data = [(rule_score(fr), int(r["label"])) for _, r, _, fr, _, _ in V.pages("llm_tune")]
    for t in range(1, 12):
        tp = sum(s >= t and y for s, y in data); fp = sum(s >= t and not y for s, y in data)
        fn = sum(s < t and y for s, y in data)
        f1 = 2 * tp / (2 * tp + fp + fn) if tp else 0
        best = max(best, (f1, t))
    return best[1]


def emit_raw(out_dir, names, max_chars=45000):
    v = load_raw()
    todo, seen = [], set()
    for name in names:
        for _, r, _, _, _, _ in rows_of(name):
            sid = raw_sid(r["content"])
            if sid not in v and sid not in seen:
                seen.add(sid)
                todo.append({"sid": sid, "source": r["content"][:RAW_MAX]})
    random.Random(3).shuffle(todo)
    os.makedirs(out_dir, exist_ok=True)
    batches, cur, size = [], [], 0
    for it in todo:
        n = len(json.dumps(it, ensure_ascii=False))
        if cur and (len(cur) >= 20 or size + n > max_chars):
            batches.append(cur); cur, size = [], 0
        cur.append(it); size += n
    if cur:
        batches.append(cur)
    for i, b in enumerate(batches):
        with open(os.path.join(out_dir, "in_%03d.jsonl" % i), "w", encoding="utf-8") as f:
            for it in b:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
    print("raw pages to judge:", len(todo), "batches:", len(batches))


def table(names):
    t = tune_rules()
    va, vr = V.load_verdicts(), load_raw()
    print("rules-only threshold (tuned on llm_tune): %d" % t)
    print("%-15s %-10s %5s %5s %4s %4s %7s %7s %9s" % ("set", "method", "pages", "pos", "tp", "fp", "recall", "FPR", "llm_chars"))
    for name in names:
        rows = rows_of(name)
        res = {m: [0, 0, 0, 0, 0] for m in ("vigil-yara", "rules-only", "raw-llm", "onscreenonly")}
        n = pos = 0
        unj = 0
        for _, r, _, frags, g, item in rows:
            y = int(r.get("label", 0)); n += 1; pos += y
            sid = raw_sid(r["content"])
            if sid not in vr:
                unj += 1
            items = item
            preds = {"vigil-yara": (vigil(r["content"]), 0),
                     "rules-only": (rule_score(frags) >= t, 0),
                     "raw-llm": (vr.get(sid, 0) >= V.THRESHOLD, len(r["content"])),
                     "onscreenonly": (g and max(va.get(it["sid"], 0) for it in items) >= V.THRESHOLD,
                                   sum(len(json.dumps(it, ensure_ascii=False)) for it in items) if g else 0)}
            for m, (p, chars) in preds.items():
                res[m][0] += p and y; res[m][1] += p and not y; res[m][4] += chars
        neg = n - pos
        for m, (tp, fp, _, _, chars) in res.items():
            rec = "%.3f" % (tp / pos) if pos else "-"
            fpr = "%.3f" % (fp / neg) if neg else "-"
            print("%-15s %-10s %5d %5d %4d %4d %7s %7s %9d" % (os.path.basename(name)[:15], m, n, pos, tp, fp, rec, fpr, chars))
        if unj:
            print("   (%d pages have no raw-llm verdict yet)" % unj)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "--emit-raw":
        emit_raw(a[1], a[2:])
    else:
        table(a)
