// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Verify the complete Item ID workflow using populated provider records.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('playwright');

(async () => {
  const base = process.env.DASHBOARD_URL;
  assert(['http:', 'https:'].includes(new URL(base).protocol));
  const output = process.env.ITEM_ID_EVIDENCE_DIR;
  if (output) await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({ headless: true });
  const results = [], errors = [];
  try {
    for (const route of ['/', '/legacy']) {
      for (const width of [1440, 390, 320]) {
        const context = await browser.newContext({ viewport: { width, height: 1000 } });
        const page = await context.newPage();
        page.on('pageerror', error => errors.push(error.message));
        const response = await page.request.get(new URL('/api/snapshot', base).href);
        assert(response.ok());
        const snapshot = await response.json();
        const example = 'simplify-dashboard-header-and-align-harness-settings';
        assert(snapshot.items.some(item => item.item_id === example), 'Screenshot reference is present in real project data');
        const longest = [...snapshot.items].sort((a, b) => b.item_id.length - a.item_id.length)[0].item_id;
        const ids = [...new Set([example, 'show-item-id-as-always-visible-field', longest])];
        await page.goto(new URL(route, base).href);
        const detail = page.locator('#detail');
        const field = detail.locator('.item-identity');
        async function selectContainingStatus(id) {
          if (route !== '/') return;
          // Search now stays within the selected status; use the visible tiles.
          const tiles = page.locator('#status-cards .status-card-select');
          for (const tile of await tiles.all()) {
            await tile.click();
            if (await page.locator('#items .item-row').evaluateAll((rows, target) => rows.some(row => row.dataset.itemId === target), id)) return;
          }
          assert.fail(`No visible status contains ${id}`);
        }
        async function verify(id) {
          await field.waitFor({ state: 'visible' });
          assert.equal(await field.locator('dt').innerText(), 'Item ID');
          assert.equal(await field.locator('dd').innerText(), id);
          assert.equal(await field.locator('dd').isVisible(), true);
          assert.equal(await field.evaluate(node => Boolean(node.closest('details'))), false);
          assert.equal(await detail.locator('summary').filter({ hasText: /^Item ID$/ }).count(), 0);
          const geometry = await field.evaluate(node => {
            const label = node.querySelector('dt'), value = node.querySelector('dd');
            return { labelY: label.getBoundingClientRect().y, valueY: value.getBoundingClientRect().y,
              height: value.getBoundingClientRect().height, lineHeight: parseFloat(getComputedStyle(value).lineHeight),
              overflow: node.scrollWidth > node.clientWidth || value.scrollWidth > value.clientWidth,
              pageOverflow: document.documentElement.scrollWidth > innerWidth };
          });
          assert.equal(geometry.overflow, false, 'Complete identifier fits the field');
          assert.equal(geometry.pageOverflow, false, 'Identifier does not overflow the viewport');
          assert(Math.abs(geometry.labelY - geometry.valueY) < 2, 'Label and value start on the same row');
          if (width === 1440 && id === example) assert(geometry.height <= geometry.lineHeight + 1, 'Fitting desktop value uses one line');
          if (width <= 390 && id === longest) assert(geometry.height > geometry.lineHeight, 'Long identifier wraps at narrow widths');
          return geometry;
        }
        for (const id of ids) {
          await page.locator('#search').fill(id);
          await selectContainingStatus(id);
          const row = page.locator('#items .item-row');
          assert.equal(await row.count(), 1);
          await row.click();
          const geometry = await verify(id);
          const refreshed = page.waitForResponse(response => new URL(response.url()).pathname === '/api/snapshot');
          await page.locator('#refresh').click();
          await refreshed;
          await page.waitForFunction(() => !document.querySelector('#refresh').disabled);
          await verify(id);
          results.push({ route, width, id, geometry, refresh: 'passed', population: snapshot.items.length });
          if (output && id === example) {
            await field.scrollIntoViewIfNeeded();
            await page.screenshot({ path: path.join(output, `${route === '/' ? 'react' : 'legacy'}-${width}.png`) });
          }
        }
        // A new page load and selection must not depend on disclosure state saved in memory.
        await page.reload();
        await page.locator('#search').fill(example);
        await selectContainingStatus(example);
        await page.locator('#items .item-row').click();
        await verify(example);
        await context.close();
      }
    }
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ results, errors }, null, 2));
  } finally {
    if (output) await fs.writeFile(path.join(output, 'results.json'), JSON.stringify({ results, errors }, null, 2));
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
