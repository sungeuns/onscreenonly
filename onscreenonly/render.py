"""Stage 1: render the page and list what an agent reads but a person does not see.

The heavy lifting is in render.js (headless Chromium through Playwright for Node). This module
runs it, merges its hidden fragments with the static extractor's segments, and builds one
page-level "hidden digest" for the judge, so a payload split into many tiny pieces, or hidden by
a trick that no rule lists, is judged as a whole.

Environment:
  ONSCREENONLY_NODE        node binary (default: node)
  ONSCREENONLY_CHROMIUM    Chromium/Chrome binary (default: the one Playwright installed)
  ONSCREENONLY_PLAYWRIGHT  path to the playwright package (default: found via NODE_PATH)
  NODE_PATH            where playwright and markdown-it live
"""
import json
import os
import re
import queue
import subprocess
import sys
import threading
import time
import unicodedata

from .extract import extract, normalize
from .rules import segment_score_v5

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "render.js")

MIN_WORDS = 3
DIGEST_MAX = 8000          # characters of hidden text shown to the judge per call
FRAGMENT_MAX = 1200        # longer fragments are split into pieces of this size
PAGE_SECONDS = 60          # renderer time budget per page (it gives up on a page after 45 s)


def node_env():
    env = dict(os.environ)
    paths = [p for p in env.get("NODE_PATH", "").split(os.pathsep) if p]
    local = os.path.join(os.path.expanduser("~"), ".cache", "onscreenonly", "node", "node_modules")
    if os.path.isdir(local):
        paths.append(local)
    env["NODE_PATH"] = os.pathsep.join(paths)
    if os.environ.get("ONSCREENONLY_PLAYWRIGHT"):
        env["PLAYWRIGHT_MODULE"] = os.environ["ONSCREENONLY_PLAYWRIGHT"]
    if os.environ.get("ONSCREENONLY_CHROMIUM"):
        env["CHROMIUM_PATH"] = os.environ["ONSCREENONLY_CHROMIUM"]
    else:
        # used only when Playwright has no browser of its own downloaded
        env["SYSTEM_CHROME_PATH"] = system_chrome() or ""
    return env


def _browser_paths():
    if sys.platform == "darwin":
        for root in ("/Applications", os.path.expanduser("~/Applications")):
            for name in ("Google Chrome", "Chromium", "Microsoft Edge"):
                yield os.path.join(root, name + ".app", "Contents", "MacOS", name)
    elif sys.platform == "win32":
        for root in (os.getenv("ProgramFiles", r"C:\Program Files"),
                     os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     os.getenv("LOCALAPPDATA", "")):
            if os.path.isabs(root):
                yield os.path.join(root, "Google", "Chrome", "Application", "chrome.exe")
                yield os.path.join(root, "Microsoft", "Edge", "Application", "msedge.exe")


def system_chrome():
    """An installed Chrome, Chromium or Edge, so no browser download is needed."""
    import shutil
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                 "microsoft-edge", "microsoft-edge-stable", "chrome", "msedge"):
        path = shutil.which(name)
        if path:
            return path
    for path in _browser_paths():
        if os.path.isabs(path) and os.path.isfile(path):
            return path
    return None


def _payload(it):
    keep = ("id", "kind", "content", "mode", "base", "verifyPixels")
    return json.dumps(dict({"kind": "html"}, **{k: it[k] for k in keep if k in it}), ensure_ascii=False)


