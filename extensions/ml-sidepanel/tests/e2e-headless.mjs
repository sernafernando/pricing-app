// End-to-end, headless, with no ML session and no real ML request: loads this extension in Chromium, serves the
// sellers fixture as /p/MLA61813247/s and a stub of the Pricing page (the useSidePanelCatalogCapture contract), opens
// panel.html on that list and checks the list reaches the Pricing tab and the panel says it was stored.
//   PLAYWRIGHT_FROM=<dir whose node_modules has playwright> node tests/e2e-headless.mjs
import { createRequire } from 'node:module';
import { readFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';

const require = createRequire(path.join(process.env.PLAYWRIGHT_FROM || process.cwd(), 'package.json'));
const { chromium } = require('playwright');
const EXT = path.resolve(new URL('..', import.meta.url).pathname);
const SELLERS_URL = 'https://www.mercadolibre.com.ar/p/MLA61813247/s';
const fixture = readFileSync(path.join(EXT, 'tests/fixtures/sellers-list.html'), 'utf8');
const pricingStub = `<!doctype html><html><body><script>
window.__captures = [];
window.__eligible = true;
addEventListener('message', (e) => {
  if (e.source !== window || e.origin !== location.origin || e.data?.type !== 'ml-catalog-capture') return;
  window.__captures.push(e.data);
  postMessage({ type: 'ml-catalog-capture-result', catalog_product_id: e.data.catalog_product_id, ok: true,
    mlas: ['MLA1000000001', 'MLA1000000002'], c2_eligible: window.__eligible }, location.origin);
});
</script></body></html>`;

const profile = mkdtempSync(path.join(tmpdir(), 'ml-panel-e2e-'));
const ctx = await chromium.launchPersistentContext(profile, {
  channel: 'chromium',
  headless: true,
  args: [`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`],
});
try {
  await ctx.route('https://www.mercadolibre.com.ar/**', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'text/html; charset=utf-8',
      body: route.request().url().startsWith(SELLERS_URL) ? fixture : '<html><body>ML stub</body></html>',
    }));
  await ctx.route('http://localhost:5173/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/html', body: pricingStub }));

  const worker = ctx.serviceWorkers()[0] || (await ctx.waitForEvent('serviceworker'));
  const extensionId = new URL(worker.url()).host;
  const pricing = await ctx.newPage();
  await pricing.goto('http://localhost:5173/');
  const panel = await ctx.newPage();
  await panel.goto(`chrome-extension://${extensionId}/panel.html`);
  await worker.evaluate((url) => chrome.storage.session.set({ url, navAt: Date.now() }), SELLERS_URL);

  await panel.waitForSelector('#notice.ok:not([hidden])', { timeout: 30000 });
  assert.match(await panel.textContent('#notice-text'), /stored in Pricing for 2 catalog listings/);
  const captures = await pricing.evaluate(() => window.__captures);
  assert.equal(captures.length, 1);
  assert.equal(captures[0].catalog_product_id, 'MLA61813247');
  assert.deepEqual(captures[0].competitors.map((c) => c.item_id), ['MLA2000000001', 'MLA1000000001', 'MLA1000000002']);
  assert.doesNotMatch(await panel.textContent('#notice-text'), /display only/);

  // Stored without ML base data to check it against: the panel says it does not decide promotions.
  await pricing.evaluate(() => { window.__eligible = false; });
  await panel.click('#notice-close');
  await worker.evaluate((url) => chrome.storage.session.set({ url, navAt: Date.now() }), SELLERS_URL);
  await panel.waitForSelector('#notice.ok:not([hidden])', { timeout: 30000 });
  assert.match(await panel.textContent('#notice-text'), /display only/);
  console.log('e2e ok');
} finally {
  await ctx.close();
  rmSync(profile, { recursive: true, force: true });
}
