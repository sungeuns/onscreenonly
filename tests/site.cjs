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
  await page.goto(url);
  const samples = await page.evaluate(() => window.ONSAMPLES);
  assert.equal(samples.length, 3);

  for (const width of [320, 390, 768, 1024, 1440]) {
    await page.setViewportSize({width, height: 840});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  }
  for (const sample of samples) {
    const button = page.getByRole('button', {name: sample.label});
    await button.focus();
    await page.keyboard.press('Space');
    assert.equal(await button.getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('#plain').textContent(), sample.plain);
    assert.equal(await page.locator('#markdown').textContent(), sample.markdown);
    assert.equal(await page.locator('#removed li').count(), Object.keys(sample.removed).length);
    await page.getByRole('button', {name: 'View source'}).click();
    const source = page.locator('#source-text');
    assert.ok(await source.isVisible());
    assert.equal(await source.textContent(), readFileSync(path.join(root, sample.path), 'utf8'));
    assert.equal(await source.locator('*').count(), 0);
    await page.keyboard.press('Escape');
    assert.ok(await source.isHidden());
  }

  // Do not write to the developer's clipboard.
  await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', {
    value: {writeText: async text => { window.lastCopy = text; }},
  }));
  const commands = page.locator('.steps pre');
  assert.deepEqual(await commands.locator('code').allTextContents(), [
    'npx github:sungeuns/onscreenonly demo',
    'npx github:sungeuns/onscreenonly read --verify-pixels github:sungeuns/onscreenonly',
    'npx github:sungeuns/onscreenonly doctor',
  ]);
  for (const block of await commands.all()) {
    await block.getByRole('button').click();
    assert.equal(await page.evaluate(() => window.lastCopy), await block.locator('code').textContent());
  }
  assert.deepEqual(errors, []);
  const fallback = await browser.newPage({javaScriptEnabled: false, offline: true});
  await fallback.goto(url);
  assert.ok(await fallback.locator('#fallback').isVisible());
  assert.ok(await fallback.locator('#interactive').isHidden());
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
