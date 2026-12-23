// End-to-end, headless, with no ML session and no real ML request: Pricing's Alt+K (Publicaciones ML,
// usePublicacionesMLKeyboard -> utils/mlSidePanel `ml-open`) opens the side panel on the catalog sellers list. The
// panel may only open inside a user gesture: a real key press opens it, a message posted without one does not.
//   PLAYWRIGHT_FROM=<dir whose node_modules has playwright> node tests/e2e-alt-k-headless.mjs
import { createRequire } from 'node:module';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';

const require = createRequire(path.join(process.env.PLAYWRIGHT_FROM || process.cwd(), 'package.json'));
const { chromium } = require('playwright');
const EXT = path.resolve(new URL('..', import.meta.url).pathname);
const SELLERS_URL = 'https://www.mercadolibre.com.ar/p/MLA61813247/s';
// The Pricing side of the contract (utils/mlSidePanel's openInMlPanel), as the keyboard hook calls it.
const pricingStub = `<!doctype html><html><body><script>
// ?auto posts on load, with no user action at all (page.evaluate would carry one: CDP runs it as a gesture).
if (location.search === '?auto') {
  setTimeout(() => postMessage({ type: 'ml-open', url: ${JSON.stringify(SELLERS_URL)} }, location.origin), 300);
}
addEventListener('keydown', (e) => {
  if (!e.altKey || e.code !== 'KeyK') return;
  e.preventDefault();
  if (document.documentElement.dataset.mlPanel === '1') {
    postMessage({ type: 'ml-open', url: ${JSON.stringify(SELLERS_URL)} }, location.origin);
  }
});
</script></body></html>`;

const profile = mkdtempSync(path.join(tmpdir(), 'ml-panel-alt-k-'));
const ctx = await chromium.launchPersistentContext(profile, {
  channel: 'chromium',
  headless: true,
  args: [`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`],
});
try {
  await ctx.route('https://www.mercadolibre.com.ar/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/html', body: '<html><body>ML stub</body></html>' }));
  await ctx.route('http://localhost:5173/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/html', body: pricingStub }));

  const worker = ctx.serviceWorkers()[0] || (await ctx.waitForEvent('serviceworker'));
  const panels = () => worker.evaluate(() => chrome.runtime.getContexts({ contextTypes: ['SIDE_PANEL'] }).then((c) => c.length));
  // Without a user gesture Chromium refuses sidePanel.open (the message still reaches the background).
  const auto = await ctx.newPage();
  await auto.goto('http://localhost:5173/?auto');
  await auto.waitForTimeout(1500);
  assert.equal((await worker.evaluate(() => chrome.storage.session.get('url'))).url, SELLERS_URL, 'message relayed');
  assert.equal(await panels(), 0, 'no gesture, no panel');
  await auto.close();

  const pricing = await ctx.newPage();
  await pricing.goto('http://localhost:5173/');
  await pricing.waitForFunction(() => document.documentElement.dataset.mlPanel === '1');

  await worker.evaluate(() => chrome.storage.session.clear());
  await pricing.bringToFront();
  await pricing.keyboard.press('Alt+KeyK');
  await pricing.waitForTimeout(1500);
  assert.equal(await panels(), 1, 'Alt+K opened the side panel');
  const state = await worker.evaluate(() => chrome.storage.session.get(['url', 'navAt']));
  assert.equal(state.url, SELLERS_URL);
  assert.ok(state.navAt, 'navAt set: the panel reloads even when it already holds this URL');

  // The panel frame lands on the sellers list.
  const panelPage = ctx.pages().find((p) => p.url().endsWith('/panel.html'));
  if (panelPage) {
    await panelPage.waitForFunction((url) => document.getElementById('ml').src === url, SELLERS_URL);
  }
  console.log(`ok: Alt+K opened the side panel on ${SELLERS_URL}${panelPage ? ' (frame checked)' : ''}`);
} finally {
  await ctx.close();
  rmSync(profile, { recursive: true, force: true });
}
