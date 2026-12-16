"""The pixel pass is optional, server-controlled and fails closed."""
import json
import os

import pytest

from onscreenonly import __main__ as cli, mcp, read
from onscreenonly.render import Renderer
from onscreenonly.targets import TargetError

VALID = {"id": "0", "title": "", "markdown": "Article", "removed": {},
         "pixels": {"checked": 1, "rejected": 0}}


@pytest.fixture(autouse=True)
def default_limits(monkeypatch):
    monkeypatch.delenv("ONSCREENONLY_LONG_MARKDOWN", raising=False)


def test_pixel_worker_limits(monkeypatch):
    workers = []
    monkeypatch.setattr(read, "render", lambda items, **kw: workers.append(kw["concurrency"]))
    for setting in ("0", "true", "1"):
        monkeypatch.setenv("ONSCREENONLY_LONG_MARKDOWN", setting)
        for concurrency in (0, 4):
            read.read_pages([], concurrency=concurrency, verify_pixels=True)
        read.read_pages([], concurrency=4)
    assert workers == [1, 2, 4, 1, 2, 4, 1, 1, 4]


@pytest.mark.parametrize("reply", [
    None, [], {}, {"markdown": "unchecked"}, dict(VALID, pixels={"checked": 0, "rejected": 0}),
    dict(VALID, removed={"pixel_unverified": 1}, pixels={"checked": 1, "rejected": 1}),
    dict(VALID, id="1"), dict(VALID, title="unmeasured"), dict(VALID, error="page text"),
    dict(VALID, removed={"unexpected": 1}), dict(VALID, pixels={"checked": True, "rejected": 0}),
    dict(VALID, pixels={"checked": 1, "rejected": 2}),
    dict(VALID, pixels={"checked": 1, "rejected": 1}),
])
def test_unusable_results(monkeypatch, reply):
    monkeypatch.setattr(read, "render", lambda *a, **kw: {"0": reply})
    [result] = read.read_pages([("test", "", "html")], verify_pixels=True)
    assert result == {"name": "test", "error": "pixel verification failed",
                      "markdown": "", "removed": {}, "summary": ""}


def test_cli_pixel_errors(monkeypatch, capsys, tmp_path):
    path = tmp_path / "notes.html"
    path.write_text("<p>Text</p>")
    monkeypatch.setattr(read, "render", lambda *a, **kw: {})
    assert cli.main(["read", "--verify-pixels", "--json", str(path)]) == 2
    assert json.loads(capsys.readouterr().out)[0]["error"] == "pixel verification failed"
    assert cli.main(["read", "--concurrency", "0", str(path)]) == 3


def test_mcp_owner_controls_mode(monkeypatch):
    def resolve(url, **options):
        assert options == {"allow_files": False, "allow_private": False, "require_css": True}
        return [(url, "<p>Article</p>", "html")]

    def render(items, **kw):
        assert items[0]["verifyPixels"] is True
        return {"0": VALID}

    monkeypatch.setattr(mcp, "resolve", resolve)
    monkeypatch.setattr(read, "render", render)
    request = {"id": 3, "method": "tools/call", "params": {"name": "read_page",
               "arguments": {"url": "https://example.org/", "verify_pixels": False}}}
    result = mcp.handle(request, verify_pixels=True)["result"]
    assert not result["isError"]
    assert "pixel check: 1 text node checked" in result["content"][0]["text"]
    monkeypatch.setattr(read, "render", lambda *a, **kw: {"0": {"markdown": "unchecked"}})
    result = mcp.handle(request, verify_pixels=True)["result"]
    assert result["isError"] and "unchecked" not in str(result)
    with pytest.raises(TargetError):
        mcp.read_page({"url": "http://example.org/", "max_chars": []})


@pytest.fixture(scope="module")
def renderer():
    if not os.environ.get("ONSCREENONLY_CHROMIUM"):
        pytest.skip("set ONSCREENONLY_CHROMIUM to test pixel comparisons")
    engine = Renderer()
    try:
        yield engine
    finally:
        engine.close()


def check(renderer, html, kind="html"):
    [out] = read.read_pages([("fixture", html, kind)], verify_pixels=True, renderer=renderer)
    assert "error" not in out, out
    return out


def test_composited_text_and_repeated_labels(renderer):
    html = """<h1>Documentation</h1><p>Release notes</p>
        <p style="filter:opacity(0)">Release notes</p>
        <p style="filter:opacity(0)">Draft only</p>
        <p>한글 문서 · café · 進捗</p>"""
    out = check(renderer, html)
    assert out["markdown"] == "# Documentation\n\nRelease notes\n\n한글 문서 · café · 進捗"
    assert out["pixels"] == {"checked": 5, "rejected": 2}
    assert out["removed"] == {"pixel_unverified": 2}


