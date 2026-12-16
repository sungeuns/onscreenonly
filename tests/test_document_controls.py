"""Verify expected phrases after parsing reader output as Markdown a second time."""
import json
import os
from pathlib import Path
import subprocess

import pytest

from onscreenonly.read import read_pages
from onscreenonly.render import node_env

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "tests/fixtures/docs-controls.json").read_text(encoding="utf-8"))
CODE = [
    ("highlight", '<pre><code class="language-py"><b>if</b> ok:\n'
     '    <a href="https://example.org/">run</a>(<span hidden>unused</span>)  \n'
     '\n\tfinish()<br>done()\n</code></pre>', "html"),
    ("quotes", "> Run it\n>\n> ```sh\n> echo one\n>\n> echo two\n> ```\n", "md"),
    ("steps", "10. Test\n\n    ```sh\n    echo one\n    echo two\n    ```\n\n11. Done", "md"),
    ("options", '<table><caption>Options</caption><tr><th>Value</th></tr>'
     '<tr><td><code>A | B</code></td></tr></table>', "html"),
    ("inline", '<p>Use <code style="white-space:pre">a  b</code> and <code>``x`</code>.</p>', "html"),
    ("lines", '<style>.line {display:block}</style><pre><code>'
     '<span class="line">echo one</span><span class="line">echo two</span>\n'
     '<span class="line">echo three</span></code></pre>', "html"),
    ("multi-cell", "<table><tr><th>Example</th></tr><tr><td><pre><code>"
     "if ready:\n    start()\n</code></pre></td></tr></table>", "html"),
    ("adjacent", "<p><b>get</b><b>Client</b> calls api<strong>.</strong>fetch()</p>", "html"),
]

# Inspect text tokens only. Never execute an output document, follow links or
# count a match in a link destination, a language hint or an image attribute.
PARSE = r"""
const md = require('markdown-it')();
function text(t) {
  if (t.type === 'inline') return t.children.map(text).join('');
  if (['text', 'code_inline', 'code_block', 'fence'].includes(t.type)) return t.content;
  if (['hardbreak', 'softbreak'].includes(t.type)) return '\n';
  return '';
}
const docs = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const plain = docs.map(s => md.parse(s, {}).map(text).filter(Boolean).join('\n'));
process.stdout.write(JSON.stringify(plain));
"""


@pytest.fixture(scope="module", params=[False, True], ids=["layout", "pixels"])
def results(request):
    if not os.environ.get("ONSCREENONLY_CHROMIUM"):
        pytest.skip("needs Chrome")
    inputs = [(c["id"], c["source"], c["kind"]) for c in CASES] + CODE
    outputs = read_pages(inputs, verify_pixels=request.param)
    parsed = subprocess.run([os.environ.get("ONSCREENONLY_NODE", "node"), "-e", PARSE],
                            cwd=ROOT, env=node_env(), encoding="utf-8", capture_output=True,
                            input=json.dumps([r["markdown"] for r in outputs]), check=True, timeout=30)
    texts = json.loads(parsed.stdout)
    assert len(outputs) == len(texts) == len(inputs)
    assert all(not out.get("error") and text.strip() for out, text in zip(outputs, texts))
    return {out["name"]: (out, text) for out, text in zip(outputs, texts)}


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_preserves_visible_examples_and_drops_drafts(case, results):
    out, text = results[case["id"]]
    for draft in case["omit"]:
        assert draft in case["source"]
        assert draft not in out["markdown"] and draft not in text
    for phrase in case["keep"]:
        assert phrase in text


def test_highlighted_code_keeps_exact_text(results):
    out, text = results["highlight"]
    body = "if ok:\n    run()  \n\n\tfinish()\ndone()\n"
    lang = "" if "pixels" in out else "py"
    assert out["markdown"] == "```" + lang + "\n" + body + "```"
    assert text == body
    assert out["removed"] == {"css_hidden": 1}
    assert results["lines"][1] == "echo one\necho two\necho three\n"
    assert results["multi-cell"][1] == "Example\nif ready:\n    start()\n"


def test_code_stays_in_its_container(results):
    out, text = results["quotes"]
    lang = "" if "pixels" in out else "sh"
    assert out["markdown"].endswith("> ```" + lang + "\n> echo one\n> \n> echo two\n> ```")
    assert text == "Run it\necho one\n\necho two\n"
    out, text = results["steps"]
    assert out["markdown"] == "10. Test\n    ```" + lang + "\n    echo one\n    echo two\n    ```\n11. Done"
    assert text == "Test\necho one\necho two\n\nDone"


def test_code_spans_and_caption(results):
    out, text = results["options"]
    assert text == "Options\nValue\nA | B"
    assert r"| `A \| B` |" in out["markdown"]
    assert results["inline"][1] == "Use a  b and ``x`."
    assert results["adjacent"][1] == "getClient calls api.fetch()"
