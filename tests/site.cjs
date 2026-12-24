// With the renderer's Node packages installed, run
// ONSCREENONLY_CHROMIUM=$(command -v google-chrome) node tests/site.cjs
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright-core');

async function check(browser) {
  const root = path.resolve(__dirname, '..');
  const url = pathToFileURL(path.join(root, 'docs/index.html')).href;
  const page = await browser.newPage({offline: true});
  const errors = [];
  page.on('pageerror', error => errors.push(error));
  await page.goto(url + '?ref=private#sql-guide');
  const samples = await page.evaluate(() => window.ONSAMPLES);
  assert.equal(samples.length, 4);
  assert.equal(await page.locator('#sql-guide').getAttribute('aria-pressed'), 'true');
  const sql = await page.locator('#markdown').textContent();
  assert.ok(sql.includes('주문 내역') && sql.includes('SELECT `order`, total') && !sql.includes('orders_2023'));
  // Do not write to the developer's clipboard.
  const fakeClipboard = () => Object.defineProperty(navigator, 'clipboard', {
    value: {writeText: async text => { window.lastCopy = text; }},
  });
  await page.addInitScript(fakeClipboard);
  await page.evaluate(fakeClipboard);

  for (const width of [320, 390, 621, 768, 780, 851, 1024, 1440]) {
    await page.setViewportSize({width, height: 840});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.ok(await page.locator('.choices span').evaluateAll(labels =>
      labels.every(label => label.offsetHeight <= Math.ceil(parseFloat(getComputedStyle(label).lineHeight)))));
  }
  for (const sample of samples) {
    const button = page.getByRole('button', {name: sample.label});
    await button.focus();
    await page.keyboard.press('Space');
    assert.equal(await button.getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('#plain').textContent(), sample.plain);
    assert.equal(await page.locator('#markdown').textContent(), sample.markdown);
    assert.equal(await page.locator('#removed li').count(), Object.keys(sample.removed).length);
    await page.locator('#share-example').click();
    const hash = '#' + await button.getAttribute('id');
    assert.equal(new URL(page.url()).hash, hash);
    const copied = await page.evaluate(() => window.lastCopy);
    assert.equal(copied, new URL(hash.slice(1) + '.html', url).href);
    await checkShared(browser, copied, sample, url + hash, page);
    await page.getByRole('button', {name: 'View source'}).click();
    const source = page.locator('#source-text');
    assert.ok(await source.isVisible());
    assert.equal(await source.textContent(), readFileSync(path.join(root, sample.path), 'utf8'));
    assert.equal(await source.locator('*').count(), 0);
    await page.keyboard.press('Escape');
    assert.ok(await source.isHidden());
  }

  const commands = page.locator('.steps pre:visible');
  const version = require('../package.json').version;
  const cli = 'npx github:sungeuns/onscreenonly#v' + version;
  const readme = readFileSync(path.join(root, 'README.md'), 'utf8');
  const zip = 'https://github.com/sungeuns/onscreenonly/releases/download/v' + version
    + '/onscreenonly-' + version + '-portable.zip';
  assert.equal(await page.getByRole('link', {name: 'Download the portable ZIP'}).getAttribute('href'), zip);
  assert.ok(readme.includes(zip));
  assert.deepEqual(await commands.locator('code').allTextContents(), [
    cli + ' demo',
    cli + ' read --verify-pixels github:sungeuns/onscreenonly',
    cli + ' doctor',
    'node bin/onscreenonly.cjs demo',
  ]);
  for (const cmd of [cli + ' demo', cli + ' doctor', 'node bin/onscreenonly.cjs demo']) {
    assert.ok(readme.includes('\n' + cmd + '\n'));
  }
  for (const block of await commands.all()) {
    await block.getByRole('button').click();
    assert.equal(await page.evaluate(() => window.lastCopy), await block.locator('code').textContent());
  }

  // Exercise the actual clipboard strings. Never install or run web content here.
  const sha = readme.match(/github:sungeuns\/onscreenonly#([0-9a-f]{40}) demo/)[1];
  const launcher = 'npx --yes --ignore-scripts github:sungeuns/onscreenonly#' + sha;
  const clients = [
    ['claude-code', 'claude mcp add --scope local', 'claude mcp remove --scope local onscreenonly'],
    ['codex', 'codex mcp add', 'codex mcp remove onscreenonly'],
  ];
  for (const [id, add, remove] of clients) {
    await page.goto(url + '#' + id);
    await page.reload();
    await page.waitForSelector('#' + id + '[aria-current=location]');
    assert.equal(await page.locator('.clients [aria-current]').count(), 1);
    const lines = await commands.locator('code').allTextContents();
    assert.equal(lines.length, 3);
    assert.equal(lines[0], launcher + ' demo');
    assert.equal(lines[1], add + ' onscreenonly -- ' + launcher + ' mcp --verify-pixels');
    assert.ok(lines[2].includes('read_page') && lines[2].includes(
      'https://raw.githubusercontent.com/sungeuns/onscreenonly/' + sha + '/onscreenonly/release-notes.html'));
    assert.equal(await page.locator('.expected code:visible').textContent(), remove);
    for (const width of [320, 390, 621, 770, 780, 1366]) {
      await page.setViewportSize({width, height: 860});
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    for (const [i, block] of (await commands.all()).entries()) {
      assert.ok(readme.includes('\n' + lines[i] + '\n'));
      await block.getByRole('button').click();
      assert.equal(await page.evaluate(() => window.lastCopy), lines[i]);
    }
  }
  await page.locator('#claude-code').focus();
  await page.keyboard.press('Enter');
  await page.waitForSelector('#claude-code[aria-current]');
  await page.goBack();
  await page.waitForSelector('#codex[aria-current]');
  await page.evaluate(() => {
    navigator.clipboard.writeText = async () => { throw Error('clipboard disabled'); };
  });
  await commands.nth(1).getByRole('button').click();
  assert.equal(await page.evaluate(() => getSelection().toString()), await commands.nth(1).locator('code').textContent());
  await page.locator('#terminal').click();
  await page.waitForSelector('#terminal[aria-current]');
  assert.equal(await commands.first().locator('code').textContent(), cli + ' demo');
  await page.evaluate(() => {
    location.hash = 'release-notes';
  });
  await page.waitForSelector('#release-notes[aria-pressed=true]');
  await page.locator('#share-example').click();
  const manual = page.locator('#example-url');
  assert.ok(await manual.isVisible());
  assert.equal(await manual.inputValue(), new URL('release-notes.html', url).href);
  assert.equal(await manual.evaluate(el => el.selectionEnd - el.selectionStart), (await manual.inputValue()).length);
  await page.locator('#desk-lamp').click();
  assert.ok(await manual.isHidden());
  assert.deepEqual(errors, []);
  const fallback = await browser.newPage({javaScriptEnabled: false, offline: true});
  await fallback.goto(url);
  assert.ok(await fallback.locator('#fallback').isVisible());
  assert.ok(await fallback.locator('#interactive').isHidden());
  assert.deepEqual(await fallback.locator('#fallback .examples a').allTextContents(), samples.map(s => s.label));
  assert.equal(await fallback.locator('.agent pre:visible').count(), 4);
  assert.equal(await fallback.locator('.steps button').count(), 0);
}

async function checkShared(browser, copied, sample, interactive, original) {
  const page = await browser.newPage({javaScriptEnabled: false, offline: true});
  await page.goto(copied);
  const filename = path.basename(copied);
  const canonical = 'https://sungeuns.github.io/onscreenonly/' + filename;
  const meta = key => page.locator('meta[property="og:' + key + '"]').getAttribute('content');
  assert.equal(await meta('url'), canonical);
  assert.equal(await meta('title'), await page.title());
  assert.equal(await meta('description'), await page.locator('.intro').textContent());
  assert.ok((await page.title()).includes(await page.locator('h1').textContent()));
  assert.equal(await page.locator('link[rel=canonical]').getAttribute('href'), canonical);
  assert.equal(await meta('image'), canonical.replace('.html', '.png'));
  const png = readFileSync(path.resolve(__dirname, '../docs', filename.replace('.html', '.png')));
  assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [1200, 630]);
  for (const id of ['plain', 'markdown', 'removed', 'pixels']) {
    assert.equal(await page.locator('#' + id).textContent(), await original.locator('#' + id).textContent());
  }
  assert.equal(await page.locator('script, iframe, pre :not(mark)').count(), 0);
  assert.equal(await page.locator('details pre').textContent(), sample.source);
  assert.equal(await page.locator('.examples [aria-current]').textContent(), sample.label);
  assert.equal(await page.locator('.star').getAttribute('href'), 'https://github.com/sungeuns/onscreenonly');
  assert.equal(new URL(await page.locator('.actions .link').getAttribute('href'), copied).href, interactive);
  await page.locator('summary').click();
  for (const width of [320, 768, 1366]) {
    await page.setViewportSize({width, height: 860});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  }
  await page.close();
}

async function main() {
  const browser = await chromium.launch({chromiumSandbox: process.env.ONSCREENONLY_NO_SANDBOX !== "1", executablePath: process.env.ONSCREENONLY_CHROMIUM});
  try {
    await check(browser);
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
