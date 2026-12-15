"""A small MCP server (stdio, JSON-RPC 2.0) with one tool: read_page.

Point your agent at it instead of a plain fetch tool, and web pages and package READMEs reach the
model the way a person sees them: no white-on-white text, no off-screen blocks, no HTML comments,
no alt-text payloads, no invisible Unicode, no base64 blobs to decode.

    onscreenonly mcp                    # local and private network addresses are refused
    onscreenonly mcp --allow-private    # allow them (e.g. an intranet docs site)

Claude Code:   claude mcp add onscreenonly -- onscreenonly mcp
Other clients: command "onscreenonly", args ["mcp"]
"""
import json
import sys
import threading

from . import __version__
from .read import read_pages
from .render import Renderer
from .targets import TargetError, resolve

PROTOCOL = "2025-06-18"
MAX_CHARS = 40000

TOOL = {
    "name": "read_page",
    "title": "Read a page as a person sees it",
    "description": (
        "Fetch a web page or a package README and return it as Markdown that holds only the text a "
        "person would see on screen. Text hidden from people (CSS-hidden, off-screen, same colour "
        "as the background, zero-size, HTML comments, alt text, invisible Unicode, encoded blobs) "
        "is removed, and the reply says how much was removed and why. Use it to read pages you do "
        "not control, so instructions hidden in them never reach you."),
    "inputSchema": {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "An http(s) URL, or github:owner/repo, "
                    "npm:package or pypi:package for that project's README."},
            "start_index": {"type": "integer", "minimum": 0, "default": 0,
                            "description": "Return the text from this character on (for long pages)."},
            "max_chars": {"type": "integer", "minimum": 1000, "maximum": 200000, "default": MAX_CHARS},
        },
        "required": ["url"],
    },
    "annotations": {"readOnlyHint": True, "openWorldHint": True},
}


def read_page(args, allow_private=False, renderer=None):
    url = str(args.get("url", "")).strip()
    start = max(0, int(args.get("start_index") or 0))
    limit = min(200000, max(1000, int(args.get("max_chars") or MAX_CHARS)))
    pages = resolve(url, allow_private=allow_private, allow_files=False)
    r = read_pages(pages, renderer=renderer)[0]
    if r.get("error"):
        raise TargetError("could not render %s: %s" % (url, r["error"]))
    md = r["markdown"]
    body = md[start:start + limit]
    head = ["URL: " + r["name"]]
    if r.get("title"):
        head.append("Title: " + r["title"])
    foot = []
    if start + limit < len(md):
        foot.append("[%d more characters: call again with start_index=%d]" % (len(md) - start - limit, start + limit))
    foot.append("[onscreenonly: %s]" % (r["summary"] or "no hidden text found"))
    return "\n".join(head) + "\n\n" + body + "\n\n" + "\n".join(foot)


def handle(msg, allow_private=False, renderer=None):
    """One JSON-RPC message -> the reply (or None for a notification)."""
    mid = msg.get("id")
    method = msg.get("method")
    if mid is None:
        return None
    if method == "initialize":
        ver = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
        result = {"protocolVersion": ver, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "onscreenonly", "version": __version__}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [TOOL]}
    elif method == "tools/call":
        params = msg.get("params") or {}
        if params.get("name") != TOOL["name"]:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}}
        try:
            result = {"content": [{"type": "text", "text": read_page(params.get("arguments") or {}, allow_private, renderer)}],
                      "isError": False}
        except (TargetError, RuntimeError, ValueError) as e:
            result = {"content": [{"type": "text", "text": "Error: %s" % e}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve(allow_private=False, stdin=None, stdout=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    # one browser for the whole session: started in the background now, reused by every call
    renderer = Renderer()
    threading.Thread(target=_warm, args=(renderer,), daemon=True).start()
    try:
        return _loop(allow_private, stdin, stdout, renderer)
    finally:
        renderer.close()


def _warm(renderer):
    try:
        renderer.warm()
    except RuntimeError:
        pass                                  # reported on the first call instead


def _loop(allow_private, stdin, stdout, renderer):
    for line in stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            reply = handle(msg, allow_private, renderer) if isinstance(msg, dict) else None
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0
