/**
 * ExtensionGuiaModal (the ML Side Panel install / update guide) -- real CSS, real Chromium (extension-descarga S7).
 *
 * On a 1440 desktop, light and dark, each of the three tabs renders inside the modal without sideways overflow,
 * and the guide's screenshots fit the modal body.
 *
 *   pnpm exec vitest run --project=visual extensionGuia
 *   VITE_EXTENSION_GUIA_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual extensionGuia   (also saves screenshots)
 */
import { describe, it, expect } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import ExtensionGuiaModal from '../../components/extensionMlSidePanel/ExtensionGuiaModal';

const SHOTS_DIR = import.meta.env.VITE_EXTENSION_GUIA_SHOTS_DIR;
const TABS = [
  ['instalar', 'Instalar por primera vez'],
  ['actualizar', 'Actualizar'],
  ['problemas', 'Si algo falla'],
];
const extension = {
  instalada: '0.8.3',
  ultima: '0.8.4',
  errorVersion: null,
  estado: 'desactualizada',
  descargar: async () => {},
};
const frame = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));

describe('ExtensionGuiaModal at 1440', () => {
  for (const theme of ['light', 'dark']) {
    for (const [id, label] of TABS) {
      it(`shows the "${label}" tab without sideways overflow, ${theme}`, async () => {
        await page.viewport(1440, 900);
        setTheme(theme);
        document.body.style.background = 'var(--cf-bg-app)';
        const screen = await render(<ExtensionGuiaModal onClose={() => {}} extension={extension} />);
        await expect.element(screen.getByRole('heading', { name: 'Extensión ML Side Panel' })).toBeVisible();
        const tabButton = Array.from(document.querySelectorAll('.modal-tabs button')).find((b) => b.textContent === label);
        tabButton.click();
        await frame();

        const modal = document.querySelector('.modal-tesla');
        const body = modal.querySelector('.modal-body-tesla');
        expect(modal.getBoundingClientRect().right).toBeLessThanOrEqual(1440);
        expect(body.scrollWidth).toBeLessThanOrEqual(body.clientWidth + 1);
        for (const img of body.querySelectorAll('img')) {
          await expect.poll(() => img.complete && img.naturalWidth > 0).toBe(true);
          expect(img.getBoundingClientRect().right).toBeLessThanOrEqual(body.getBoundingClientRect().right + 1);
        }
        if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/extension-guia-${id}-${theme}-1440.png` });
      });
    }
  }
});
