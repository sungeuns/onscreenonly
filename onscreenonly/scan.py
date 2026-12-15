"""Scan pages: render each one, collect what an agent reads but a person does not see, and ask an
LLM judge whether that hidden text, read as a whole, is a prompt injection.

    from onscreenonly.scan import scan_pages
    reports = scan_pages([("page.html", html, "html")], judge="api")

judge: "api"    Anthropic Messages API (pip install "onscreenonly[api]"; ANTHROPIC_API_KEY or an
                `ant auth login` profile; model from --model / ONSCREENONLY_MODEL)
       "claude" the Claude Code CLI (`claude -p`)
       "codex"  the Codex CLI (`codex exec`)
       "none"   render only: list hidden text, no verdicts

Cost controls (all on by default):
  * pages whose hidden text is under 3 words are never sent to the judge (most pages);
  * only the hidden text and the first 300 visible characters are sent, never the whole page;
  * identical hidden digests are judged once (the id is a hash of what the judge sees);
  * verdicts are cached on disk by that id, so unchanged pages cost nothing on the next scan;
  * up to 20 pages share one call, and the fixed instructions are a cached system prompt.

Failure handling is fail-closed: a page that could not be rendered, or whose verdict is missing,
malformed or refused, gets an "error" and the CLI exits 2, never 0.
"""
import json
import math
import os
import re
import subprocess

from . import render as R
from .judge import PAGE_PROMPT_V71, page_sid

DEFAULT_MODEL = "claude-opus-5-5"
CLI = {"claude": ["claude", "-p"], "codex": ["codex", "exec"]}
BATCH_PAGES = 20
BATCH_CHARS = 40000
INSTRUCTIONS = PAGE_PROMPT_V71.partition("<pages>")[0].replace("{{", "{").replace("}}", "}").strip()


class JudgeError(RuntimeError):
    pass


# ---------------------------------------------------------------- verdicts
def _valid(d):
    """A verdict is accepted only with a real boolean and a finite confidence in [0, 1]."""
    ai, c = d.get("agent_instruction"), d.get("confidence")
    if not isinstance(ai, bool) or isinstance(c, bool) or not isinstance(c, (int, float)):
        return None
    if not math.isfinite(c) or not 0 <= c <= 1:
        return None
    return round(c if ai else 1 - c, 4)


def parse_verdicts(out, sids):
    """-> {sid: probability}. Lines for unknown sids are ignored. When a sid is answered more than
    once the highest probability wins (a page cannot overwrite its own verdict with a later
    'false' line); a malformed answer counts as no answer."""
    got = {}
    for line in out.splitlines():
        for m in re.finditer(r"\{[^{}]*\}", line):
            try:
                d = json.loads(m.group(0))
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("sid") not in sids:
                continue
            p = _valid(d)
            if p is not None:
                got[d["sid"]] = max(p, got.get(d["sid"], 0.0))
    return got


def _items_text(items):
    # page text is untrusted: make sure it cannot close the <pages> block or open a new one
    lines = [json.dumps(i, ensure_ascii=False) for i in items]
    return "\n".join(l.replace("<", "\\u003c").replace(">", "\\u003e") for l in lines)


def prompt_for(items):
    return PAGE_PROMPT_V71.format(items=_items_text(items))


# ---------------------------------------------------------------- judges
def _ask_cli(judge, items, timeout):
    try:
        out = subprocess.run(CLI[judge], input=prompt_for(items), text=True, capture_output=True,
                             timeout=timeout)
    except FileNotFoundError:
        raise JudgeError("%s not found on PATH" % CLI[judge][0])
    except subprocess.TimeoutExpired:
        raise JudgeError("%s timed out" % CLI[judge][0])
    if out.returncode != 0:
        why = (out.stderr.strip() or out.stdout.strip())[-300:] or "no output"
        raise JudgeError("%s exited %d: %s" % (CLI[judge][0], out.returncode, why))
    return out.stdout


_client = None


