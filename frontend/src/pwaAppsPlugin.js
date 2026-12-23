import { createHash } from 'node:crypto';
import { PWA_APPS, marcarApp } from './pwaApps.js';

const MARCA = '<!-- pwa-apps -->';

/**
 * Runs `marcarApp` while the page is still being parsed, so /fichaje names its own manifest from the first load (every
 * route is served the same index.html). A file of its own and not an inline script because the planned CSP
 * (docs/csp-rollout.md) allows no inline scripts, and hashed because nginx caches .js for a year.
 */
export function pwaAppsPlugin() {
  const source = `(${marcarApp.toString()})(document, location.pathname, ${JSON.stringify(PWA_APPS)});`;
  const fileName = `assets/pwaApps-${createHash('sha256').update(source).digest('hex').slice(0, 8)}.js`;
  let build = false;
  return {
    name: 'pwa-apps',
    configResolved({ command }) {
      build = command === 'build';
    },
    generateBundle() {
      this.emitFile({ type: 'asset', fileName, source });
    },
    transformIndexHtml: {
      order: 'post',
      handler(html) {
        if (!html.includes(MARCA)) {
          // The dev server also transforms pages that are not ours (Vitest's browser tester); a build has only index.html.
          if (build) throw new Error(`index.html has no ${MARCA} marker`);
          return html;
        }
        return html.replace(MARCA, () => (build ? `<script src="/${fileName}"></script>` : `<script>${source}</script>`));
      },
    },
  };
}
