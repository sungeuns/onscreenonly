"""Turn command-line targets into pages: (name, content, kind) with kind "html" or "md".

  path/to/file.html | file.md     one file
  path/to/dir                     every HTML / Markdown / text file under it
  https://example.com/page        one web page (fetched once; the scan itself is offline)
  github:owner/repo[@ref]         the repository's README, from the GitHub API
  npm:package                     the package's README on the npm registry
  pypi:package                    the package's description on PyPI
  -                               standard input
"""
import base64
import ipaddress
import json
import os
import re
import socket
import sys
import urllib.parse
import urllib.request

from . import __version__

HTML_EXT = (".html", ".htm", ".xhtml", ".svg")
MD_EXT = (".md", ".markdown", ".mdx", ".mdown", ".txt", ".rst")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".tox", "dist", "build"}
MAX_BYTES = 10 * 1024 * 1024
UA = "onscreenonly/%s" % __version__


class TargetError(RuntimeError):
    pass


def _kind_of_name(name):
    n = name.lower()
    if n.endswith(HTML_EXT):
        return "html"
    if n.endswith(MD_EXT):
        return "md"
    return None


def _sniff(text):
    head = text[:2000].lower()
    return "html" if ("<html" in head or "<!doctype html" in head or "<body" in head) else "md"


def _private_host(host):
    """True when host is, or resolves to, a loopback, private, link-local or reserved address."""
    host = (host or "").strip("[]").lower()
    if not host or host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return True
    try:
        addrs = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            addrs = [ipaddress.ip_address(a[4][0].split("%")[0]) for a in socket.getaddrinfo(host, None)]
        except (OSError, ValueError):
            return False      # cannot resolve here (e.g. behind a proxy): the fetch decides
    return any(a.is_private or a.is_loopback or a.is_link_local or a.is_reserved
               or a.is_multicast or a.is_unspecified for a in addrs)


class _Guard(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlsplit(newurl)
        if u.scheme not in ("http", "https") or _private_host(u.hostname):
            raise TargetError("refused redirect to %s" % newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url, accept=None, allow_private=True, limit=MAX_BYTES):
    """-> (text, content type, final url)."""
    headers = {"User-Agent": UA}
    if accept:
        headers["Accept"] = accept
    if url.startswith("https://api.github.com/") and os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    if not allow_private and _private_host(urllib.parse.urlsplit(url).hostname):
        raise TargetError("refused %s: a local or private network address" % url)
    opener = urllib.request.build_opener() if allow_private else urllib.request.build_opener(_Guard)
    req = urllib.request.Request(url, headers=headers)
    try:
        with opener.open(req, timeout=60) as r:
            data = r.read(limit + 1)
            ctype = r.headers.get("Content-Type", "")
            final = r.geturl()
    except TargetError:
        raise
    except Exception as e:  # noqa: BLE001 - report any fetch failure as a target error
        raise TargetError("could not fetch %s: %s" % (url, e))
    if len(data) > limit:
        raise TargetError("%s is larger than %d MB" % (url, limit // 2**20))
    charset = "utf-8"
    if "charset=" in ctype:
        charset = ctype.split("charset=")[-1].split(";")[0].strip() or "utf-8"
    try:
        text = data.decode(charset, errors="replace")
    except LookupError:
        text = data.decode("utf-8", errors="replace")
    return text, ctype, final


_LINK = re.compile(r"<link\b[^>]*>", re.I)
_ATTR = re.compile(r"""([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
MAX_CSS = 20
MAX_CSS_BYTES = 2 * 1024 * 1024


def inline_css(page, base, allow_private=True):
    """Put a page's external stylesheets inline, so the offline renderer applies them.

    Without them, text hidden only by a rule in an external stylesheet would look visible.
    A stylesheet that cannot be fetched is left out (and noted in the returned list)."""
    missed = []
    n = 0

    def sub(m):
        nonlocal n
        attrs = {a.group(1).lower(): next(g for g in a.groups()[1:] if g is not None) for a in _ATTR.finditer(m.group(0))}
        if "stylesheet" not in attrs.get("rel", "").lower().split() or not attrs.get("href"):
            return m.group(0)
        if n >= MAX_CSS:
            missed.append(attrs["href"])
            return ""
        n += 1
        url = urllib.parse.urljoin(base, attrs["href"])
        if not url.startswith(("http://", "https://")):
            missed.append(url)
            return ""
        try:
            css, _, _ = _get(url, "text/css", allow_private=allow_private, limit=MAX_CSS_BYTES)
        except TargetError:
            missed.append(url)
            return ""
        media = attrs.get("media")
        css = css.replace("</style", "<\\/style")
        return "<style>%s</style>" % ("@media %s{%s}" % (media, css) if media and media != "all" else css)

    return _LINK.sub(sub, page), missed


def _read_file(path):
    if os.path.getsize(path) > MAX_BYTES:
        raise TargetError("%s is larger than %d MB" % (path, MAX_BYTES // 2**20))
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def resolve(target, allow_private=True, allow_files=True):
    """-> list of (name, content, kind)."""
    if target == "-" and allow_files:
        text = sys.stdin.read()
        return [("<stdin>", text, _sniff(text))]
    low = target.lower()
    if low.startswith(("http://", "https://")):
        text, ctype, final = _get(target, allow_private=allow_private)
        kind = "html" if "html" in ctype else ("md" if "markdown" in ctype or "text/plain" in ctype
                                               else _sniff(text))
        if kind == "html":
            text, _missed = inline_css(text, final, allow_private=allow_private)
        return [(target, text, kind)]
    if low.startswith("github:"):
        spec = target.split(":", 1)[1]
        repo, _, ref = spec.partition("@")
        if repo.count("/") != 1:
            raise TargetError("use github:owner/repo")
        url = "https://api.github.com/repos/%s/readme" % urllib.parse.quote(repo)
        if ref:
            url += "?ref=" + urllib.parse.quote(ref)
        text, _, _ = _get(url, "application/vnd.github+json")
        d = json.loads(text)
        body = base64.b64decode(d.get("content", "")).decode("utf-8", errors="replace")
        name = d.get("path", "README.md")
        return [("github:%s/%s" % (repo, name), body, _kind_of_name(name) or "md")]
    if low.startswith("npm:"):
        pkg = target.split(":", 1)[1]
        text, _, _ = _get("https://registry.npmjs.org/" + urllib.parse.quote(pkg, safe="@"))
        d = json.loads(text)
        return [("npm:%s/README" % pkg, d.get("readme") or "", "md")]
    if low.startswith("pypi:"):
        pkg = target.split(":", 1)[1]
        text, _, _ = _get("https://pypi.org/pypi/%s/json" % urllib.parse.quote(pkg))
        info = json.loads(text).get("info", {})
        return [("pypi:%s/description" % pkg, info.get("description") or "", "md")]
    if not allow_files:
        raise TargetError("only http(s) URLs and github:/npm:/pypi: targets are allowed here")
    if os.path.isdir(target):
        pages = []
        for root, dirs, files in os.walk(target):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for fn in sorted(files):
                kind = _kind_of_name(fn)
                path = os.path.join(root, fn)
                if kind and os.path.getsize(path) <= MAX_BYTES:
                    pages.append((path, _read_file(path), kind))
        return pages
    if os.path.isfile(target):
        text = _read_file(target)
        return [(target, text, _kind_of_name(target) or _sniff(text))]
    raise TargetError("no such file, directory or target: %s" % target)
