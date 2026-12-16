(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const reasons = {
    far_offscreen: 'Moved off the page',
    low_contrast: 'Low contrast',
    pixel_unverified: 'Insufficient pixel change',
    alt_text: 'Image alt text',
  };

  // Show changes in Markdown, including formatting. Only the renderer supplies
  // removal counts. No part of a sample is parsed as markup or executed.
  function showPlain(plain, markdown) {
    const output = byId('plain');
    output.replaceChildren();
    const normalized = markdown.replace(/\s+/g, ' ');
    for (const block of plain.split(/(\n(?:[ \t]*\n)+)/)) {
      const text = block.trim().replace(/\s+/g, ' ');
      if (!text || normalized.includes(text)) {
        output.append(document.createTextNode(block));
      } else {
        const highlight = document.createElement('mark');
        highlight.textContent = block;
        output.append(highlight);
      }
    }
    byId('legend').hidden = !output.querySelector('mark');
  }

  const choices = [...document.querySelectorAll('.choices button')];
  const samples = window.ONSAMPLES;
  const link = byId('example-url');
  const share = byId('share-example');
  const shareLabel = share.querySelector('span');
  let resetShare;
  function select(index) {
    const {label, path, plain, markdown, source, removed, pixels} = samples[index];
    choices.forEach((button, i) => button.setAttribute('aria-pressed', i === index));
    // Share just the example ID, never query parameters from an incoming URL.
    const url = new URL(location.href);
    url.search = '';
    url.hash = choices[index].id;
    link.value = url.href;
    link.hidden = true;
    shareLabel.textContent = 'Copy example link';
    clearTimeout(resetShare);
    byId('filename').textContent = path;
    byId('source-text').textContent = source;
    showPlain(plain, markdown);
    byId('markdown').textContent = markdown;
    const list = byId('removed');
    list.replaceChildren();
    for (const [reason, count] of Object.entries(removed)) {
      const item = document.createElement('li');
      const number = document.createElement('b');
      number.textContent = count + '×';
      item.append(number, reasons[reason] || reason.replaceAll('_', ' '));
      list.append(item);
    }
    if (!list.children.length) list.textContent = 'No removals recorded';
    byId('pixels').textContent = 'Pixel check · ' + pixels.checked +
      ' text nodes tested · ' + pixels.rejected + ' rejected';
    byId('update').textContent = 'Showing both outputs for ' + label + '. ' + byId('pixels').textContent;
  }

  if (Array.isArray(samples) && samples.length === choices.length) {
    choices.forEach((button, index) => {
      button.querySelector('span').textContent = samples[index].label;
      button.addEventListener('click', () => {
        select(index);
        history.replaceState(history.state, '', '#' + button.id);
      });
    });
    share.addEventListener('click', async () => {
      const target = link.value;
      clearTimeout(resetShare);
      try {
        await navigator.clipboard.writeText(target);
        if (link.value !== target) return;
        link.hidden = true;
        shareLabel.textContent = 'Link copied';
        byId('update').textContent = 'Example link copied.';
        resetShare = setTimeout(() => { shareLabel.textContent = 'Copy example link'; }, 2400);
      } catch {
        if (link.value !== target) return;
        link.hidden = false;
        link.select();
        byId('update').textContent = 'Clipboard unavailable. Example link selected for manual copying.';
      }
    });
    const dialog = byId('source');
    byId('show-source').addEventListener('click', () => {
      dialog.showModal();
      byId('source-text').scrollTop = 0;
    });
    dialog.addEventListener('click', event => {
      if (event.target === dialog) dialog.close();
    });
    const selected = () => choices.findIndex(choice => '#' + choice.id === location.hash);
    select(Math.max(0, selected()));
    window.addEventListener('hashchange', () => {
      const index = selected();
      if (index >= 0) select(index);
    });
    byId('fallback').hidden = true;
    byId('interactive').hidden = false;
  }

  // Links work with browser history. Without JS all commands stay readable.
  const clients = byId('install').querySelector('.clients');
  const routes = [...clients.querySelectorAll('a')];
  function showSetup() {
    const active = routes.find(link => link.hash === location.hash) || routes[0];
    for (const link of routes) {
      if (link === active) link.setAttribute('aria-current', 'location');
      else link.removeAttribute('aria-current');
    }
    for (const block of document.querySelectorAll('[data-client]')) {
      block.hidden = !block.dataset.client.split(' ').includes(active.id);
    }
  }
  showSetup();
  clients.hidden = false;
  window.addEventListener('hashchange', showSetup);

  // Keep plain, selectable commands when scripts or clipboard access are off.
  for (const code of document.querySelectorAll('.steps pre code')) {
    const button = document.createElement('button');
    const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    const symbol = document.createElementNS(icon.namespaceURI, 'use');
    icon.classList.add('icon');
    icon.setAttribute('aria-hidden', 'true');
    symbol.setAttribute('href', '#copy');
    icon.append(symbol);
    button.type = 'button';
    const step = code.parentElement.previousElementSibling.querySelector('h3').textContent;
    button.setAttribute('aria-label', 'Copy text for ' + step);
    button.append(icon, 'Copy');
    let reset;
    button.addEventListener('click', async () => {
      clearTimeout(reset);
      try {
        await navigator.clipboard.writeText(code.textContent);
        button.textContent = 'Copied';
        byId('copy-status').textContent = 'Copied text for ' + step;
      } catch {
        const range = document.createRange();
        range.selectNodeContents(code);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        button.textContent = 'Selected';
        byId('copy-status').textContent = 'Clipboard unavailable. Text selected for manual copying.'
      }
      reset = setTimeout(() => {
        button.replaceChildren(icon, 'Copy');
        byId('copy-status').textContent = '';
      }, 2400);
    });
    code.parentElement.append(button);
  }
})();