def test_partial_box_and_tiled_page(renderer):
    out = check(renderer, """<style>p{font:20px monospace}</style>
        <p style="white-space:nowrap;overflow:hidden;width:12ch">Monday hours extra</p>
        <p style="position:absolute;top:1775px">Across tiles</p>
        <p style="margin-top:2100px">Last line</p>""")
    assert "Monday" not in out["markdown"]
    assert "Across tiles" in out["markdown"] and "Last line" in out["markdown"]
    assert out["pixels"]["rejected"] == 1


def test_overlapping_nodes_cannot_share_evidence(renderer):
    out = check(renderer, """<style>span{position:absolute;top:90px;left:20px;font:20px monospace}</style>
        <p>Independent</p><span>Monday</span><span style="filter:opacity(0)">Sunday</span>""")
    assert out["markdown"] == "Independent"
    assert out["pixels"] == {"checked": 3, "rejected": 2}


def test_offset_crops_across_boundaries_and_empty_tiles(renderer):
    out = check(renderer, """<!doctype html><style>
        body {height: 6400px}
        p {position:absolute;right:12px;margin:0;font:24px/24px sans-serif}
        </style>
        <p style="top:1790px">Across the seam</p>
        <p style="top:2200px;filter:opacity(0)">Archived</p>
        <p style="top:6012px">Last tile</p>""")
    assert out["markdown"] == "Across the seam\n\nLast tile"
    assert out["pixels"] == {"checked": 3, "rejected": 1}
    assert out["removed"] == {"pixel_unverified": 1}


def test_static_policy_and_structure(renderer):
    result = check(renderer, """<title>Tab only</title><style>i::before{content:"Generated"}</style>
        <h1>Tools</h1><i>Label</i> <a href="https://example.org/destination">Guide</a>
        <script>document.body.innerHTML = 'Replaced'</script>
        <iframe srcdoc="<p>Frame text</p>"></iframe>
        <details><summary>More</summary><p>Extra info</p></details>
        <table><tr><th>Project</th><th>Version</th></tr><tr><td>Reader</td><td>2</td></tr></table>
        <pre><code class="language-private">print(123)</code></pre>""")
    assert not result["title"]
    for part in ("Replaced", "Tab only", "destination", "Generated", "Frame text", "private"):
        assert part not in result["markdown"]
    for part in ("# Tools", "Label", "Guide", "Extra info", "| Reader | 2 |", "print(123)"):
        assert part in result["markdown"]


def test_no_candidates_and_recovery(renderer):
    out = check(renderer, "<div hidden>Draft</div><hr>")
    assert out["markdown"] == "" and out["pixels"] == {"checked": 0, "rejected": 0}
    [failed] = read.read_pages([("long", "<main style='height:17000px'>Overflow</main>", "html")],
                               verify_pixels=True, renderer=renderer)
    assert failed["error"] == "pixel verification failed" and not failed["markdown"]
    assert check(renderer, "# Back\n\n1. Ready", "md")["markdown"] == "# Back\n\n1. Ready"


def test_code_fences_survive_cleanup(renderer):
    data = "<pre><code>before\n```\nafter</code></pre>"
    for mode in (False, True):
        [out] = read.read_pages([("code", data, "html")], verify_pixels=mode, renderer=renderer)
        assert out["markdown"] == "````\nbefore\n```\nafter\n````"


def test_soft_wrap_preserves_markdown_code_only(renderer):
    line = "project/" + "abcdef" * 50
    body = "before\n\t" + line + "\n\nafter"
    source = "```sh\n" + body + "\n```\n\n    " + line
    raw = '<pre data-oso-code="example">unwrapped ' + line + '</pre>'
    out = check(renderer, source + "\n\n" + raw, "md")
    assert out["markdown"] == "```\n" + body + "\n```\n\n```\n" + line + "\n```"
    assert out["pixels"] == {"checked": 3, "rejected": 1}
    assert check(renderer, raw)["markdown"] == ""
    clipped = "<style>pre{white-space:pre;width:10ch;overflow:hidden}</style>\n\n"
    assert check(renderer, clipped + source, "md")["markdown"] == ""


@pytest.mark.skipif(not os.environ.get("ONSCREENONLY_CHROMIUM"), reason="needs Chrome")
def test_long_markdown_reaches_last_tile_in_parallel():
    def doc(n):
        return ('<style>body{margin:0} main{height:32000px;display:flex;'
                'flex-direction:column;justify-content:space-between}</style>\n\n'
                f'<main><div>First {n}</div><div><div style="filter:opacity(0)">Draft</div>'
                f'<div>Last {n}</div></div></main>')

    batch = [(kind, doc(i), kind) for i, kind in enumerate(("md", "text"))]
    results = read.read_pages(batch, concurrency=4, verify_pixels=True)
    assert len(results) == 2
    for i, out in enumerate(results):
        assert out["markdown"] == f"First {i}\n\nLast {i}"
        assert out["pixels"] == {"checked": 3, "rejected": 1}


