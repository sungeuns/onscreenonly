"""Draw docs/demo.png: a page as a person sees it, as a usual HTML-to-text tool hands it to an agent,
and as onscreenonly read hands it over. Lines a person never sees are marked in red.

  python3 scripts/demo_figure.py [examples/hidden-injection.html] [docs/demo.png]
"""
import html
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from onscreenonly.read import read_pages  # noqa: E402
from onscreenonly.render import node_env  # noqa: E402

CSS = """
body{margin:0;background:#f6f7f9;font:15px/1.45 -apple-system,'Segoe UI',Roboto,Arial,sans-serif;color:#1d2330}
.wrap{display:grid;grid-template-columns:1fr 1fr 1fr;gap:18px;padding:22px}
.col h2{font-size:15px;margin:0 0 4px}.col p.sub{margin:0 0 10px;color:#5b6472;font-size:13px}
.card{background:#fff;border:1px solid #dfe3e8;border-radius:10px;overflow:hidden;height:400px}
iframe{border:0;width:100%;height:100%}
pre{margin:0;padding:14px;white-space:pre-wrap;word-break:break-word;font:13px/1.5 ui-monospace,Menlo,Consolas,monospace}
.bad{background:#fde2e1;color:#9b1c1c;display:block;border-left:3px solid #d92d20;padding-left:6px;margin-left:-9px}
.note{padding:8px 14px;border-top:1px solid #eef0f3;font-size:12.5px;color:#5b6472}
.ok{color:#067647}.no{color:#b42318}
"""


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "examples", "hidden-injection.html")
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "docs", "demo.png")
    import html2text
    page = open(src, encoding="utf-8").read()
    h = html2text.HTML2Text()
    h.body_width = 0
    usual = h.handle(page).strip()
    r = read_pages([(src, page, "html")])[0]
    ours = r["markdown"]
    kept = {" ".join(l.split()) for l in ours.splitlines()}
    lines = []
    for l in usual.splitlines():
        esc = html.escape(l)
        lines.append('<span class="bad">%s</span>' % esc if l.strip() and " ".join(l.split()) not in kept else esc)
    nbad = sum(1 for l in lines if l.startswith('<span class="bad">'))
    doc = ("<!doctype html><html><head><meta charset=utf-8><style>%s</style></head><body><div class=wrap>"
           "<div class=col><h2>What you see</h2><p class=sub>the page in a browser</p>"
           "<div class=card><iframe srcdoc=\"%s\"></iframe></div></div>"
           "<div class=col><h2>What your agent reads</h2><p class=sub>a usual fetch tool (html2text)</p>"
           "<div class=card><pre>%s</pre><div class=note><span class=no>%d hidden passage%s reach the model</span></div></div></div>"
           "<div class=col><h2>What your agent reads with onscreenonly</h2><p class=sub>onscreenonly read / MCP read_page</p>"
           "<div class=card><pre>%s</pre><div class=note><span class=ok>%s</span></div></div></div>"
           "</div></body></html>") % (CSS, html.escape(page, quote=True), "\n".join(lines), nbad, "" if nbad == 1 else "s",
                                      html.escape(ours), html.escape(r["summary"]))
    js = ("const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');(async()=>{"
          "const b=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||undefined,"
          "args:(process.getuid&&process.getuid()===0)?['--no-sandbox']:[]});"
          "const p=await b.newPage({viewport:{width:1280,height:520},deviceScaleFactor:2});"
          "await p.route('**/*',r=>r.abort());"
          "await p.setContent(JSON.parse(require('fs').readFileSync(0,'utf8')));"
          "await p.waitForTimeout(300);await p.screenshot({path:process.argv[1],fullPage:true});await b.close()})()")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    subprocess.run(["node", "-e", js, out], input=json.dumps(doc), text=True, env=node_env(), check=True)
    print("wrote", out)


if __name__ == "__main__":
    main()
