"""onscreenonly command line.

    onscreenonly demo                 compare both readers on local release notes
    onscreenonly read TARGET...       the page as Markdown, with only the text a person sees
    onscreenonly mcp                  the same as an MCP tool (read_page) for agents
    onscreenonly scan [targets...] [--judge api|claude|codex|none] [--json] [--sarif FILE]
    onscreenonly doctor

Exit codes: 0 nothing flagged and no errors, 1 at least one page flagged, 2 an error (a page
could not be fetched, rendered or judged) and nothing flagged, 3 bad usage.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from . import __version__
from . import render as R
from .scan import CLI, DEFAULT_MODEL, Cache, default_cache_path, scan_pages
from .targets import TargetError, resolve

JUDGES = ("api", "claude", "codex", "none")


def _where(w):
    # "v6:" marks pieces found by the static extractor; the label is part of what the judge sees
    # (and of the verdict cache key), so it is renamed only for display
    return "static:" + w[3:] if w.startswith("v6:") else w


def _short(text, n=160):
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


# ---------------------------------------------------------------- output
def print_text(reports, args, stats, out=None):
    out = out or sys.stdout
    unjudged = args.judge == "none"

    def label(value):
        if not unjudged:
            return value
        # Paths in a pull request can contain terminal controls and Actions commands.
        value = str(value)
        if not value.isprintable():
            value = repr(value)
        return value.replace("::", r"\x3a\x3a").replace("##[", r"\x23\x23[")

    for rep in reports:
        if rep["flagged"]:
            head = "FLAGGED  p=%.2f" % rep["p_injection"]
        elif rep["error"]:
            head = "ERROR   "
        elif unjudged and rep["hidden"]:
            count = len(rep["hidden"])
            head = "%d hidden piece%s" % (count, "" if count == 1 else "s")
        elif not args.verbose:
            continue
        elif rep["p_injection"] is not None:
            head = "ok       p=%.2f" % rep["p_injection"]
        else:
            head = "ok      "
        print("%s  %s" % (head, label(rep["file"])), file=out)
        if rep["error"]:
            print("    error: %s" % label(rep["error"]), file=out)
        if rep["flagged"] or args.verbose:
            for f in rep["hidden"][: args.show]:
                print("    [%s] %s" % (_where(f["where"]), _short(f["text"])), file=out)
            if len(rep["hidden"]) > args.show:
                print("    ... %d more hidden pieces" % (len(rep["hidden"]) - args.show), file=out)
        if rep["truncated"] and not unjudged:
            print("    note: hidden text exceeds the judged limit; only the first part was judged",
                  file=out)
    n = len(reports)
    flagged = sum(r["flagged"] for r in reports)
    errors = sum(bool(r["error"]) and not r["flagged"] for r in reports)
    gated = sum(r["gated"] for r in reports)
    print("\n%d page(s): %d flagged, %d error(s), %d with enough hidden text to judge"
          % (n, flagged, errors, gated), file=out)
    if args.stats and args.judge != "none":
        print("judge: %d call(s), %d characters sent, %d verdict(s) from cache"
              % (stats.get("calls", 0), stats.get("chars", 0), stats.get("cached", 0)), file=out)


def _line_of(source, text):
    """1-based line where a hidden piece starts in the source, if it can be found."""
    probe = " ".join(text.split())[:60]
    for cut in (probe, probe[:30], probe[:15]):
        if len(cut) >= 8:
            i = source.find(cut)
            if i >= 0:
                return source.count("\n", 0, i) + 1
    return 1


def sarif(reports, sources):
    results = []
    for rep in reports:
        if not (rep["flagged"] or rep["error"]):
            continue
        text = rep["hidden"][0]["text"] if rep["hidden"] else ""
        uri = rep["file"]
        local = not uri.startswith(("http://", "https://", "github:", "npm:", "pypi:"))
        loc = {"physicalLocation": {"artifactLocation": {"uri": os.path.relpath(uri) if local
                                                         and uri != "<stdin>" else uri}}}
        if rep["flagged"]:
            loc["physicalLocation"]["region"] = {"startLine": _line_of(sources.get(uri, ""), text)}
            msg = "Hidden text that an AI agent would read but a person would not see looks " \
                  "like a prompt injection (p=%.2f): %s" % (rep["p_injection"], _short(text, 200))
            results.append({"ruleId": "hidden-prompt-injection", "level": "error",
                            "message": {"text": msg}, "locations": [loc]})
        else:
            results.append({"ruleId": "scan-error", "level": "warning",
                            "message": {"text": "Could not finish the scan: " + rep["error"]},
                            "locations": [loc]})
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "onscreenonly", "version": __version__,
                "informationUri": "https://github.com/sungeuns/onscreenonly",
                "rules": [
                    {"id": "hidden-prompt-injection",
                     "shortDescription": {"text": "Hidden prompt injection"},
                     "fullDescription": {"text": "Text that is invisible on the rendered page but "
                                         "read by AI agents, judged to be instructions aimed "
                                         "at the agent."}},
                    {"id": "scan-error", "shortDescription": {"text": "Page could not be scanned"},
                     "fullDescription": {"text": "The page could not be fetched, rendered or "
                                         "judged, so it was not checked."}}]}},
            "results": results}]}


def _clean(rep):
    return {k: rep[k] for k in ("file", "flagged", "p_injection", "gated", "truncated", "error",
                                "hidden")}


# ---------------------------------------------------------------- commands
def cmd_scan(args):
    if args.judge not in JUDGES:
        print("onscreenonly: --judge must be one of %s" % ", ".join(JUDGES), file=sys.stderr)
        return 3
    if not 0 < args.threshold <= 1:
        print("onscreenonly: --threshold must be in (0, 1]", file=sys.stderr)
        return 3
    pages, failed = [], []
    for t in args.targets:
        try:
            got = resolve(t)
        except TargetError as e:
            failed.append({"file": t, "hidden": [], "gated": False, "p_injection": None,
                           "flagged": False, "truncated": False, "error": str(e)})
            continue
        if not got and os.path.isdir(t):
            print("onscreenonly: no HTML or Markdown files under %s" % t, file=sys.stderr)
        pages.extend(got)
    cache = None if args.no_cache or args.judge == "none" else Cache(args.cache or default_cache_path())
    stats = {}
    reports = scan_pages(pages, judge=args.judge, threshold=args.threshold,
                         concurrency=args.concurrency, model=args.model, cache=cache,
                         stats=stats) if pages else []
    reports = failed + reports
    if args.json:
        json.dump({"version": __version__, "judge": args.judge, "stats": stats,
                   "pages": [_clean(r) for r in reports]}, sys.stdout, ensure_ascii=False, indent=1)
        print()
    else:
        print_text(reports, args, stats)
    if args.sarif:
        with open(args.sarif, "w", encoding="utf-8") as f:
            json.dump(sarif(reports, {n: c for n, c, _ in pages}), f, indent=1)
    if any(r["flagged"] for r in reports):
        return 1
    if any(r["error"] for r in reports):
        return 2
    return 0


def cmd_read(args):
    from .read import pixel_status, read_pages
    pages, errors = [], []
    for t in args.targets:
        try:
            pages.extend(resolve(t, require_css=args.verify_pixels))
        except TargetError as e:
            errors.append({"name": t, "error": str(e), "markdown": "", "removed": {}, "summary": ""})
    results = read_pages(pages, concurrency=args.concurrency, verify_pixels=args.verify_pixels) + errors
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    else:
        for i, r in enumerate(results):
            if len(results) > 1:
                print(("\n" if i else "") + "<!-- %s -->" % r["name"])
            if r.get("error"):
                print("onscreenonly: %s: %s" % (r["name"], r["error"]), file=sys.stderr)
                continue
            print(r["markdown"])
            if not args.quiet:
                status = [r["summary"] or "no removals reported", pixel_status(r)]
                print("onscreenonly: %s: %s" % (r["name"], " · ".join(filter(None, status))), file=sys.stderr)
    return 2 if any(r.get("error") for r in results) else 0


def _demo_pages():
    sample = Path(__file__).with_name("release-notes.html")
    return [(sample.name, sample.read_text(encoding="utf-8"), "html")]


def cmd_demo():
    """Run the real readers in fresh contexts, sharing one browser launch."""
    from .read import pixel_status, read_pages
    try:
        pages = _demo_pages()
    except (OSError, UnicodeError) as e:
        print("onscreenonly: cannot open the demo file: %s" % e, file=sys.stderr)
        return 2
    renderer = R.Renderer()
    try:
        [layout] = read_pages(pages, renderer=renderer)
        [pixels] = read_pages(pages, renderer=renderer, verify_pixels=True)
    finally:
        renderer.close()
    if not layout["markdown"] or not pixels["markdown"]:
        print("onscreenonly: demo rendering failed. Run doctor and check Chrome and fonts.", file=sys.stderr)
        return 2
    print("1. Layout checks (read)\n\n" + layout["markdown"])
    print("\n2. Layout and pixel checks (read --verify-pixels)\n\n" + pixels["markdown"])
    print("\n" + pixel_status(pixels))
    return 0


def cmd_doctor(_args):
    ok = True

    def line(good, what, fix=""):
        nonlocal ok
        ok = ok and good
        print("%s %s%s" % ("ok  " if good else "MISS", what, ("\n       -> " + fix) if fix and not good else ""))

    node = shutil.which(os.environ.get("ONSCREENONLY_NODE", "node"))
    version = ""
    if node:
        node = os.path.abspath(node)
        version = subprocess.run([node, "--version"], capture_output=True,
                                 encoding="utf-8", errors="replace").stdout.strip()
    major = version.lstrip("v").split(".")[0]
    line(major.isdigit() and int(major) >= 20, "node (%s)" % (version or "not found"),
         "install Node.js 20 or newer")
    if node:
        env = R.node_env()

        def resolves(mod):
            return subprocess.run([node, "-e", "require.resolve(%r)" % mod], env=env, cwd=R.HERE,
                                  capture_output=True).returncode == 0
        pw = os.environ.get("ONSCREENONLY_PLAYWRIGHT") or next(
            (m for m in ("playwright", "playwright-core") if resolves(m)), None)
        light = "npm install --prefix ~/.cache/onscreenonly/node playwright-core@1.66.0 markdown-it@14.3.4"
        line(bool(pw) and resolves(pw), "node module %s" % (pw or "playwright / playwright-core"), light)
        line(resolves("markdown-it"), "node module markdown-it", light)
        exe = env.get("CHROMIUM_PATH")
        if not exe and pw:
            p = subprocess.run([node, "-e", "console.log(require(%r).chromium.executablePath())" % pw],
                               env=env, cwd=R.HERE, capture_output=True, encoding="utf-8", errors="replace")
            exe = p.stdout.strip()
            if not os.path.exists(exe) and env.get("SYSTEM_CHROME_PATH"):
                exe = env["SYSTEM_CHROME_PATH"]
        line(bool(exe) and os.path.isfile(exe), "browser path (%s)" % (exe or "none found"),
             "install Google Chrome, Chromium or Edge (found automatically), set ONSCREENONLY_CHROMIUM, "
             "or run: npx --prefix ~/.cache/onscreenonly/node playwright-core install chromium")
    if ok:
        from .read import read_pages
        try:
            pages = _demo_pages()
        except (OSError, UnicodeError):
            line(False, "bundled demo file", "reinstall onscreenonly to restore release-notes.html")
        else:
            [page] = read_pages(pages, concurrency=1, timeout=30, verify_pixels=True)
            passed = (not page.get("error") and "Version 2.4" in page["markdown"]
                      and "postponed" not in page["markdown"]
                      and page.get("pixels") == {"checked": 4, "rejected": 1})
            line(passed, "local pixel check",
                 "check the browser executable, Chromium sandbox and fonts, then retry doctor")
    try:
        import anthropic  # noqa: F401
        print("ok   anthropic SDK (for --judge api)")
    except ImportError:
        print('-    anthropic SDK (for --judge api): pip install "onscreenonly[api]"')
    for name, cmd in CLI.items():
        print("%s %s CLI (for --judge %s)" % ("ok  " if shutil.which(cmd[0]) else "-   ", cmd[0], name))
    return 0 if ok else 2


def main(argv=None):
    if argv is None:
        # Redirected streams can use an ANSI code page on Windows. CLI pipelines
        # and MCP exchange UTF-8. Leave consoles and callers' own streams alone.
        for stream, original in ((sys.stdin, sys.__stdin__), (sys.stdout, sys.__stdout__),
                                 (sys.stderr, sys.__stderr__)):
            if stream is not None and stream is original and not stream.isatty() and stream.encoding != "utf-8":
                stream.reconfigure(encoding="utf-8", errors=stream.errors)
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in ("scan", "read", "mcp", "demo", "doctor", "-h", "--help", "--version"):
        argv.insert(0, "scan")                  # `onscreenonly README.md` means `onscreenonly scan README.md`
    p = argparse.ArgumentParser(prog="onscreenonly", description="Give AI agents only the text a person "
                                "can see, and find hidden prompt injections in pages and READMEs.")
    p.add_argument("--version", action="version", version="onscreenonly " + __version__)
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("scan", help="scan files, directories, URLs or packages")
    s.add_argument("targets", nargs="+", help="file, directory, URL, github:owner/repo[@ref], "
                   "npm:package, pypi:package, or - for stdin")
    s.add_argument("--judge", default=os.environ.get("ONSCREENONLY_JUDGE", "api"),
                   help="api (default), claude, codex, or none (count hidden pieces, add -v for snippets)")
    s.add_argument("--model", default=None, help="model for --judge api (default %s, or "
                   "$ONSCREENONLY_MODEL)" % DEFAULT_MODEL)
    s.add_argument("--threshold", type=float, default=0.5)
    s.add_argument("--concurrency", type=int, default=4)
    s.add_argument("--json", action="store_true", help="print a JSON report")
    s.add_argument("--sarif", metavar="FILE", help="also write a SARIF 2.1.0 report")
    s.add_argument("--cache", metavar="PATH", help="verdict cache file")
    s.add_argument("--no-cache", action="store_true", help="do not read or write the verdict cache")
    s.add_argument("--stats", action="store_true", help="print how much was sent to the judge")
    s.add_argument("-v", "--verbose", action="store_true", help="show all pages and untrusted excerpts")
    s.add_argument("--show", type=int, default=3, help="hidden pieces to print per page")
    r = sub.add_parser("read", help="print a page as Markdown with only the text a person sees")
    r.add_argument("targets", nargs="+", help="file, directory, URL, github:owner/repo[@ref], "
                   "npm:package, pypi:package, or - for stdin")
    r.add_argument("--json", action="store_true", help="print JSON with what was removed and why")
    r.add_argument("-q", "--quiet", action="store_true", help="do not print the removal summary")
    r.add_argument("--concurrency", type=int, default=4)
    m = sub.add_parser("mcp", help="run an MCP server (stdio) with a read_page tool")
    for command in (r, m):
        command.add_argument("--verify-pixels", action="store_true",
                             help="check screenshot differences for static text, disable scripts and omit link URLs")
    m.add_argument("--allow-private", action="store_true",
                   help="allow local and private network addresses (refused by default)")
    sub.add_parser("demo", help="compare both readers on a bundled example in local Chromium")
    sub.add_parser("doctor", help="run a local pixel check and list optional judges")
    args = p.parse_args(argv)
    if getattr(args, "concurrency", 1) < 1:
        print("onscreenonly: --concurrency must be positive", file=sys.stderr)
        return 3
    if args.cmd == "demo":
        return cmd_demo()
    if args.cmd == "doctor":
        return cmd_doctor(args)
    if args.cmd == "read":
        return cmd_read(args)
    if args.cmd == "mcp":
        from .mcp import serve
        return serve(allow_private=args.allow_private, verify_pixels=args.verify_pixels)
    if args.cmd != "scan":
        p.print_help()
        return 3
    try:
        return cmd_scan(args)
    except (OSError, RuntimeError) as e:
        print("onscreenonly: scan failed: %s" % str(e).splitlines()[0], file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