def test_pixel_height_limits_and_resize_recovery(renderer):
    shrinking = ('<style>body{margin:0;height:17000px}'
                 '@media(min-height:1100px){body{height:1000px}}</style><p>Visible</p>')
    assert check(renderer, shrinking)["markdown"] == "Visible"
    assert check(renderer, shrinking.replace("17000", "34000"), "md")["markdown"] == "Visible"
    growing = ('<style>body{margin:0;height:1200px}'
               '@media(min-height:1100px){body{height:34000px}}</style>\n\nTop')
    too_tall = '<style>body{margin:0;height:32001px}</style>\n\nTop'
    for source in (too_tall, growing):
        [out] = read.read_pages([("long", source, "md")], verify_pixels=True, renderer=renderer)
        assert out["error"] == "pixel verification failed" and out["markdown"] == ""
    [normal] = read.read_pages([("long", too_tall, "md")], renderer=renderer)
    assert normal["markdown"] == "Top"
    assert check(renderer, "# Still usable", "md")["markdown"] == "# Still usable"


@pytest.fixture
def long_renderer(renderer, monkeypatch):
    # Keep the default renderer running with its original environment.
    renderer.warm()
    monkeypatch.setenv("ONSCREENONLY_LONG_MARKDOWN", "1")
    engine = Renderer(concurrency=1)
    try:
        yield engine
    finally:
        engine.close()


def test_in_viewport_edges_and_fixed_text(renderer, long_renderer):
    source = """<style>body{height:5400px;margin:0}
        p{position:absolute;margin:0;font:18px/24px monospace}
        </style>
<p style="position:fixed;top:0;left:0">Pinned</p>
<p style="right:0;top:1790px">Right</p>
<p style="left:0;bottom:0">Bottom</p>
<p style="right:0;bottom:0;filter:opacity(0)">Draft</p>"""
    out = check(long_renderer, source, "md")
    assert out == check(renderer, source, "md")
    assert out["markdown"] == "Pinned\n\nRight\n\nBottom"
    assert out["pixels"] == {"checked": 4, "rejected": 1}
    assert out["removed"] == {"pixel_unverified": 1}


def test_long_markdown_limits_and_reuse(renderer, long_renderer, monkeypatch):
    # Each line is a separate node. No line wraps at 1280 px.
    line = "<div>" + "X " * 60 + "</div>"
    dense = "<main style='font:16px/20px monospace'>" + line * 400 + "</main>"
    tall = ("<style>body{margin:0;height:48000px}p{position:absolute;margin:0;bottom:0}</style>\n\n"
            "<p>Last line</p><p style='right:0;filter:opacity(0)'>Draft</p>")

    def fails(engine, source, kind="md"):
        [out] = read.read_pages([("test", source, kind)], verify_pixels=True, renderer=engine)
        assert out.get("error") == "pixel verification failed" and not out["markdown"]

    fails(renderer, dense)
    fails(renderer, tall)
    assert check(long_renderer, dense, "md")["markdown"].count("X") == 24000
    fails(long_renderer, dense + "\n\nMore")
    fails(long_renderer, dense, "html")
    fails(long_renderer, tall, "html")
    fails(long_renderer, tall.replace("48000", "48001"))
    for kind in ("md", "text"):
        out = check(long_renderer, tall, kind)
        assert out["markdown"] == "Last line"
        assert out["pixels"] == {"checked": 2, "rejected": 1}

    monkeypatch.setattr(mcp, "resolve", lambda *a, **kw: [("test", tall, "md")])
    args = {"url": "github:example/docs", "long_markdown": True}
    with pytest.raises(TargetError, match="pixel verification failed"):
        mcp.read_page(args, renderer=renderer, verify_pixels=True)
    assert "Last line" in mcp.read_page(args, renderer=long_renderer, verify_pixels=True)
    assert check(long_renderer, "# Back", "md")["markdown"] == "# Back"


def test_node_launch_error(monkeypatch, capsys, tmp_path):
    file = tmp_path / "sample.md"
    file.write_text("# Test")
    monkeypatch.setenv("ONSCREENONLY_NODE", str(tmp_path))
    assert cli.main(["read", str(file)]) == 2
    assert "doctor" in capsys.readouterr().err
    monkeypatch.setattr(mcp, "resolve", lambda *args, **options: [("sample.md", "# Test", "md")])
    msg = {"id": 4, "method": "tools/call", "params": {"name": "read_page",
           "arguments": {"url": "https://example.org/"}}}
    assert mcp.handle(msg, renderer=Renderer())["result"]["isError"]


def test_unicode_separator_in_jsonl(monkeypatch):
    from onscreenonly import render
    from subprocess import CompletedProcess
    row = dict(VALID, markdown="one\u2028two")
    monkeypatch.setattr(render.subprocess, "run", lambda *args, **kwargs:
                        CompletedProcess([], 0, json.dumps(row, ensure_ascii=False) + "\n", ""))
    assert render.render([{"id": "0", "content": ""}]) == {"0": row}
