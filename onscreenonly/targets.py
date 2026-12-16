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
import codecs
import functools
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
GITHUB_JSON = "application/vnd.github+json"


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


def _public_addresses(host):
    """Resolve once. A mixed or incomplete answer is not safe to use."""
    host = (host or "").strip("[]").lower()
    name = host.rstrip(".")
    if (not name or "%" in host or name == "localhost"
            or name.endswith((".localhost", ".local", ".internal"))):
        raise TargetError("refused a local or private network address")
    try:
        addrs = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            records = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            addrs = [ipaddress.ip_address(a[4][0]) for a in records]
        except (OSError, ValueError):
            raise TargetError("could not resolve a public network address") from None
    if not addrs or any(not a.is_global or a.is_multicast or a.is_reserved
                        or (a.version == 6 and a.is_site_local) for a in addrs):
        raise TargetError("refused a local or private network address")
    return tuple(dict.fromkeys(str(a) for a in addrs))


def _private_host(host):
    try:
        _public_addresses(host)
    except TargetError:
        return True
    return False


def _check_request(req, allow_private):
    try:
        u = urllib.parse.urlsplit(req.full_url)
        if (u.scheme not in ("http", "https") or not u.hostname or u.username is not None
                or u.port == 0 or re.search(r"[\s%\\]", u.netloc)):
            raise TargetError("invalid HTTP(S) URL")
    except ValueError:
        raise TargetError("invalid HTTP(S) URL") from None
    if not allow_private:
        req.public_ips = _public_addresses(u.hostname)
    return req


def _connect(ips, address, timeout, source_address):
    """Only change the TCP destination. HTTP Host and TLS verification use the original name."""
    for ip in ips:
        try:
            return socket.create_connection((ip, address[1]), timeout, source_address)
        except OSError:
            if ip == ips[-1]:
                raise


class _PublicHTTP(urllib.request.HTTPHandler, urllib.request.HTTPSHandler):
    def do_open(self, http_class, req, **kwargs):
        def pinned(host, **options):
            conn = http_class(host, **options)
            # The http.client socket factory is per connection. Do not silently fall
            # back to a second hostname lookup on an unsupported Python runtime.
            if not hasattr(conn, "_create_connection"):
                raise TargetError("this Python runtime does not support pinned connections")
            conn._create_connection = functools.partial(_connect, req.public_ips)
            return conn

        return super().do_open(pinned, req, **kwargs)


class _Guard(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_private=False):
        self.allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        return _check_request(new, self.allow_private)


def _get(url, accept=None, allow_private=True, limit=MAX_BYTES):
    """-> (text, content type, final url)."""
    headers = {"User-Agent": UA}
    if accept:
        headers["Accept"] = accept
    try:
        req = _check_request(urllib.request.Request(url, headers=headers), allow_private)
        # Only the explicit github: resolver requests this media type. Never authenticate
        # a supplied page URL, a linked stylesheet, or a follow-up redirect.
        if accept == GITHUB_JSON and url.startswith("https://api.github.com/repos/"):
            token = os.environ.get("GITHUB_TOKEN")
            if token:
                req.add_unredirected_header("Authorization", "Bearer " + token)
        handlers = [_Guard(allow_private)]
        if not allow_private:
            handlers.extend([urllib.request.ProxyHandler({}), _PublicHTTP()])
        opener = urllib.request.build_opener(*handlers)
        with opener.open(req, timeout=60) as r:
            data = r.read(limit + 1)
            ctype = str(r.headers.get("Content-Type", ""))
            final = r.geturl()
    except TargetError:
        raise
    except Exception as e:  # noqa: BLE001 - report any fetch failure as a target error
        raise TargetError("could not fetch %s: %s" % (url, e))
    if len(data) > limit:
        raise TargetError("%s is larger than %d MB" % (url, limit // 2**20))
    match = re.search(r"(?:^|;)\s*charset\s*=\s*([^;]*)", ctype, re.I)
    charset = match.group(1).strip().strip("\"'") if match else "utf-8"
    try:
        if match:
            codecs.lookup(charset)  # empty response bodies skip the decoder
        text = data.decode(charset, errors="replace")
    except (LookupError, ValueError):
        raise TargetError("invalid response charset") from None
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
        try:
            url = urllib.parse.urljoin(base, attrs["href"])
        except ValueError:
            missed.append(attrs["href"])
            return ""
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


def _registry(url, allow_private, accept=None):
    text, _, _ = _get(url, accept, allow_private=allow_private)
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise TargetError("invalid JSON from registry") from None
    if not isinstance(data, dict):
        raise TargetError("invalid registry response")
    return data


def resolve(target, allow_private=True, allow_files=True, require_css=False):
    """Resolve a target. With require_css, reject pages with incomplete stylesheet coverage."""
    if not isinstance(target, str) or not target or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", target):
        raise TargetError("invalid target")
    if target == "-" and allow_files:
        text = sys.stdin.read()
        return [("<stdin>", text, _sniff(text))]
    low = target.lower()
    if low.startswith(("http://", "https://")):
        text, ctype, final = _get(target, allow_private=allow_private)
        ctype = ctype.lower()
        kind = "html" if "html" in ctype else ("md" if "markdown" in ctype or "text/plain" in ctype
                                               else _sniff(text))
        if kind == "html":
            text, missed = inline_css(text, final, allow_private=allow_private)
            if require_css and missed:
                raise TargetError("could not load all linked stylesheets")
        return [(target, text, kind)]
    if low.startswith("github:"):
        spec = target.split(":", 1)[1]
        repo, _, ref = spec.partition("@")
        if (not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repo)
                or repo.split("/")[1] in (".", "..")):
            raise TargetError("use github:owner/repo")
        url = "https://api.github.com/repos/%s/readme" % urllib.parse.quote(repo)
        if ref:
            url += "?ref=" + urllib.parse.quote(ref)
        d = _registry(url, allow_private, GITHUB_JSON)
        name = d.get("path", "README.md")
        content = d.get("content")
        if (not isinstance(name, str) or not isinstance(content, str)
                or d.get("encoding", "base64") != "base64"):
            raise TargetError("invalid GitHub README response")
        try:
            body = base64.b64decode("".join(content.split()), validate=True).decode("utf-8", errors="replace")
        except ValueError:
            raise TargetError("invalid GitHub README encoding") from None
        return [("github:%s/%s" % (repo, name), body, _kind_of_name(name) or "md")]
    if low.startswith(("npm:", "pypi:")):
        pkg = target.split(":", 1)[1]
        if not pkg or pkg in (".", ".."):
            raise TargetError("missing or invalid package name")
        if low.startswith("npm:"):
            url = "https://registry.npmjs.org/" + urllib.parse.quote(pkg, safe="@")
            body = _registry(url, allow_private).get("readme")
            name = "npm:%s/README" % pkg
        else:
            url = "https://pypi.org/pypi/%s/json" % urllib.parse.quote(pkg, safe="")
            info = _registry(url, allow_private).get("info")
            body = info.get("description") if isinstance(info, dict) else None
            name = "pypi:%s/description" % pkg
        if not isinstance(body, str):
            raise TargetError("missing or invalid package description")
        return [(name, body, "md")]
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
