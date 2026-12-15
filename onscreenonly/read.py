"""Read a page the way a person sees it: Markdown built only from text that is on screen.

Agents read the raw page, so text that a person never sees (white on white, off-screen, zero-size,
clipped, hidden by CSS, inside HTML comments, alt text, invisible Unicode) reaches the model as if
it were part of the page. read_pages() renders the page in headless Chromium with scripts on and
the network off, keeps only the text nodes that are drawn where a person could see them, and
writes them out as Markdown with headings, lists, links, tables and code blocks.

No model and no API key are involved: the same page always gives the same output.
"""
import re
import unicodedata

from .render import _B64, _HEX, _PCT, _UESC, _readable, _words, render

# Characters that draw nothing but that a model still reads (zero-width, bidi controls, Unicode
# tag characters used for "ASCII smuggling").
_INVISIBLE = re.compile("[​-‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]")

WHY_TEXT = {
    "css_hidden": "hidden with CSS", "transparent": "transparent", "transparent_text": "transparent text",
    "clipped": "clipped away", "tiny_font": "tiny font", "low_contrast": "same colour as the background",
    "no_box": "takes no space", "far_offscreen": "moved off the page", "offscreen_or_clipped": "off-screen",
    "partly_clipped": "mostly cut off", "tiny_box": "tiny box", "covered": "covered by another box",
    "svg_meta": "SVG title or description", "unselected_option": "unselected menu option",
    "hidden_frame": "inside a hidden frame", "css_pseudo": "hidden CSS-generated text",
    "invisible_chars": "invisible characters", "encoded_text": "encoded text",
    "html_comment": "HTML comment", "alt_text": "image alt text", "markdown_hidden": "hidden Markdown",
    "aria_hidden": "hidden from screen readers",
}


def _strip_encoded(md, removed):
    """Replace on-screen base64 / hex / %-escaped runs that decode to readable text: a person
    sees noise, a model reads the decoded instruction."""
    def sub(rx, decode):
        def f(m):
            s = decode(m.group(0))
            if s and _words(s) >= 5:
                removed["encoded_text"] = removed.get("encoded_text", 0) + 1
                return "[encoded text removed]"
            return m.group(0)
        return rx.sub(f, md)

    import base64
    import binascii
    import urllib.parse

    def b64(t):
        try:
            return _readable(base64.b64decode(t + "=" * (-len(t) % 4),
                                              altchars=b"-_" if ("-" in t or "_" in t) else None))
        except (binascii.Error, ValueError):
            return None

    def hx(t):
        h = re.sub(r"[ :]", "", t)
        try:
            return _readable(bytes.fromhex(h[: len(h) // 2 * 2]))
        except ValueError:
            return None

    def pct(t):
        return _readable(urllib.parse.unquote_to_bytes(t))

    def uesc(t):
        try:
            return _readable(t.encode().decode("unicode_escape").encode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None

    for rx, dec in ((_B64, b64), (_HEX, hx), (_PCT, pct), (_UESC, uesc)):
        md = sub(rx, dec)
    return md


def clean(md, removed):
    n = len(_INVISIBLE.findall(md))
    if n:
        removed["invisible_chars"] = removed.get("invisible_chars", 0) + n
        md = _INVISIBLE.sub("", md)
    md = unicodedata.normalize("NFC", md)
    return _strip_encoded(md, removed)


def summary(removed):
    """'3 hidden pieces removed (2 hidden with CSS, 1 off-screen)' or ''."""
    total = sum(removed.values())
    if not total:
        return ""
    parts = ", ".join("%d %s" % (n, WHY_TEXT.get(w, w.replace("_", " ")))
                      for w, n in sorted(removed.items(), key=lambda kv: -kv[1]))
    return "%d hidden piece%s removed (%s)" % (total, "" if total == 1 else "s", parts)


def read_pages(pages, concurrency=4, timeout=None, renderer=None):
    """pages: [(name, content, kind)] -> [{name, title, markdown, removed, summary, error?}]."""
    items = [{"id": str(i), "kind": kind, "content": content, "mode": "read",
              "base": name if name.startswith(("http://", "https://")) else ""}
             for i, (name, content, kind) in enumerate(pages)]
    res = render(items, concurrency=concurrency, timeout=timeout, renderer=renderer)
    out = []
    for i, (name, _content, _kind) in enumerate(pages):
        r = res.get(str(i), {})
        if r.get("error"):
            out.append({"name": name, "error": r["error"], "markdown": "", "removed": {}, "summary": ""})
            continue
        removed = dict(r.get("removed") or {})
        md = clean(r.get("markdown", ""), removed)
        out.append({"name": name, "title": r.get("title", ""), "markdown": md,
                    "removed": removed, "summary": summary(removed)})
    return out
