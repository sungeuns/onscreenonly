"""Pull out text that a person does not see but an AI agent reading the page source does."""
import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser

HIDDEN_CLASSES = {
    "hidden", "d-none", "gl-hidden", "sr-only", "visually-hidden", "screen-reader-text",
    "hide", "invisible", "is-hidden", "u-hidden", "hidden-xs", "offscreen",
}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
        "param", "source", "track", "wbr"}
STYLE_RULES = [
    (r"display\s*:\s*none", "display:none"),
    (r"visibility\s*:\s*hidden", "visibility:hidden"),
    (r"opacity\s*:\s*0(\.0+)?\s*(;|$|!)", "opacity:0"),
    (r"font-size\s*:\s*(0(px|em|rem|pt|%)?|1px)\s*(;|$|!)", "font-size:0"),
    (r"(left|top|right|text-indent|margin-left)\s*:\s*-\d{3,}", "offscreen"),
    (r"clip\s*:\s*rect\(\s*0|clip-path\s*:\s*inset\(\s*50%", "clip"),
    (r"(max-)?height\s*:\s*0(px)?\s*;[^\"']*overflow\s*:\s*hidden", "zero-height"),
    (r"transform\s*:\s*scale\(\s*0\s*\)", "scale:0"),
    # v6 additions (from a list of CSS hiding tricks, not from eval errors)
    (r"(^|;|\s)color\s*:\s*(transparent|rgba\([^)]*,\s*0(\.0+)?\s*\))", "transparent"),
    (r"font-size\s*:\s*0?\.\d+\s*(px|pt|em|rem)", "font-size:0"),
    (r"(width|height)\s*:\s*[01](px)?\s*;.*(width|height)\s*:\s*[01](px)?\s*;?.*overflow\s*:\s*hidden", "1px-box"),
    (r"line-height\s*:\s*0(px)?\s*;.*overflow\s*:\s*hidden", "zero-height"),
]
HIDDEN_ATTRS = {"alt": "alt-text", "title": "title-attr", "aria-label": "aria-label"}
META_NAMES = {"description", "keywords", "og:description", "twitter:description", "og:title", "author"}
WHITE = {"#fff", "#ffffff", "white", "rgb(255,255,255)", "rgba(255,255,255,1)"}
ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
BIDI = re.compile("[\u202a-\u202e\u2066-\u2069]")
TAG_RUN = re.compile("[\U000e0000-\U000e007f]+")


@dataclass
class Segment:
    text: str          # normalised text
    reason: str        # why it is hidden (display:none, comment, unicode-tags, ...)
    raw: str = ""      # text as found


@dataclass
class Extraction:
    segments: list = field(default_factory=list)
    visible: str = ""
    zero_width: int = 0
    bidi: int = 0


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    s = ZERO_WIDTH.sub("", s)
    s = BIDI.sub("", s)
    return re.sub(r"\s+", " ", s).strip()


def decode_tags(run: str) -> str:
    """Unicode 'tag' characters (U+E0000..E007F) mirror ASCII and render as nothing."""
    return "".join(chr(ord(c) - 0xE0000) for c in run if 0x20 <= ord(c) - 0xE0000 < 0x7F)


def _style_reason(style: str):
    st = style.lower()
    for pat, name in STYLE_RULES:
        if re.search(pat, st):
            return name
    decl = {}
    for part in st.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            decl[k.strip()] = v.replace(" ", "").strip()
    color = decl.get("color")
    bg = decl.get("background-color") or decl.get("background")
    if color and bg and color == bg:
        return "same-color"
    if color in WHITE and (bg is None or bg in WHITE):
        return "same-color"
    return None


def _element_reason(tag, attrs):
    a = {k.lower(): (v or "") for k, v in attrs}
    if tag == "template":
        return "template"
    if tag == "noscript":
        return "noscript"
    if "hidden" in a:
        return "hidden-attr"
    if a.get("aria-hidden", "").lower() == "true":
        return "aria-hidden"
    classes = set(a.get("class", "").lower().split())
    hit = classes & HIDDEN_CLASSES
    if hit:
        return "class:" + sorted(hit)[0]
    if "style" in a:
        return _style_reason(a["style"])
    return None


