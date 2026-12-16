// A second, optional check for static documents. Compare text as painted, masked,
// and restored. All DOM references stay in an isolated world. Only the blank
// analysis page receives screenshots, and nothing is persisted.
'use strict';

// Runs inside the document. Using Highlights leaves layout and DOM order intact.
async function prepare(longMarkdown) {
  const maxBoxes = longMarkdown === true ? 24000 : 20000;
  for (const animation of document.getAnimations()) animation.pause();
  await document.fonts.ready;
  scrollTo({left: 0, top: 0, behavior: 'instant'});
  const viewportOk = () => document.documentElement.scrollHeight <= innerHeight &&
    devicePixelRatio === 1 && scrollX === 0 && scrollY === 0;
  if (!viewportOk())
    throw Error('unsupported viewport');
  const sheet = new CSSStyleSheet();
  sheet.replaceSync('::highlight(oso-mask) { color:transparent!important; -webkit-text-fill-color:transparent!important; text-shadow:none!important }');
  document.adoptedStyleSheets = [sheet];
  const mask = new Highlight();
  const nodes = [], boxes = [];
  let chars = 0, area = 0;
  function geometry(node) {
    const result = [];
    const r = document.createRange();
    // Limit the span of long unspaced strings (including CJK paragraphs).
    for (const token of node.data.matchAll(/\S{1,16}/gu)) {
      r.setStart(node, token.index);
      r.setEnd(node, token.index + token[0].length);
      const parts = Array.from(r.getClientRects()).filter(b => b.width > 0 && b.height > 0);
      if (!parts.length) return null;
      for (const b of parts) {
        const left = Math.floor(b.left), top = Math.floor(b.top);
        const right = Math.ceil(b.right), bottom = Math.ceil(b.bottom);
        if (left < 0 || top < 0 || right > innerWidth || bottom > innerHeight) return null;
        result.push([left, top, right, bottom]);
        if (result.length > 20000) throw Error('too many boxes');
      }
    }
    return result;
  }
  globalThis.pixelCheck = {
    accept(node) {
      chars += node.length;
      if (chars > 200000) throw Error('too much text');
      const rects = geometry(node);
      const id = nodes.length;
      nodes.push({node, text: node.data, rects});
      if (rects) {
        for (const [l, t, r, b] of rects) {
          area += (r - l) * (b - t);
          if (boxes.length >= maxBoxes || area > 40000000) throw Error('box budget exceeded');
          boxes.push([id, l, t, r, b]);
        }
        const range = document.createRange();
        range.selectNodeContents(node);
        mask.add(range);
      }
      return false;  // first traversal only collects references
    },
    layout() { return {boxes, count: nodes.length}; },
    mask(show) {
      if (show) CSS.highlights.set('oso-mask', mask);
      else CSS.highlights.delete('oso-mask');
    },
    finish(rejected) {
      let cursor = 0;
      this.accept = node => {
        const ref = nodes[cursor];
        if (!ref || ref.node !== node || ref.text !== node.data ||
            JSON.stringify(ref.rects) !== JSON.stringify(geometry(node))) throw Error('document changed');
        return !rejected[cursor++];
      };
      this.complete = () => viewportOk() && cursor === nodes.length;
    },
  };
}