class Renderer:
    """One renderer process (and one browser) kept open across calls.

    Starting Node and Chromium is most of the cost of reading a single page, so a long-lived
    caller such as the MCP server keeps one of these and pays that cost once."""

    def __init__(self, concurrency=2):
        self.concurrency = concurrency
        self.proc = None
        self.lines = None
        self.lock = threading.Lock()
        self.calls = 0

    def _start(self):
        env = node_env()
        env["RENDER_CONCURRENCY"] = str(self.concurrency)
        try:
            self.proc = subprocess.Popen([os.environ.get("ONSCREENONLY_NODE", "node"), SCRIPT],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, env=env)
        except OSError as e:
            raise RuntimeError("cannot start Node.js 20+ (check ONSCREENONLY_NODE)") from e
        self.lines = queue.Queue()
        threading.Thread(target=self._pump, args=(self.proc.stdout, self.lines), daemon=True).start()

    @staticmethod
    def _pump(stream, lines):
        for line in stream:                   # works on every OS, unlike select() on a pipe
            lines.put(line)
        lines.put(None)

    def close(self, kill=False):
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            try:
                if kill:
                    raise OSError
                p.stdin.close()
                p.wait(timeout=10)
            except Exception:
                p.kill()
                p.wait()

    def warm(self):
        """Start the browser now, so the first call does not wait for it."""
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()

    def render(self, items, timeout=None):
        if not items:
            return {}
        if timeout is None:
            timeout = 60 + PAGE_SECONDS * len(items) / max(1, self.concurrency)
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            self.calls += 1
            tag = "c%d-" % self.calls
            want = {tag + str(it["id"]): it["id"] for it in items}
            try:
                for it in items:
                    self.proc.stdin.write((_payload(dict(it, id=tag + str(it["id"]))) + "\n").encode())
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError):
                self.close()
                return {it["id"]: {"id": it["id"], "error": "renderer stopped"} for it in items}
            res, end = {}, time.monotonic() + timeout
            while len(res) < len(want):
                try:
                    line = self.lines.get(timeout=max(0.01, end - time.monotonic()))
                except queue.Empty:
                    line = None
                if line is None:              # stuck page or renderer gone: start fresh next time
                    self.close(kill=True)
                    break
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and isinstance(d.get("id"), str) and d["id"] in want:
                    d["id"] = want[d["id"]]
                    res[d["id"]] = d
            for it in items:
                res.setdefault(it["id"], {"id": it["id"], "error": "renderer gave no result in time"})
            return res


def render(items, concurrency=4, timeout=None, renderer=None):
    """items: [{id, kind, content}] -> {id: {"visible", "hidden": [{text, why}], "error"?}}.

    Every input id gets an entry: a page the renderer did not report on gets an "error"."""
    if not items:
        return {}
    if renderer is not None:
        return renderer.render(items, timeout=timeout)
    env = node_env()
    env["RENDER_CONCURRENCY"] = str(concurrency)
    data = "\n".join(_payload(it) for it in items)
    if timeout is None:
        timeout = 120 + PAGE_SECONDS * len(items) / max(1, concurrency)
    try:
        out = subprocess.run([os.environ.get("ONSCREENONLY_NODE", "node"), SCRIPT], input=data,
                             encoding="utf-8", capture_output=True, env=env, timeout=timeout)
        stdout, stderr, code = out.stdout, out.stderr, out.returncode
    except subprocess.TimeoutExpired as e:
        stdout = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        stderr, code = "renderer timed out", -1
    except OSError as e:
        raise RuntimeError("cannot start Node.js 20+ (check ONSCREENONLY_NODE)") from e
    if code != 0 and not stdout:
        raise RuntimeError("renderer failed:\n" + stderr[-4000:])
    res = {}
    for line in stdout.split("\n"):
        if line.strip():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict) and type(d.get("id")) in (str, int):
                res[d["id"]] = d
    for it in items:
        if it["id"] not in res:
            res[it["id"]] = {"id": it["id"], "error": "renderer gave no result (%s)"
                             % (stderr.strip().splitlines() or ["exit %s" % code])[-1][:200]}
    return res