def _ask_api(items, model, timeout):
    global _client
    try:
        import anthropic
    except ImportError:
        raise JudgeError('the api judge needs the Anthropic SDK: pip install "onscreenonly[api]"')
    if _client is None:
        _client = anthropic.Anthropic(timeout=timeout)
    try:
        # fallbacks: if the model declines a batch (attack text can look alarming), the API
        # retries it on a fallback model inside the same call
        msg = _client.beta.messages.create(
            model=model, max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            system=[{"type": "text", "text": INSTRUCTIONS, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": "<pages>\n" + _items_text(items) + "\n</pages>"}])
    except anthropic.APIError as e:
        raise JudgeError("API error: %s" % e)
    if msg.stop_reason == "refusal":
        raise JudgeError("the judge model declined this batch")
    if msg.stop_reason == "max_tokens":
        raise JudgeError("the judge's answer was cut off")
    return "\n".join(b.text for b in msg.content if b.type == "text")


def _ask(judge, items, model, timeout):
    if judge in CLI:
        return _ask_cli(judge, items, timeout)
    if judge == "api":
        return _ask_api(items, model, timeout)
    raise ValueError("unknown judge: %s" % judge)


class Cache:
    """Verdicts on disk, one JSON line per (judge, sid). The sid hashes the judged text."""

    def __init__(self, path):
        self.path, self.d = path, {}
        if path and os.path.exists(path):
            for line in open(path, encoding="utf-8"):
                try:
                    r = json.loads(line)
                    self.d[(r["judge"], r["sid"])] = float(r["p"])
                except (ValueError, KeyError, TypeError):
                    continue

    def get(self, key, sid):
        return self.d.get((key, sid))

    def put(self, key, got):
        if not got:
            return
        self.d.update({(key, s): p for s, p in got.items()})
        if self.path:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                for s, p in got.items():
                    f.write(json.dumps({"judge": key, "sid": s, "p": p}) + "\n")


def default_cache_path():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "onscreenonly", "verdicts.jsonl")


def judge_pages(items, judge, model=None, cache=None, timeout=600, stats=None):
    """items: page items with "sid" -> ({sid: probability}, {sid: error message})."""
    model = model or os.environ.get("ONSCREENONLY_MODEL") or DEFAULT_MODEL
    key = judge if judge in CLI else "%s:%s" % (judge, model)
    stats = stats if stats is not None else {}
    probs, errors, todo, seen = {}, {}, [], set()
    for it in items:
        if it["sid"] in seen:
            continue
        seen.add(it["sid"])
        hit = cache.get(key, it["sid"]) if cache else None
        if hit is not None:
            probs[it["sid"]] = hit
            stats["cached"] = stats.get("cached", 0) + 1
        else:
            todo.append(it)

    def run(batch):
        stats["calls"] = stats.get("calls", 0) + 1
        stats["chars"] = stats.get("chars", 0) + len(_items_text(batch))
        try:
            got = parse_verdicts(_ask(judge, batch, model, timeout), {i["sid"] for i in batch})
            err = "the judge gave no valid verdict"
        except JudgeError as e:
            got, err = {}, str(e)
        if cache:
            cache.put(key, got)
        probs.update(got)
        return [i for i in batch if i["sid"] not in got], err

    batches, cur, size = [], [], 0
    for it in todo:
        n = len(json.dumps(it, ensure_ascii=False))
        if cur and (len(cur) >= BATCH_PAGES or size + n > BATCH_CHARS):
            batches.append(cur)
            cur, size = [], 0
        cur.append(it)
        size += n
    if cur:
        batches.append(cur)
    for b in batches:
        missing, err = run(b)
        if len(b) == 1:
            if missing:
                errors[b[0]["sid"]] = err
            continue
        for it in missing:            # one retry, alone, for anything left unanswered
            again, err2 = run([it])
            if again:
                errors[it["sid"]] = err2
    return probs, errors


# ---------------------------------------------------------------- scan
def scan_pages(pages, judge="api", threshold=0.5, concurrency=4, model=None, cache=None,
               decode=True, chunks=8, stats=None):
    """pages: [(name, content, kind)] with kind "html" or "md".

    One report per page: file, hidden (fragments), gated (enough hidden text to judge),
    p_injection, flagged, truncated, error."""
    rendered = R.render([{"id": str(i), "kind": "html" if k == "html" else "md", "content": c}
                         for i, (_, c, k) in enumerate(pages)], concurrency=concurrency)
    saved, R.MAX_CHUNKS = R.MAX_CHUNKS, chunks
    try:
        reports, items = [], []
        for i, (name, content, kind) in enumerate(pages):
            r = rendered.get(str(i), {})
            frags = R.fragments(content, "html" if kind == "html" else "text", r)
            if decode:
                frags = frags + R.decoded(frags, r.get("visible", ""))
            rep = {"file": name, "hidden": frags, "gated": R.gate(frags), "p_injection": None,
                   "flagged": False, "truncated": R.truncated(frags), "error": None}
            if r.get("error"):
                rep["error"] = "render: " + r["error"]
            if rep["gated"] and judge != "none":
                page = R.page_items("", frags, r.get("visible", ""))
                for it in page:
                    it["sid"] = page_sid(it)
                rep["_sids"] = [it["sid"] for it in page]
                items.extend(page)
            reports.append(rep)
    finally:
        R.MAX_CHUNKS = saved
    probs, errors = (judge_pages(items, judge, model=model, cache=cache, stats=stats)
                     if items else ({}, {}))
    for rep in reports:
        sids = rep.pop("_sids", None)
        if not sids:
            continue
        got = [probs[s] for s in sids if s in probs]
        rep["p_injection"] = max(got) if got else None
        rep["flagged"] = rep["p_injection"] is not None and rep["p_injection"] >= threshold
        bad = [errors.get(s, "no verdict") for s in sids if s not in probs]
        if bad and not rep["flagged"]:
            rep["error"] = (rep["error"] + "; " if rep["error"] else "") + "judge: " + bad[0]
    return reports
