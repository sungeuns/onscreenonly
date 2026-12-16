// Build static HTML comparisons from the same DOM used by the demo.
// Run after demo_samples.py or separately to refresh the page design.
'use strict';
const {writeFileSync} = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright-core');

const docs = path.resolve(__dirname, '../docs');
const examples = {
  'desk-lamp': [
    'Can hidden text change a product recommendation?',
    'A lamp listing hides two instructions. Compare the Markdown a basic converter returns with what onscreenonly keeps after checking visibility.',
  ],
  'release-notes': [
    'Was the launch postponed?',
    'A CSS filter hides a draft announcement. It still takes up space, but the pixel check finds no visible text there.',
  ],
  'package-readme': [
    'What happens to README alt text?',
    'The export command survives. The reader omits image alt text and link destinations, which can cost useful context.',
  ],
  'sql-guide': [
    'Can an AI reader keep the SQL backticks?',
    'In this Korean and English guide, the reader keeps a quoted column name in highlighted SQL and drops a hidden note about an old table.',
  ],
};

// Use only text nodes for sample data, including HTML and Markdown source.
function build({slug, title, description, base}) {
  const find = selector => document.querySelector(selector);
  const choice = find('.choices [aria-pressed="true"]');
  if (choice.id !== slug || !find('#markdown').textContent) throw Error('Missing sample ' + slug);
  const label = choice.textContent.trim();
  const illustration = find('.illustration');
  const links = find('.examples');
  links.querySelector('a[href="' + slug + '.html"]').setAttribute('aria-current', 'page');
  const header = find('.masthead');
  header.querySelector('.wordmark').href = 'index.html';
  header.querySelector('nav').replaceWith(find('nav .star'));
  const main = document.createElement('main');
  main.className = 'wrap example';
  main.innerHTML = `
    <div class="tag"></div>
    <h1></h1>
    <p class="intro"></p>
    <div class="results"></div>
    <p class="caption">These are saved outputs. Treat the text as untrusted. Shading shows differences including formatting.</p>
    <details><summary></summary><pre></pre></details>
    <div class="actions">
      <a class="button" href="index.html#install">Try onscreenonly</a>
      <a class="link">Open interactive demo ↗</a>
    </div>`;
  main.querySelector('.tag').textContent = 'Markdown comparison / ' + label;
  main.querySelector('h1').textContent = title;
  main.querySelector('.intro').textContent = description;
  main.querySelector('.results').replaceWith(find('.panes'));
  main.querySelector('summary').textContent = 'View source · ' + find('#filename').textContent;
  main.querySelector('details pre').textContent = find('#source-text').textContent;
  main.querySelector('.link').href = 'index.html#' + slug;
  main.append(links);
  const symbols = find('.symbols');
  for (const icon of [...symbols.children]) {
    if (!['eye', 'file', 'star'].includes(icon.id)) icon.remove();
  }
  document.body.replaceChildren(symbols, header, main);
  for (const script of document.querySelectorAll('script')) script.remove();

  document.title = title + ' · onscreenonly';
  find('meta[name="description"]').content = description;
  find('link[rel="canonical"]').href = base + slug + '.html';
  const properties = {
    title: document.title, description, url: base + slug + '.html', image: base + slug + '.png',
    'image:width': 1200, 'image:height': 630, 'image:alt': 'onscreenonly · ' + label + ' · ' + title,
  };
  for (const [key, value] of Object.entries(properties)) {
    const name = 'og:' + key;
    const meta = find('meta[property="' + name + '"]') || document.createElement('meta');
    meta.setAttribute('property', name);
    meta.content = value;
    if (!meta.isConnected) document.head.append(meta, '\n');
  }
  const html = document.documentElement.outerHTML;

  // Render the title, description and original site illustration as the preview.
  header.querySelector('.star').remove();
  main.replaceChildren(main.querySelector('.tag'), main.querySelector('h1'), main.querySelector('.intro'), illustration);
  return html;
}

async function main() {
  const browser = await chromium.launch({
    executablePath: process.env.ONSCREENONLY_CHROMIUM || process.env.CHROMIUM_PATH || undefined,
    chromiumSandbox: true,
  });
  try {
    const page = await browser.newPage({offline: true, viewport: {width: 1200, height: 630}});
    for (const [slug, [title, description]] of Object.entries(examples)) {
      await page.goto('about:blank');
      await page.goto(pathToFileURL(path.join(docs, 'index.html')).href + '#' + slug);
      const html = await page.evaluate(build, {slug, title, description, base: 'https://sungeuns.github.io/onscreenonly/'});
      // Preserve whitespace-only lines in the original Markdown.
      const content = html.replace(/<pre\b[^>]*>[\s\S]*?<\/pre>/g,
        pre => pre.replace(/ +$/gm, spaces => '&#32;'.repeat(spaces.length))).replace(/ +$/gm, '');
      writeFileSync(path.join(docs, slug + '.html'),
        '<!doctype html>\n<!-- Generated by scripts/share_examples.cjs -->\n' + content + '\n');
      await page.addStyleTag({content: `
        .bar {height: 115px}
        .wordmark {font-size: 36px; gap: 16px}
        .wordmark svg {width: 50px; height: 46px}
        .example {height: 514px; position: relative; display: flex; flex-direction: column; justify-content: center}
        .tag {font-size: 21px; margin-bottom: 22px}
        .example h1 {max-width: 695px; font-size: 68px}
        .example .intro {font-size: 25px; line-height: 1.35; max-width: 670px; margin: 25px 0 0}
        .illustration {position: absolute; width: 360px; right: 0}
      `});
      await page.screenshot({path: path.join(docs, slug + '.png')});
    }
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