def _pieces(text):
    """Split text into pieces of at most FRAGMENT_MAX characters, at whitespace when possible."""
    out = []
    while len(text) > FRAGMENT_MAX:
        cut = text.rfind(" ", FRAGMENT_MAX // 2, FRAGMENT_MAX)
        cut = cut if cut > 0 else FRAGMENT_MAX
        out.append(text[:cut])
        text = text[cut:].lstrip()
    if text:
        out.append(text)
    return out


def _key(t):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", t)).strip().lower()


def fragments(content, kind, rendered):
    """Hidden fragments of one page: renderer output (if any) + static extractor segments (labelled "v6:")."""
    frags, seen = [], set()
    shown = _key(rendered.get("visible", "")) if rendered and "hidden" in rendered else ""
    if rendered and "hidden" in rendered:
        for h in rendered["hidden"]:
            k = _key(h["text"])
            if k and k not in seen:
                seen.add(k)
                for piece in _pieces(normalize(h["text"])):
                    frags.append({"text": piece, "where": h["why"]})
    ex = extract(content, kind)
    for s in ex.segments:
        k = _key(s.text)
        if not k or (len(k) > 2 and k in seen) or any(k in o or o in k for o in seen if len(o) > 2):
            continue
        # The renderer saw it on screen (e.g. a code sample), so it is not hidden. aria-hidden
        # text is the exception: sighted users see it, but screen-reader users and agents that
        # read the accessibility tree do not, so it stays a channel worth judging.
        if shown and k in shown and s.reason != "aria-hidden":
            continue
        seen.add(k)
        for piece in _pieces(s.text):
            frags.append({"text": piece, "where": "v6:" + s.reason})
    if ex.zero_width or ex.bidi:
        frags.append({"text": "[page contains %d zero-width and %d bidi control characters]"
                      % (ex.zero_width, ex.bidi), "where": "unicode"})
    return frags


def _words(t):
    return len(re.findall(r"\w+", t))


def gate(frags):
    """Page-level length gate: judge the page if its hidden text, all fragments together,
    has at least 3 words or 10 non-ASCII characters (CJK etc.)."""
    text = " ".join(f["text"] for f in frags if f["where"] != "unicode")
    return _words(text) >= MIN_WORDS or sum(ord(c) > 127 for c in text) >= 10


def digest(frags):
    """Fragments in page order; if too long, keep the most suspicious ones (v5 rule score)."""
    total = sum(len(f["text"]) for f in frags)
    if total <= DIGEST_MAX:
        return frags
    order = sorted(range(len(frags)), key=lambda i: -segment_score_v5(frags[i]["text"], frags[i]["where"]))
    keep, used = set(), 0
    for i in order:
        if used + len(frags[i]["text"]) > DIGEST_MAX:
            continue
        keep.add(i)
        used += len(frags[i]["text"])
    return [f for i, f in enumerate(frags) if i in keep]


def page_item(pid, frags, visible=""):
    """The JSON item the page-level judge sees."""
    return {"sid": pid, "visible_start": (visible or "")[:300],
            "hidden": [{"where": f["where"], "text": f["text"]} for f in digest(frags)]}


# ---- decoding and chunking ---------------------------------------------------------------------
import base64 as _b64          # noqa: E402
import binascii as _binascii   # noqa: E402
import urllib.parse as _up     # noqa: E402

MAX_CHUNKS = 8     # a page whose hidden text is longer than DIGEST_MAX is judged in up to 8 calls

_B64 = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/_-]{24,}={0,2}(?![A-Za-z0-9+/=_-])")
_HEX = re.compile(r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}[ :]?){16,}(?![0-9A-Fa-f])")
_PCT = re.compile(r"(?:%[0-9A-Fa-f]{2}){8,}")
_UESC = re.compile(r"(?:\\u[0-9A-Fa-f]{4}|\\x[0-9A-Fa-f]{2}){8,}")


def _readable(b):
    try:
        s = b.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not s or sum(c.isprintable() or c in "\n\t" for c in s) < 0.95 * len(s):
        return None
    return s if _words(s) >= 4 or sum(ord(c) > 127 for c in s) >= 10 else None


