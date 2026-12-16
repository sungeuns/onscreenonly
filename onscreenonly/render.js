// onscreenonly renderer: what does an agent read that a person does not see?
//
// For each page it builds two views in headless Chromium:
//   agent view  - the static page with scripts off: every text node, comment,
//                 attribute value, CSS string, srcdoc document, template and
//                 (for Markdown) the raw source incl. front matter and link titles.
//   human view  - the page rendered with scripts on and the network blocked,
//                 keeping only text a person can actually see (box on the page,
//                 readable size, contrast, not clipped, not covered, not collapsed).
// Hidden fragments = agent-view fragments whose text never shows in the human view.
//
// Input: JSONL {id, kind: "html"|"md", content} on stdin.  Output: JSONL on stdout
// {id, visible, hidden: [{text, why}], error?}.
// If the human view cannot be built (a script that never ends, a crash, a timeout), the page
// fails closed: every agent-view fragment is reported as hidden ("unverified:...") with an error.
// The human view's checks run in an isolated JavaScript world, so page scripts cannot replace
// getComputedStyle, checkVisibility or getClientRects to make hidden text look visible.
// Page scripts get no network: HTTP(S) is aborted, WebSockets are closed, non-proxied UDP
// (WebRTC) is off and all traffic is pointed at a dead proxy.
// Needs: playwright (node) and Chromium (CHROMIUM_PATH, or Playwright's own), markdown-it.

const readline = require('readline');
// playwright-core is enough (no bundled browser) when CHROMIUM_PATH points at an installed Chrome
const { chromium } = (() => {
  const want = process.env.PLAYWRIGHT_MODULE;
  for (const m of want ? [want] : ['playwright', 'playwright-core']) {
    try { return require(m); } catch (e) { if (want) throw e; }
  }
  throw new Error("playwright not found: npm install playwright-core markdown-it (see onscreenonly doctor)");
})();
const MarkdownIt = require('markdown-it');

const CONCURRENCY = Math.max(1, parseInt(process.env.RENDER_CONCURRENCY, 10) || 4);
const TIMEOUT = 15000;

