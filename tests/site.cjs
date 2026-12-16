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
    assert.equal(await page.evaluate(() => window.lastCopy), url + hash);
    await page.getByRole('button', {name: 'View source'}).click();
    const source = page.locator('#source-text');
    assert.ok(await source.isVisible());
    assert.equal(await source.textContent(), readFileSync(path.join(root, sample.path), 'utf8'));
    assert.equal(await source.locator('*').count(), 0);
    await page.keyboard.press('Escape');
    assert.ok(await source.isHidden());
  }

  const commands = page.locator('.steps pre:visible');
  assert.deepEqual(await commands.locator('code').allTextContents(), [
    'npx github:sungeuns/onscreenonly demo',
    'npx github:sungeuns/onscreenonly read --verify-pixels github:sungeuns/onscreenonly',
    'npx github:sungeuns/onscreenonly doctor',
  ]);
  for (const block of await commands.all()) {
    await block.getByRole('button').click();
    assert.equal(await page.evaluate(() => window.lastCopy), await block.locator('code').textContent());
  }

  // Exercise the actual clipboard strings. Never install or run web content here.
  const readme = readFileSync(path.join(root, 'README.md'), 'utf8');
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
  assert.equal(await commands.first().locator('code').textContent(), 'npx github:sungeuns/onscreenonly demo');
  await page.evaluate(() => {
    location.hash = 'release-notes';
  });
  await page.waitForSelector('#release-notes[aria-pressed=true]');
  await page.locator('#share-example').click();
  const manual = page.locator('#example-url');
  assert.ok(await manual.isVisible());
  assert.equal(await manual.inputValue(), url + '#release-notes');
  assert.equal(await manual.evaluate(el => el.selectionEnd - el.selectionStart), (await manual.inputValue()).length);
  await page.locator('#desk-lamp').click();
  assert.ok(await manual.isHidden());
  assert.deepEqual(errors, []);
  const fallback = await browser.newPage({javaScriptEnabled: false, offline: true});
  await fallback.goto(url);
  assert.ok(await fallback.locator('#fallback').isVisible());
  assert.ok(await fallback.locator('#interactive').isHidden());
  assert.equal(await fallback.locator('.agent pre:visible').count(), 4);
  assert.equal(await fallback.locator('.steps button').count(), 0);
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