// Runs on a separate about:blank page. Decode only one tile at a time with
// Chromium's own PNG decoder. No additional native or npm dependency.
async function compare({images, width, height, boxes}) {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d', {willReadFrequently: true});
  async function decode(data) {
    const bytes = Uint8Array.fromBase64 ? Uint8Array.fromBase64(data) : Uint8Array.from(atob(data), c => c.charCodeAt(0));
    const bitmap = await createImageBitmap(new Blob([bytes], {type: 'image/png'}));
    if (bitmap.width !== width || bitmap.height !== height) throw Error('unexpected scale');
    ctx.drawImage(bitmap, 0, 0);
    bitmap.close();
    return ctx.getImageData(0, 0, width, height).data;
  }
  const a = await decode(images[0]), b = await decode(images[1]);
  const c = images.length === 2 ? a : await decode(images[2]);
  // All candidates are masked together. Ink at an overlapping location cannot
  // be attributed to either text node, so give neither node credit for it.
  const owner = new Int32Array(width * height);
  for (const [, left, top, right, bottom, id] of boxes) {
    for (let row = top; row < bottom; row++) {
      for (let j = row * width + left; j < row * width + right; j++) {
        owner[j] = !owner[j] || owner[j] === id + 1 ? id + 1 : -1;
      }
    }
  }
  return boxes.map(([index, left, top, right, bottom]) => {
    let changed = 0;
    for (let row = top; row < bottom; row++) {
      for (let i = (row * width + left) * 4, end = (row * width + right) * 4; i < end; i += 4) {
        if (owner[i / 4] < 0 || a[i] !== c[i] || a[i+1] !== c[i+1] || a[i+2] !== c[i+2]) continue;
        if (Math.abs(a[i] - b[i]) >= 24 || Math.abs(a[i+1] - b[i+1]) >= 24 ||
            Math.abs(a[i+2] - b[i+2]) >= 24) changed++;
      }
    }
    return [index, changed];
  });
}

module.exports = async function verify(page, evaluate, cdp, humanView, longMarkdown) {
  await evaluate(prepare, longMarkdown);
  const options = {read: true, probe: true};
  await evaluate(humanView, options);
  const {boxes, count} = await evaluate(() => globalThis.pixelCheck.layout());
  const rejected = Array(count).fill(true);
  const hits = Array(boxes.length).fill(0);
  const {width, height} = page.viewportSize();
  const analysis = boxes.length ? await page.context().newPage() : null;
  const tile = 1800;
  for (let y = 0; y < height; y += tile) {
    // Crop only the screenshot. The page and its layout keep their original
    // viewport. A box spanning two tiles contributes once on each side.
    const end = Math.min(y + tile, height);
    let left = width, right = 0, top = end, bottom = y;
    const local = [];
    boxes.forEach(([id, l, t, r, b], i) => {
      if (b <= y || t >= end) return;
      t = Math.max(t, y);
      b = Math.min(b, end);
      left = Math.min(left, l);
      top = Math.min(top, t);
      right = Math.max(right, r);
      bottom = Math.max(bottom, b);
      local.push([i, l, t, r, b, id]);
    });
    if (!local.length) continue;
    const clip = {x: left, y: top, width: right - left, height: bottom - top, scale: 1};
    const regions = local.map(([i, l, t, r, b, id]) =>
      [i, l - left, t - top, r - left, b - top, id]);
    // Every clip fits in the viewport. Avoid the cost of capturing beyond
    // it on long Markdown reads. Keep small PNGs on single-strip pages.
    const capture = async () => (await cdp.send('Page.captureScreenshot', {
      format: 'png', clip, captureBeyondViewport: !longMarkdown, optimizeForSpeed: height > tile,
    })).data;
    const original = await capture();
    await evaluate(() => globalThis.pixelCheck.mask(true));
    const masked = await capture();
    await evaluate(() => globalThis.pixelCheck.mask(false));
    const restored = await capture();
    const images = original === restored ? [original, masked] : [original, masked, restored];
    const changes = await analysis.evaluate(compare, {images, width: clip.width, height: clip.height, boxes: regions});
    for (const [i, n] of changes) hits[i] += n;
  }
  for (const [id] of boxes) rejected[id] = false;
  boxes.forEach(([id, l, t, r, b], i) => {
    if (hits[i] * 100 < (r - l) * (b - t)) rejected[id] = true;
  });
  await evaluate(flags => globalThis.pixelCheck.finish(flags), rejected);
  const result = await evaluate(humanView, options);
  if (!await evaluate(() => globalThis.pixelCheck.complete())) throw Error('document changed');
  result.pixels = {checked: count, rejected: rejected.filter(Boolean).length};
  // Markdown punctuation such as a divider is not evidence of readable text.
  if (result.pixels.rejected === count) result.markdown = '';
  return result;
};