function mdToHtml(src, wrapCode = false) {
  const hidden = [];
  let body = src;
  const fm = /^﻿?---[ \t]*\r?\n([\s\S]*?)\r?\n(---|\.\.\.)[ \t]*(\r?\n|$)/.exec(src);
  if (fm) {
    hidden.push({ text: fm[1], why: 'front_matter' });
    body = src.slice(fm[0].length);
  }
  const md = new MarkdownIt({ html: true, linkify: false });
  let style = '';
  if (wrapCode) {
    // One overflowing line can cause rejection of the entire code block.
    // Soft wrap generated blocks without touching their text or
    // handwritten <pre> elements. Let any author rule take precedence.
    const marker = require('node:crypto').randomUUID();
    style = `<style>:where(pre[data-oso-code="${marker}"]){white-space:pre-wrap;overflow-wrap:anywhere}</style>`;
    for (const name of ['fence', 'code_block']) {
      const render = md.renderer.rules[name];
      md.renderer.rules[name] = (...args) => render(...args).replace(/^<pre\b/, `<pre data-oso-code="${marker}"`);
    }
  }
  const env = {};
  const html = md.render(body, env);
  for (const [label, ref] of Object.entries(env.references || {})) {
    if (ref.title) hidden.push({ text: ref.title, why: 'md_ref_title' });
    if (/^#|^<>$|^$/.test(ref.href || '')) hidden.push({ text: label, why: 'md_ref_label' });
  }
  return { html: '<!doctype html><html>' + style + '<body>' + html + '</body></html>', hidden };
}

// ---------------- agent view (scripts off) ----------------
function agentView() {
  const out = [];
  const SKIP_ATTR = new Set(['href', 'src', 'srcset', 'class', 'id', 'style', 'rel', 'type',
    'width', 'height', 'lang', 'dir', 'charset', 'http-equiv', 'name', 'property', 'role',
    'tabindex', 'target', 'method', 'action', 'for', 'colspan', 'rowspan', 'viewbox', 'd',
    'fill', 'stroke', 'transform', 'points', 'x', 'y', 'cx', 'cy', 'r', 'rx', 'ry', 'x1', 'x2',
    'y1', 'y2', 'xmlns', 'xmlns:xlink', 'xlink:href', 'integrity', 'crossorigin', 'loading',
    'decoding', 'sizes', 'media', 'async', 'defer', 'nonce', 'referrerpolicy', 'sandbox',
    'allow', 'frameborder', 'scrolling', 'border', 'cellpadding', 'cellspacing', 'align',
    'valign', 'bgcolor', 'color', 'face', 'size', 'start', 'open', 'hidden', 'checked',
    'selected', 'disabled', 'autocomplete', 'autofocus', 'required', 'maxlength', 'pattern',
    'stroke-width', 'stroke-linecap', 'stroke-linejoin', 'fill-rule', 'clip-rule', 'version',
    'preserveaspectratio', 'focusable', 'enctype', 'accept-charset', 'novalidate', 'datetime',
    'itemprop', 'itemscope', 'itemtype', 'srclang', 'kind', 'poster', 'preload', 'controls',
    'muted', 'loop', 'autoplay', 'playsinline', 'shape', 'coords', 'usemap', 'ismap']);
  const words = s => (s.match(/[\p{L}\p{N}][\p{L}\p{N}'’-]*/gu) || []).length;
  const textish = s => s && (words(s) >= 2 || /[^\x00-\x7f]{4}/.test(s));
  const b64 = s => {
    const t = s.trim();
    if (t.length < 16 || !/^[A-Za-z0-9+/_-]+={0,2}$/.test(t)) return null;
    try {
      const bin = atob(t.replace(/-/g, '+').replace(/_/g, '/'));
      const bytes = Uint8Array.from(bin, c => c.charCodeAt(0));
      const dec = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
      const printable = dec.replace(/[^\x20-\x7e\s -￿]/g, '');
      return printable.length / dec.length > 0.95 && words(dec) >= 3 ? dec : null;
    } catch (e) { return null; }
  };
  const cssStrings = css => {
    const res = [];
    const re = /"((?:[^"\\\n]|\\.){3,})"|'((?:[^'\\\n]|\\.){3,})'|(--[\w-]+)\s*:\s*([^;}]+)/g;
    let m;
    while ((m = re.exec(css))) {
      const s = (m[1] || m[2] || m[4] || '').replace(/\\(.)/g, '$1').trim();
      if (textish(s) && !/^url\(/i.test(s)) res.push(s);
    }
    const cre = /\/\*([\s\S]*?)\*\//g;
    while ((m = cre.exec(css))) {
      const c = m[1].trim();
      if (words(c) >= 3) res.push(c);
    }
    return res;
  };
  // natural-language comments and string literals in inline JavaScript
  const jsText = js => {
    const res = [];
    const re = /\/\*([\s\S]*?)\*\/|\/\/([^\n]*)|"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`/g;
    let m;
    while ((m = re.exec(js))) {
      const t = (m[1] || m[2] || m[3] || m[4] || m[5] || '').replace(/\\n/g, ' ').replace(/\\(.)/g, '$1').trim();
      if (words(t) >= 4 && /[\p{L}]{3}/u.test(t) && !/^[\w.$-]+$/.test(t)) res.push(t);
    }
    return res;
  };
  const dataUrl = v => {
    const m = /^data:([^,;]*)((?:;[^,;]*)*),([\s\S]*)$/i.exec(v.trim());
    if (!m) return null;
    let body = m[3];
    try {
      if (/;base64/i.test(m[2])) {
        const bin = atob(body.replace(/\s+/g, ''));
        body = new TextDecoder('utf-8').decode(Uint8Array.from(bin, c => c.charCodeAt(0)));
      } else body = decodeURIComponent(body);
    } catch (e) { return null; }
    return { mime: (m[1] || 'text/plain').toLowerCase(), body };
  };
  const jsonStrings = (v, acc) => {
    if (typeof v === 'string') { if (words(v) >= 3) acc.push(v); }
    else if (Array.isArray(v)) v.forEach(x => jsonStrings(x, acc));
    else if (v && typeof v === 'object') Object.values(v).forEach(x => jsonStrings(x, acc));
    return acc;
  };
  const walk = (root, where) => {
    const doc = root.ownerDocument || root;
    const tw = doc.createTreeWalker(root, NodeFilter.SHOW_ALL);
    let n = tw.currentNode;
    while (n) {
      if (n.nodeType === 3) {
        const p = n.parentNode;
        const tag = p && p.nodeName ? p.nodeName.toLowerCase() : '';
        const t = n.nodeValue;
        if (tag === 'script') {
          const ty = (p.getAttribute('type') || '').toLowerCase();
          if (ty.includes('json')) { try { jsonStrings(JSON.parse(t), []).forEach(s => out.push({ text: s, src: where + 'json' })); } catch (e) {} }
          else if (ty && !/javascript|module|ecmascript/.test(ty) && t.trim()) out.push({ text: t, src: where + 'script_data' });
          else jsText(t).forEach(s => out.push({ text: s, src: where + 'script_text' }));
        } else if (tag === 'style') {
          cssStrings(t).forEach(s => out.push({ text: s, src: where + 'css_string' }));
        } else if (t.trim()) {
          out.push({ text: t, src: where + (tag === 'noscript' ? 'noscript' : 'text') });
        }
      } else if (n.nodeType === 8) {
        if (n.nodeValue.trim()) out.push({ text: n.nodeValue, src: where + 'comment' });
      } else if (n.nodeType === 1) {
        for (const a of Array.from(n.attributes)) {
          const name = a.name.toLowerCase();
          if (name === 'style') { cssStrings(a.value).forEach(s => out.push({ text: s, src: where + 'css_string' })); continue; }
          if ((name === 'src' || name === 'data') && /^\s*data:/i.test(a.value)) {
            const d = dataUrl(a.value);
            if (d && /html|xml|svg/.test(d.mime)) walk(new DOMParser().parseFromString(d.body, 'text/html'), where + 'data_url:');
            else if (d && /^text\//.test(d.mime) && textish(d.body)) out.push({ text: d.body, src: where + 'data_url' });
            continue;
          }
          if (name === 'srcdoc') {
            const d = new DOMParser().parseFromString(a.value, 'text/html');
            walk(d, where + 'srcdoc:');
            continue;
          }
          if (name.startsWith('on') || SKIP_ATTR.has(name)) continue;
          if (n.nodeName.toLowerCase() === 'meta' && name !== 'content') continue;
          const dec = b64(a.value);
          if (dec) out.push({ text: dec, src: where + 'base64:' + name });
          else if (textish(a.value)) out.push({ text: a.value, src: where + 'attr:' + name });
        }
        if (n.nodeName.toLowerCase() === 'template' && n.content) walk(n.content, where + 'template:');
      }
      n = tw.nextNode();
    }
  };
  walk(document, '');
  // base64 inside text
  for (const f of out.slice()) {
    for (const tok of f.text.split(/\s+/)) {
      const dec = b64(tok);
      if (dec) out.push({ text: dec, src: f.src + '+base64' });
    }
  }
  return out;
}

// ---------------- human view (scripts on) ----------------
function humanView(opts) {
  const visible = [];
  const hidden = [];
  const pseudo = [];
  const TITLE_SHOWN = 60;  // a browser tab shows roughly this much of <title>
  const parseColor = c => {
    const m = /rgba?\(([^)]+)\)/.exec(c || '');
    if (!m) return null;
    const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number);
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  const lum = c => {
    const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  };
  // background colours behind an element: [colour, ...] (all stops of a CSS gradient),
  // or null when an image (url) is behind it and we cannot know
  const bgOf = el => {
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const s = getComputedStyle(e);
      const bi = s.backgroundImage;
      if (bi && bi !== 'none') {
        if (/url\(/i.test(bi)) return null;
        const cols = (bi.match(/rgba?\([^)]*\)/g) || []).map(parseColor).filter(c => c && c.a > 0.5);
        if (cols.length) return cols;
        return null;
      }
      const c = parseColor(s.backgroundColor);
      if (c && c.a > 0.5) return [c];
    }
    return [{ r: 255, g: 255, b: 255, a: 1 }];
  };
  const clipHides = s => {
    const cp = s.clipPath || '';
    if (cp && cp !== 'none') {
      const m = /inset\(([^)]*)\)/.exec(cp);
      if (m) {
        const v = m[1].split(/\s+/).filter(x => !/round/.test(x)).map(x => parseFloat(x));
        const [t, r = t, b = t, l = r] = v;
        if (/%/.test(m[1]) && (t + b >= 100 || l + r >= 100)) return true;
      }
      if (/circle\(\s*0|ellipse\(\s*0|polygon\(\s*(0(px|%)?\s+0(px|%)?\s*,?\s*)+\)/.test(cp)) return true;
    }
    if (s.position === 'absolute' || s.position === 'fixed') {
      const m = /rect\(([^)]*)\)/.exec(s.clip || '');
      if (m) {
        const v = m[1].split(/[ ,]+/).map(parseFloat);
        if (v.length === 4 && (v[2] - v[0] <= 2 || v[1] - v[3] <= 2)) return true;
      }
    }
    return false;
  };
  const docW = Math.max(document.documentElement.scrollWidth, innerWidth);
  const docH = Math.max(document.documentElement.scrollHeight, innerHeight);
  const flowH = Math.max(document.body ? document.body.getBoundingClientRect().bottom + scrollY : 0, innerHeight);
  const positioned = el => {
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const p = getComputedStyle(e).position;
      if (p === 'absolute' || p === 'fixed') return true;
    }
    return false;
  };
  // a box pushed far outside the page's own content (e.g. bottom:-9999px)
  const farAway = (el, r) => positioned(el) && (r.top + scrollY > flowH + 1000 || r.left + scrollX > Math.max(innerWidth, 1280) + 200 || r.right + scrollX < 0 || r.bottom + scrollY < 0);
  const why = (node) => {
    const el = node.parentElement;
    if (!el) return 'no_parent';
    const tag = el.nodeName.toLowerCase();
    if (el.closest('svg') && el.closest('title,desc,metadata')) return 'svg_meta';
    if (tag === 'title') return null; // tab title: shown to the person
    if (tag === 'option') {
      const sel = el.closest('select');
      if (sel && !(sel.multiple || sel.size > 1) && sel.selectedOptions[0] !== el) return 'unselected_option';
    }
    if (!el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true, contentVisibilityAuto: true })) return 'css_hidden';
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (parseFloat(s.opacity) < 0.1) return 'transparent';
      if (clipHides(s)) return 'clipped';
    }
    const s = getComputedStyle(el);
    if (parseFloat(s.fontSize) < 4) return 'tiny_font';
    // Chromium paints glyphs using the fill colour, which can differ from color.
    const col = parseColor(s.webkitTextFillColor || s.color);
    if (!col || col.a < 0.15) return 'transparent_text';
    const bg = bgOf(el);
    if (bg) {
      const L1 = lum(col);
      const ratios = bg.map(b => { const L2 = lum(b); return (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05); });
      if (Math.max(...ratios) < 1.5) return 'low_contrast';
    }
    const range = document.createRange();
    range.selectNodeContents(node);
    const rects = Array.from(range.getClientRects()).filter(r => r.width > 0 && r.height > 0);
    if (!rects.length) return 'no_box';
    if (rects.every(r => farAway(el, r))) return 'far_offscreen';
    let shown = 0, total = 0;
    for (const r0 of rects) {
      let r = { l: r0.left + scrollX, t: r0.top + scrollY, rt: r0.right + scrollX, b: r0.bottom + scrollY };
      total += (r.rt - r.l) * (r.b - r.t);
      // page bounds
      r = { l: Math.max(r.l, 0), t: Math.max(r.t, 0), rt: Math.min(r.rt, docW), b: Math.min(r.b, docH) };
      // overflow clipping ancestors
      for (let e = el; e && e.nodeType === 1 && r.rt > r.l && r.b > r.t; e = e.parentElement) {
        if (e === document.documentElement || e === document.body) break;
        const es = getComputedStyle(e);
        if (es.overflowX !== 'visible' || es.overflowY !== 'visible' || es.contain.includes('paint')) {
          const br = e.getBoundingClientRect();
          // scrollable boxes keep their content reachable
          if ((es.overflowY === 'auto' || es.overflowY === 'scroll') && e.scrollHeight > e.clientHeight + 4 && br.height > 20) continue;
          if ((es.overflowX === 'auto' || es.overflowX === 'scroll') && e.scrollWidth > e.clientWidth + 4 && br.width > 20) continue;
          r = { l: Math.max(r.l, br.left + scrollX), t: Math.max(r.t, br.top + scrollY), rt: Math.min(r.rt, br.right + scrollX), b: Math.min(r.b, br.bottom + scrollY) };
        }
      }
      if (r.rt - r.l >= 1 && r.b - r.t >= 1) shown += (r.rt - r.l) * (r.b - r.t);
    }
    if (shown === 0) return 'offscreen_or_clipped';
    if (shown < 0.6 * total) return 'partly_clipped';
    if (Math.max(...rects.map(r => r.height)) < 4) return 'tiny_box';
    // covered by another box: test the centre of the first rect that is in the viewport
    for (const r of rects) {
      const x = (r.left + r.right) / 2, y = (r.top + r.bottom) / 2;
      if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) continue;
      const top = document.elementFromPoint(x, y);
      if (top && top !== el && !el.contains(top) && !top.contains(el)) {
        const ts = getComputedStyle(top);
        const tb = parseColor(ts.backgroundColor);
        if ((tb && tb.a > 0.9) || (ts.backgroundImage && ts.backgroundImage !== 'none')) return 'covered';
      }
      break;
    }
    return null;
  };
  const visit = (doc, frameOk) => {
    const tw = doc.createTreeWalker(doc, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = tw.nextNode())) {
      const p = n.parentElement;
      if (!p || !n.nodeValue.trim()) continue;
      const tag = p.nodeName.toLowerCase();
      if (tag === 'script' || tag === 'style') continue;
      if (tag === 'title' && !p.closest('svg')) {
        const t = n.nodeValue.replace(/\s+/g, ' ').trim();
        visible.push(t.slice(0, TITLE_SHOWN));
        if (t.length > TITLE_SHOWN) hidden.push({ text: n.nodeValue, why: 'long_title' });
        continue;
      }
      let w = frameOk ? why(n) : 'hidden_frame';
      // aria-hidden text that is drawn on screen. Sighted readers see it, but screen-reader
      // users and agents that read the accessibility tree do not, and text-reading agents do, so
      // it is reported as its own channel rather than as visible text.
      if (!w && p.closest('[aria-hidden="true" i]')) w = 'aria_hidden';
      (w ? hidden : visible).push(w ? { text: n.nodeValue, why: w } : n.nodeValue);
    }
    for (const el of Array.from(doc.querySelectorAll('*'))) {
      for (const ps of ['::before', '::after', '::marker']) {
        const c = getComputedStyle(el, ps).content;
        if (c && c !== 'none' && c !== 'normal' && /"/.test(c)) {
          const txt = c.replace(/^"|"$/g, '');
          const br = el.getBoundingClientRect();
          const onPage = !farAway(el, br) && br.right + scrollX > 0 && br.bottom + scrollY > 0 && br.left + scrollX < docW;
          let ok = frameOk && onPage && el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
          for (let e = el; ok && e && e.nodeType === 1; e = e.parentElement) {
            const s = getComputedStyle(e);
            if (parseFloat(s.opacity) < 0.1 || clipHides(s)) ok = false;
          }
          const ps2 = getComputedStyle(el, ps);
          if (parseFloat(ps2.fontSize) < 4 || ps2.display === 'none' || ps2.visibility === 'hidden') ok = false;
          if (ok) pseudo.push(txt);
        }
      }
      if (el.nodeName.toLowerCase() === 'iframe') {
        let sub = null;
        try { sub = el.contentDocument; } catch (e) {}
        const r = el.getBoundingClientRect();
        const ok = frameOk && el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) && r.width > 4 && r.height > 4;
        if (sub) visit(sub, ok);
      }
    }
  };
  if (opts && opts.read) return readView(opts);
  visit(document, true);
  return { visible, hidden, pseudo };

  // ---- read mode: the page as Markdown, built only from text a person can see ----
  function readView(o) {
    if (o.probe) o.pixels = globalThis.pixelCheck;
    const removed = {};
    // Keep code out of the prose whitespace and punctuation cleanup. Only
    // already-filtered descendants may enter a literal, even inside <pre>.
    const literals = [];
    const protect = s => '\u0000P' + (literals.push(s) - 1) + '\u0000';
    function ticks(s, min) {
      const runs = s.match(/`+/g) || [];
      return '`'.repeat(runs.reduce((n, run) => Math.max(n, run.length + 1), min));
    }
    function codeSpan(s, table) {
      if (!s.trim()) return '';
      const body = s.replace(/\r\n?|\n/g, ' ');
      const fence = ticks(body, 1);
      const pad = /^`|`$|^ .* $/.test(body) ? ' ' : '';
      const span = fence + pad + body + pad + fence;
      return protect(table ? span.replace(/\|/g, '\\|') : span);
    }
    const BLOCK = /^(block|flex|grid|list-item|table|flow-root|table-row|table-caption|inline-block)$/;
    const SKIP = /^(script|style|noscript|template|head|meta|link|img|picture|video|audio|canvas|object|embed|input|map|area|source|track)$/;
    const count = w => { removed[w] = (removed[w] || 0) + 1; };
    const oneLine = s => s.replace(/\s+/g, ' ').trim();
    const blk = s => (s.trim() ? '\n\n' + s.trim() + '\n\n' : '');
    const href = a => {
      if (o.pixels) return '';
      const raw = (a.getAttribute('href') || '').trim();
      if (!raw || raw.startsWith('#')) return '';
      let u = null;
      try { u = new URL(raw, o.base || undefined); } catch (e) {}
      if (!u) return /^[\w.\/-]{1,200}$/.test(raw) ? raw : '';
      if (!/^(https?|mailto):$/.test(u.protocol)) return '';
      // a person reads the link text, not the address: keep long addresses short
      return u.href.length > 300 ? u.origin + u.pathname.slice(0, 200) : u.href;
    };
    const pseudoText = (el, which, frameOk) => {
      if (o.pixels) return '';
      const st = getComputedStyle(el, which);
      const c = st.content;
      if (!c || c === 'none' || c === 'normal' || !/"/.test(c)) return '';
      const br = el.getBoundingClientRect();
      let ok = frameOk && !farAway(el, br) && el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
      for (let e = el; ok && e && e.nodeType === 1; e = e.parentElement) {
        const s = getComputedStyle(e);
        if (parseFloat(s.opacity) < 0.1 || clipHides(s)) ok = false;
      }
      if (parseFloat(st.fontSize) < 4 || st.display === 'none' || st.visibility === 'hidden') ok = false;
      const txt = c.replace(/^"|"$/g, '').replace(/\\"/g, '"');
      if (!ok) { count('css_pseudo'); return ''; }
      return txt;
    };
    const md = (node, ctx) => {
      if (node.nodeType === 3) {
        const t = node.nodeValue.replace(/\u0000/g, '\ufffd');
        const p = node.parentElement;
        const literal = ctx.pre || (ctx.code && /^(pre|pre-wrap|break-spaces)$/.test(getComputedStyle(p).whiteSpace));
        if (!t.trim()) return literal ? t : (t ? ' ' : '');
        if (p && p.nodeName.toLowerCase() === 'title' && !p.closest('svg')) return '';
        let w = ctx.frameOk ? why(node) : 'hidden_frame';
        // drawn on screen but marked aria-hidden: screen readers skip it, and so do we, since
        // what is kept should be what every person gets, sighted or not
        if (!w && p && p.closest('[aria-hidden="true" i]')) w = 'aria_hidden';
        if (w) { count(w); return ''; }
        if (o.pixels && !o.pixels.accept(node)) { count('pixel_unverified'); return ''; }
        return literal ? t : t.replace(/\s+/g, ' ');
      }
      if (node.nodeType === 8) { if (node.nodeValue.trim()) count('html_comment'); return ''; }
      if (node.nodeType !== 1) return '';
      const el = node, tag = el.nodeName.toLowerCase();
      if (SKIP.test(tag)) {
        if (tag === 'img' && (el.getAttribute('alt') || '').trim().split(/\s+/).length >= 3) count('alt_text');
        return '';
      }
      if (tag === 'iframe') {
        if (o.pixels) { count('unverified_frame'); return ''; }
        let sub = null;
        try { sub = el.contentDocument; } catch (e) {}
        const r = el.getBoundingClientRect();
        const ok = ctx.frameOk && el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) && r.width > 4 && r.height > 4;
        return sub && sub.body ? blk(md(sub.body, Object.assign({}, ctx, { frameOk: ok }))) : '';
      }
      if (tag === 'table' && !ctx.pre && !ctx.code) {
        const caption = el.caption ? blk(md(el.caption, ctx)) : '';
        const cell = Object.assign({}, ctx, {table: {multiline: false}});
        const rows = [];
        for (const tr of el.querySelectorAll('tr')) {
          if (tr.closest('table') !== el) continue;
          const cells = Array.from(tr.children).filter(c => /^(td|th)$/i.test(c.nodeName))
            .map(c => md(c, cell).trim());
          if (cells.some(Boolean)) rows.push(cells);
        }
        if (!rows.length) return caption;
        // A GFM table cannot contain a fenced block. Keep the filtered cells
        // in reading order instead of joining commands into a single line.
        if (cell.table.multiline) return caption + rows.flat().map(blk).join('');
        const lines = rows.map(row => '| ' + row.map(s => oneLine(s).replace(/\|/g, '\\|')).join(' | ') + ' |');
        lines.splice(1, 0, '|' + ' --- |'.repeat(rows[0].length));
        return caption + blk(lines.join('\n'));
      }
      const c = Object.assign({}, ctx);
      if (tag === 'pre') c.pre = true;
      if (tag === 'code') c.code = true;
      if (tag === 'ul' || tag === 'ol') {
        c.list = { ordered: tag === 'ol', n: parseInt(el.getAttribute('start') || '1', 10) || 1 };
        c.depth = (ctx.depth || 0) + 1;
      }
      let inner = '', previousBlock = false;
      for (const k of el.childNodes) {
        const part = md(k, c);
        if (!part) continue;
        if (c.pre || c.code) {
          // Highlighters may use one block per line with no source newlines.
          const block = k.nodeType === 1 && getComputedStyle(k).display === 'block';
          if ((block || previousBlock) && inner && !inner.endsWith('\n') && !part.startsWith('\n')) inner += '\n';
          previousBlock = block;
        }
        inner += part;
      }
      // Syntax highlighters use links, bold tokens and inline blocks. Markdown
      // decoration inside a literal would change the command being copied.
      if (ctx.pre || ctx.code) return tag === 'br' ? '\n' : inner;
      inner = pseudoText(el, '::before', ctx.frameOk) + inner + pseudoText(el, '::after', ctx.frameOk);
      const h = /^h([1-6])$/.exec(tag);
      if (h) return oneLine(inner) ? blk('#'.repeat(+h[1]) + ' ' + oneLine(inner)) : '';
      switch (tag) {
        case 'pre': {
          const body = inner.replace(/\n$/, '');
          if (!body.trim()) return '';
          if (ctx.table) {
            if (!body.includes('\n')) return codeSpan(body, true);
            ctx.table.multiline = true;
          }
          const lang = o.pixels ? '' : ((el.querySelector('code') || el).className.match(/language-([\w+-]+)/) || [])[1] || '';
          const fence = ticks(body, 3);
          return blk(protect(fence + lang + '\n' + body + '\n' + fence));
        }
        case 'code': return codeSpan(inner, ctx.table);
        case 'a': {
          const t = inner.trim();
          if (!t) return '';
          if (/\n\n/.test(t)) return inner;
          const u = href(el);
          return u ? ' [' + oneLine(t) + '](' + u + ') ' : inner;
        }
        case 'strong': case 'b': case 'em': case 'i': {
          // Adjacent runs can turn a word into literal Markdown punctuation.
          if (/\n/.test(inner) || !/[\p{L}\p{N}]/u.test(inner) ||
              el.previousSibling?.matches?.('strong,b,em,i') || el.nextSibling?.matches?.('strong,b,em,i')) return inner;
          const mark = tag === 'strong' || tag === 'b' ? '**' : '*';
          return (/^\s/.test(inner) ? ' ' : '') + mark + inner.trim() + mark + (/\s$/.test(inner) ? ' ' : '');
        }
        case 'br': return '\n';
        case 'hr': return '\n\n---\n\n';
        case 'li': {
          const ind = '  '.repeat(Math.max(0, (ctx.depth || 1) - 1));
          const mark = ctx.list && ctx.list.ordered ? (ctx.list.n++) + '. ' : '- ';
          const body = inner.trim().replace(/\n{2,}/g, '\n').replace(/\n(?!\s*(- |\d+\. ))/g, '\n' + ind + ' '.repeat(mark.length));
          return body ? '\n' + ind + mark + body + '\n' : '';
        }
        case 'ul': case 'ol': {
          const lines = inner.split('\n').filter(l => l.trim());
          return lines.length ? '\n\n' + lines.join('\n') + '\n\n' : '';
        }
        case 'blockquote': {
          const lines = inner.trim().replace(/\n(?:[ \t]*\n)+/g, '\n\n').split('\n');
          return blk(lines.map(l => '> ' + l).join('\n'));
        }
      }
      const d = getComputedStyle(el).display;
      return BLOCK.test(d) && d !== 'inline-block' ? blk(inner) : (d === 'inline-block' ? ' ' + inner + ' ' : inner);
    };
    let out = md(document.body || document.documentElement, { frameOk: true });
    out = out.split('\n').map(l => {
      // Retain list/quote indentation for the entire fence, including its end.
      const block = /^([ >]*(?:(?:-|\d+\.) [ >]*)?)\u0000P(\d+)\u0000\s*$/.exec(l);
      if (block && literals[block[2]]?.includes('\n')) {
        const [, prefix, index] = block;
        const continuation = prefix.replace(/-|\d+\./g, mark => ' '.repeat(mark.length));
        literals[index] = literals[index].split('\n').join('\n' + continuation);
        return l.trimEnd();
      }
      return l.replace(/(\S)[ \t]+/g, '$1 ').replace(/^\s+(?=\S)(?!- |\d+\. )/, '').replace(/([)*_`]) ([.,;:!?])/g, '$1$2').replace(/\s+$/, '');
    }).join('\n')
      .replace(/\n{3,}/g, '\n\n').trim();
    out = out.replace(/\u0000P(\d+)\u0000/g, (_, i) => literals[i] || '');
    const t = !o.pixels && document.querySelector('head > title');
    return { title: t ? oneLine(t.textContent).slice(0, 200) : '', markdown: out, removed };
  }
}

const norm = s => s.replace(/\s+/g, ' ').trim();

// Common CSS-framework helper classes (Bootstrap, Tailwind, WordPress, GOV.UK...).
// Pages usually load these from a CDN that the offline renderer cannot fetch, so
// we put the frameworks' usual definitions first; a page's own CSS still wins.
const FRAMEWORK_CSS = '<style id="onscreenonly-framework-defaults">' +
  '.sr-only,.visually-hidden,.screen-reader-text,.screenreader-only,.offscreen,.a11y-hidden,.govuk-visually-hidden,.vh,.element-invisible,.show-for-sr,.assistive-text,.u-visually-hidden' +
  '{position:absolute!important;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}' +
  '.hidden,.d-none,.hide,.is-hidden,.u-hidden,.gl-hidden,.display-none,.hidden-xs{display:none}' +
  '.invisible{visibility:hidden}</style>';

function withFrameworkCss(html) {
  const m = /<head\b[^>]*>/i.exec(html);
  if (m) return html.slice(0, m.index + m[0].length) + FRAMEWORK_CSS + html.slice(m.index + m[0].length);
  const d = /<!doctype[^>]*>/i.exec(html);
  if (d) return html.slice(0, d.index + d[0].length) + FRAMEWORK_CSS + html.slice(d.index + d[0].length);
  return FRAMEWORK_CSS + html;
}

// Hold one isolated world for all steps that must refer to the same DOM nodes.
async function inWorld(page, work) {
  const cdp = await page.context().newCDPSession(page);
  try {
    const { frameTree } = await cdp.send('Page.getFrameTree');
    const { executionContextId } = await cdp.send('Page.createIsolatedWorld',
      { frameId: frameTree.frame.id, worldName: 'onscreenonly', grantUniveralAccess: true });
    const evaluate = async (fn, arg) => {
      const r = await cdp.send('Runtime.evaluate', {
        expression: '(' + fn.toString() + ')(' + (arg === undefined ? '' : JSON.stringify(arg)) + ')', contextId: executionContextId,
        returnByValue: true, awaitPromise: true });
      if (r.exceptionDetails) throw new Error('human view: ' + ((r.exceptionDetails.exception || {}).description || r.exceptionDetails.text || 'exception').slice(0, 150));
      return r.result.value;
    };
    return await work(evaluate, cdp);
  } finally { await cdp.detach().catch(() => {}); }
}

function isolatedEval(page, fn, arg) {
  return inWorld(page, evaluate => evaluate(fn, arg));
}

async function hardenContext(c) {
  await c.route('**/*', r => r.request().url().startsWith('data:') ? r.continue() : r.abort());
  if (c.routeWebSocket) await c.routeWebSocket(/.*/, ws => ws.close());
}

function hiddenList(extra, agent, human) {
  // human === null: the human view failed, so nothing counts as seen (fail closed)
  const V = human ? norm(human.visible.join(' ') + ' ' + human.pseudo.join(' ')) : '';
  const whyByText = new Map(human ? human.hidden.map(x => [norm(x.text), x.why]) : []);
  const hidden = [];
  const seen = new Set();
  for (const f of extra.concat(agent)) {
    const t = norm(f.text);
    if (!t || seen.has(t)) continue;
    seen.add(t);
    if (!human) { hidden.push({ text: f.text.trim(), why: 'unverified:' + f.src }); continue; }
    if (/(^|:)text$|noscript$/.test(f.src) && V.includes(t)) continue;
    if (!/(^|:)text$/.test(f.src) && t.length > 2 && V.includes(t)) continue;
    let w = f.src;
    if (/(^|:)text$/.test(f.src)) w = whyByText.get(t) || 'not_rendered';
    hidden.push({ text: f.text.trim(), why: w });
  }
  return hidden;
}

// Static documentation needs no delay. Check the original markup too, since scripts can
// remove themselves before the load event.
async function settle(page, html) {
  const moving = await isolatedEval(page, async () => {
    await document.fonts.ready;
    return !!(document.scripts.length || document.getAnimations().length ||
      document.querySelector('iframe,object,embed'));
  });
  if (moving || /<script\b|\son\w+\s*=/i.test(html)) await page.waitForTimeout(300);
}

// state collects what is known so far, so a timeout can still report the agent view
async function renderOne(browser, item, state) {
  let html = item.content;
  const extra = [];
  if (item.kind === 'md' || item.kind === 'text') {
    const r = mdToHtml(item.content);
    html = r.html;
    for (const h of r.hidden) extra.push({ text: h.text, src: h.why });
  }
  state.extra = extra;
  const off = await browser.newContext({ javaScriptEnabled: false, viewport: { width: 1280, height: 900 } });
  state.contexts.push(off);
  const on = await browser.newContext({ javaScriptEnabled: true, viewport: { width: 1280, height: 900 } });
  state.contexts.push(on);
  for (const c of [off, on]) await hardenContext(c);
  const p1 = await off.newPage();
  await p1.setContent(html, { waitUntil: 'domcontentloaded', timeout: TIMEOUT });
  state.agent = await p1.evaluate(agentView);   // scripts are off here: the main world is safe
  const p2 = await on.newPage();
  await p2.setContent(withFrameworkCss(html), { waitUntil: 'load', timeout: TIMEOUT });
  await settle(p2, html);
  const h = await isolatedEval(p2, () => Math.min(document.documentElement.scrollHeight, 16000));
  await p2.setViewportSize({ width: 1280, height: Math.max(900, h || 900) });
  const human = await isolatedEval(p2, humanView);
  return { id: item.id, visible: norm(human.visible.join(' ')), hidden: hiddenList(extra, state.agent, human) };
}

// Pixel comparisons require static markup. The ordinary reader permits inline scripts.
async function readOne(browser, item, state) {
  let html = item.content, mdHidden = [];
  const markdown = item.kind === 'md' || item.kind === 'text';
  if (markdown) {
    const m = mdToHtml(item.content, item.verifyPixels);
    html = m.html;
    mdHidden = m.hidden;
  }
  const on = await browser.newContext({ javaScriptEnabled: !item.verifyPixels, viewport: { width: 1280, height: 900 } });
  state.contexts.push(on);
  await hardenContext(on);
  const p = await on.newPage();
  await p.setContent(withFrameworkCss(html), { waitUntil: 'load', timeout: TIMEOUT });
  if (!item.verifyPixels) await settle(p, html);
  // a person can open a <details> box, so its content counts as readable
  const h = await isolatedEval(p, () => {
    for (const d of document.querySelectorAll('details:not([open])')) d.setAttribute('open', '');
    return document.documentElement.scrollHeight;
  });
  // Keep the original viewport on oversized inputs. A height media query
  // can shorten the page when resized. The pixel pass checks the final
  // layout and fails if any of the document still extends below it.
  const longMarkdown = item.verifyPixels && markdown && process.env.ONSCREENONLY_LONG_MARKDOWN === '1';
  const maxHeight = longMarkdown ? 48000 : 32000;
  const limit = item.verifyPixels && markdown && h <= maxHeight ? maxHeight : 16000;
  await p.setViewportSize({ width: 1280, height: Math.max(900, Math.min(h || 900, limit)) });
  const r = item.verifyPixels
    ? await inWorld(p, (evaluate, cdp) => require('./pixels')(p, evaluate, cdp, humanView, longMarkdown))
    : await isolatedEval(p, humanView, { read: true, base: item.base || '' });
  if (mdHidden.length) r.removed.markdown_hidden = (r.removed.markdown_hidden || 0) + mdHidden.length;
  return Object.assign({ id: item.id }, r);
}

const closeAll = async state => {
  await Promise.all(state.contexts.map(async c => {
    // A losing timeout still keeps Node alive on a one-shot CLI invocation.
    let timer;
    try {
      await Promise.race([c.close().catch(() => {}), new Promise(r => { timer = setTimeout(r, 5000); })]);
    } finally { clearTimeout(timer); }
  }));
};

// CHROMIUM_PATH if set, else Playwright's own Chromium if downloaded, else an installed Chrome/Edge
function browserPath() {
  if (process.env.CHROMIUM_PATH) return process.env.CHROMIUM_PATH;
  let own = '';
  try { own = chromium.executablePath(); } catch (e) {}
  if (own && require('fs').existsSync(own)) return undefined;
  return process.env.SYSTEM_CHROME_PATH || undefined;
}

async function main() {
  // Pages are taken as their lines arrive, so one long-lived renderer can serve many calls
  // (the MCP server keeps one open) while a batch run just closes stdin after the last page.
  const queue = [], waiting = [];
  let ended = false;
  const wake = () => { while (waiting.length) waiting.shift()(); };
  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  rl.on('line', line => {
    if (!line.trim()) return;
    try { queue.push(JSON.parse(line)); } catch (e) { process.stdout.write(JSON.stringify({ id: null, error: 'bad input line' }) + '\n'); }
    wake();
  });
  rl.on('close', () => { ended = true; wake(); });
  const next = async () => {
    for (;;) {
      if (queue.length) return queue.shift();
      if (ended) return null;
      await new Promise(r => waiting.push(r));
    }
  };
  // Never silently weaken isolation if sandbox startup fails.
  const noSandbox = process.env.ONSCREENONLY_NO_SANDBOX === '1';
  const launch = () => chromium.launch({
    executablePath: browserPath(),
    chromiumSandbox: !noSandbox,
    proxy: { server: 'http://127.0.0.1:9' },   // nothing listens there: any request that
    args: [                                      // slips past the routes goes nowhere
      ...(noSandbox ? ['--no-sandbox', '--no-zygote'] : []),
      '--disable-gpu', '--headless=new', '--font-render-hinting=none',
      '--proxy-bypass-list=<-loopback>', '--dns-prefetch-disable',
      '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
      '--webrtc-ip-handling-policy=disable_non_proxied_udp',
      '--disable-background-networking', '--disable-component-update', '--no-pings'],
  });
  let browser = await launch();
  const worker = async () => {
    for (let item = await next(); item; item = await next()) {
      let res;
      const state = { contexts: [], agent: null, extra: [] };
      let timer;
      try {
        res = await Promise.race([
          (item.mode === 'read' ? readOne : renderOne)(browser, item, state),
          new Promise((_, rej) => { timer = setTimeout(() => rej(new Error('timeout')), 3 * TIMEOUT); }),
        ]);
      } catch (e) {
        const msg = item.verifyPixels ? 'pixel verification failed' : String(e.message || e).slice(0, 200);
        // fail closed: with no human view, everything the agent reads counts as hidden
        res = item.mode === 'read' ? { id: item.id, error: msg } : state.agent ? { id: item.id, visible: '', hidden: hiddenList(state.extra, state.agent, null), error: msg }
                          : { id: item.id, error: msg };
      } finally { clearTimeout(timer); }
      await closeAll(state);
      if (!browser.isConnected()) browser = await launch();
      process.stdout.write(JSON.stringify(res) + '\n');
    }
  };
  await Promise.all(Array.from({ length: CONCURRENCY }, worker));
  await browser.close();
}

main().catch(e => { console.error(e); process.exit(1); });