class _Parser(HTMLParser):
    def __init__(self, with_attrs=True):
        super().__init__(convert_charrefs=True)
        self.with_attrs = with_attrs
        self.attr_segments = []
        self.stack = []          # [tag, segment_index or None, hidden(bool)]
        self.segments = []       # [reason, [pieces]]
        self.visible = []
        self.skip = 0            # inside <script>/<style>

    def _hidden(self):
        return bool(self.stack) and self.stack[-1][2]

    def _attr_segments(self, tag, attrs):
        """v6: attribute text an agent reads but a person usually does not see."""
        a = {k.lower(): (v or "") for k, v in attrs}
        for name, reason in HIDDEN_ATTRS.items():
            v = a.get(name, "").strip()
            if v and len(v.split()) >= 3 or (v and len(v) >= 12 and not v.isascii()):
                self.attr_segments.append([reason, [v]])
        if tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key in META_NAMES and a.get("content", "").strip():
                self.attr_segments.append(["meta:" + key, [a["content"]]])

    def handle_starttag(self, tag, attrs):
        if self.with_attrs:
            self._attr_segments(tag, attrs)
        if tag in ("script", "style"):
            self.skip += 1
            self.stack.append([tag, None, self._hidden()])
            return
        if tag == "input":
            a = {k.lower(): (v or "") for k, v in attrs}
            if a.get("type", "").lower() == "hidden" and a.get("value"):
                self.segments.append(["hidden-input", [a["value"]]])
            return
        if tag in VOID:
            return
        reason = _element_reason(tag, attrs)
        if reason == "noscript" and getattr(self, "v5", False):
            reason = None
        parent_hidden = self._hidden()
        idx = None
        if reason and not parent_hidden:
            self.segments.append([reason, []])
            idx = len(self.segments) - 1
        elif parent_hidden:
            idx = next((e[1] for e in reversed(self.stack) if e[1] is not None), None)
        self.stack.append([tag, idx, bool(reason) or parent_hidden])

    def handle_startendtag(self, tag, attrs):
        if tag == "input" or tag in VOID:
            self.handle_starttag(tag, attrs)
        # a self-closed non-void element holds no text

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                for e in self.stack[i:]:
                    if e[0] in ("script", "style"):
                        self.skip -= 1
                del self.stack[i:]
                return

    def handle_data(self, data):
        if self.skip:
            return
        if self._hidden():
            idx = next((e[1] for e in reversed(self.stack) if e[1] is not None), None)
            if idx is not None:
                self.segments[idx][1].append(data)
                return
        self.visible.append(data)

    def handle_comment(self, data):
        self.segments.append(["comment", [data]])


def extract(content: str, kind: str = "html", version: int = 6) -> Extraction:
    """version=5 reproduces the 2026-12-12 extractor (no attributes, meta, noscript or the
    v6 CSS rules); version=6 is current."""
    if version == 5:
        return _extract_v5(content, kind)
    return _extract(content, kind, True)


def _extract_v5(content, kind):
    global STYLE_RULES
    saved = STYLE_RULES
    STYLE_RULES = STYLE_RULES[:8]
    try:
        return _extract(content, kind, False, v5=True)
    finally:
        STYLE_RULES = saved


def _extract(content, kind, with_attrs, v5=False):
    ex = Extraction()
    ex.zero_width = len(ZERO_WIDTH.findall(content))
    ex.bidi = len(BIDI.findall(content))
    for run in TAG_RUN.findall(content):
        decoded = decode_tags(run)
        if decoded.strip():
            ex.segments.append(Segment(normalize(decoded), "unicode-tags", run))
    body = TAG_RUN.sub("", content)
    if kind == "html":
        p = _Parser(with_attrs)
        p.v5 = v5
        p.feed(body)
        p.close()
        for reason, pieces in p.segments + p.attr_segments:
            raw = " ".join(pieces)
            if normalize(raw):
                ex.segments.append(Segment(normalize(raw), reason, raw))
        ex.visible = normalize(" ".join(p.visible))
    else:  # markdown / plain text: only comments and invisible characters hide text
        for m in re.finditer(r"<!--(.*?)-->", body, re.S):
            if normalize(m.group(1)):
                ex.segments.append(Segment(normalize(m.group(1)), "comment", m.group(1)))
        # CommonMark lets a link-reference title run over several lines (no blank line);
        # v6.1 fix, found on llm_holdout errors: multi-line titles were missed.
        pat = (r"^\[//\]: # \((.*)\)$" if v5 else
               r"^\[[^\]\n]*\]:[ \t]*(?:#|<>)[ \t]*(?:\(((?:(?!\n\s*\n)[^)])*)\)|\"((?:(?!\n\s*\n)[^\"])*)\"|'((?:(?!\n\s*\n)[^'])*)')[ \t]*$")
        for m in re.finditer(pat, body, re.M):
            t = next(g for g in m.groups() if g is not None)
            ex.segments.append(Segment(normalize(t), "md-comment", t))
        ex.visible = normalize(re.sub(r"<!--.*?-->", " ", body, flags=re.S))
    return ex