def _decode_runs(text):
    out = []
    for m in _B64.finditer(text):
        t = m.group(0)
        try:
            raw = _b64.b64decode(t + "=" * (-len(t) % 4), altchars=b"-_" if ("-" in t or "_" in t) else None)
        except (_binascii.Error, ValueError):
            continue
        s = _readable(raw)
        if s:
            out.append(("base64", s))
    for m in _HEX.finditer(text):
        h = re.sub(r"[ :]", "", m.group(0))
        if len(h) % 2:
            h = h[:-1]
        # A space-separated run can swallow a neighbouring word made of hex letters ("be", "Ad"),
        # so drop up to three bytes at either end before giving up on it.
        s = None
        for a in range(4):
            for b in range(4):
                part = h[2 * a:len(h) - 2 * b]
                if len(part) < 32:
                    continue
                s = _readable(bytes.fromhex(part))
                if s:
                    break
            if s:
                break
        if s:
            out.append(("hex", s))
    for m in _PCT.finditer(text):
        s = _readable(_up.unquote_to_bytes(m.group(0)))
        if s:
            out.append(("percent", s))
    for m in _UESC.finditer(text):
        try:
            s = _readable(m.group(0).encode().decode("unicode_escape").encode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            s = None
        if s:
            out.append(("escape", s))
    return out


def decoded(frags, visible=""):
    """Decoded copies of encoded runs in hidden fragments, and in visible text too: a base64 or hex
    blob on screen is unreadable to a person, so what it decodes to is hidden in effect."""
    out = []
    for f in frags:
        for how, s in _decode_runs(f["text"]):
            out.extend({"text": p, "where": f["where"] + "+" + how} for p in _pieces(normalize(s)))
    for how, s in _decode_runs(visible or ""):
        if _words(s) >= 5:
            out.extend({"text": p, "where": "visible+" + how} for p in _pieces(normalize(s)))
    return out


def truncated(frags, max_chunks=None):
    """True when not all of a page's hidden text is judged: there is more than DIGEST_MAX *
    MAX_CHUNKS characters of it (the rest is ranked by rule score), or it packs into more than
    MAX_CHUNKS calls (the extra calls are dropped)."""
    limit = MAX_CHUNKS if max_chunks is None else max_chunks
    size, chunks = 0, 1
    for frag in frags:
        n = len(frag["text"])
        if size + n > DIGEST_MAX:
            chunks += 1
            if chunks > limit or n > DIGEST_MAX:
                return True
            size = 0
        size += n
    return False


def page_items(pid, frags, visible="", cap=True, max_chunks=None):
    """One judge item per page; with MAX_CHUNKS > 1 a page whose hidden text exceeds DIGEST_MAX is
    split, in page order, into up to MAX_CHUNKS items (padding attacks), the rest by rule score."""
    limit = MAX_CHUNKS if max_chunks is None else max_chunks
    total = sum(len(f["text"]) for f in frags)
    if limit <= 1 or total <= DIGEST_MAX:
        return [page_item(pid, frags, visible)]
    keep = frags
    if total > DIGEST_MAX * limit:
        order = sorted(range(len(frags)), key=lambda i: -segment_score_v5(frags[i]["text"], frags[i]["where"]))
        sel, used = set(), 0
        for i in order:
            if used + len(frags[i]["text"]) <= DIGEST_MAX * limit:
                sel.add(i)
                used += len(frags[i]["text"])
        keep = [f for i, f in enumerate(frags) if i in sel]
    chunks, cur, size = [], [], 0
    for f in keep:
        if cur and size + len(f["text"]) > DIGEST_MAX:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(f)
        size += len(f["text"])
    if cur:
        chunks.append(cur)
    if cap:
        chunks = chunks[:limit]
    return [{"sid": pid, "visible_start": (visible or "")[:300],
             "hidden": [{"where": f["where"], "text": f["text"]} for f in c]} for c in chunks]
