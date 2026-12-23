// The screenshots of Pricing's install guide ("Extensión ML Side Panel" modal), taken from the real chrome://extensions
// page of Chromium in Spanish, headless. Only page content can be captured: Chrome's own toolbar (pinning) and the
// folder picker are not, so those guide steps have no picture.
//   PLAYWRIGHT_FROM=<dir whose node_modules has playwright> node tests/screenshots-guia.mjs <out dir>
import { createRequire } from 'node:module';
import { mkdtempSync, rmSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';

const require = createRequire(path.join(process.env.PLAYWRIGHT_FROM || process.cwd(), 'package.json'));
const { chromium } = require('playwright');
const EXT = path.resolve(new URL('..', import.meta.url).pathname);
const OUT = path.resolve(process.argv[2] || 'screenshots');
mkdirSync(OUT, { recursive: true });

async function launch(withExtension) {
  const profile = mkdtempSync(path.join(tmpdir(), 'ml-panel-guia-'));
  const args = ['--lang=es-419', '--accept-lang=es-419'];
  if (withExtension) args.push(`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`);
  const ctx = await chromium.launchPersistentContext(profile, {
    channel: 'chromium',
    headless: true,
    locale: 'es-419',
    viewport: { width: 960, height: 560 },
    colorScheme: 'light',
    args,
  });
  return { ctx, profile };
}

async function devMode(page, on) {
  const toggle = page.locator('extensions-manager extensions-toolbar #devMode');
  await toggle.waitFor();
  if ((await toggle.getAttribute('aria-pressed')) !== String(on)) await toggle.click();
  await page.waitForTimeout(400);
}

async function shot(page, name, clipHeight) {
  await page.screenshot({ path: path.join(OUT, `${name}.png`), clip: { x: 0, y: 0, width: 960, height: clipHeight } });
}

// 1-2. A profile without the extension: the page, then with developer mode on ("Cargar descomprimida" appears).
{
  const { ctx, profile } = await launch(false);
  const page = await ctx.newPage();
  await page.goto('chrome://extensions');
  await devMode(page, false);
  await shot(page, 'extensiones-pagina', 140);
  await devMode(page, true);
  await shot(page, 'extensiones-modo-desarrollador', 140);
  await ctx.close();
  rmSync(profile, { recursive: true, force: true });
}

// 3. The extension loaded: its card with the version and the "Actualizar" button.
{
  const { ctx, profile } = await launch(true);
  const page = await ctx.newPage();
  await page.goto('chrome://extensions');
  await devMode(page, true);
  await page.locator('extensions-item').first().waitFor();
  await shot(page, 'extensiones-cargada', 440);
  await ctx.close();
  rmSync(profile, { recursive: true, force: true });
}

console.log(`screenshots in ${OUT}`);
