/**
 * Mercado (handoffs/nubimetrics-plan.md PR2) -- the real page, real CSS, real Chromium, with the API MOCKED: the
 * answers are the backend's shapes (#2522) filled with what Nubimetrics gave on 09/12 for "hex s" + MIKROTIK.
 *
 * At the widths operators use, in both themes: numbers, prices and codes never wrap, the page never scrolls
 * sideways, and "Sin datos de mercado" shows its reason. The admin panel fits on one card.
 *
 *   VITE_MERCADO_SHOTS_DIR=/tmp/shots pnpm exec vitest run --project=visual mercado   (also saves screenshots)
 */
import { describe, it, expect, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import styles from '../../pages/Mercado.module.css';
import Mercado from '../../pages/Mercado';
import { ESTADO_APAGADO, ESTADO_PRENDIDO, MERCADO_HEX_S } from '../../components/mercado/mercadoFixtures';

const estado = vi.hoisted(() => ({ actual: null, falla: false }));

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../../services/api', () => ({
  nubimetricsAPI: {
    estado: vi.fn(() => Promise.resolve({ data: estado.actual })),
    guardarEstado: vi.fn(),
    mercado: vi.fn(() =>
      estado.falla
        ? Promise.reject({
            response: {
              status: 503,
              data: {
                error: {
                  message:
                    'Nubimetrics está apagado (se apagó solo y se avisó a los administradores); las búsquedas ya hechas siguen disponibles',
                },
              },
            },
          })
        : Promise.resolve({ data: MERCADO_HEX_S }),
    ),
  },
  default: { get: vi.fn(), interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } } },
}));

const SHOTS_DIR = import.meta.env.VITE_MERCADO_SHOTS_DIR;
const shot = async (name) => SHOTS_DIR && page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });

async function abrir({ width, height, theme, panel, falla = false }) {
  await page.viewport(width, height);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  estado.actual = panel;
  estado.falla = falla;
  const screen = await render(<Mercado />, { wrapper: MemoryRouter });
  await expect.element(screen.getByText(panel.activo ? 'Prendido' : 'Apagado')).toBeVisible();
  await userEvent.fill(screen.getByLabelText('Título').element(), 'hex s');
  await userEvent.fill(screen.getByLabelText('Marca').element(), 'Mikrotik');
  await userEvent.click(screen.getByRole('button', { name: /buscar/i }).element());
  return screen;
}

/** How many lines a cell's text takes. */
function lineas(el) {
  const rango = document.createRange();
  rango.selectNodeContents(el);
  return new Set([...rango.getClientRects()].filter((r) => r.width > 0).map((r) => Math.round(r.top))).size;
}

describe('Mercado (visual)', () => {
  for (const [width, height] of [
    [1280, 800],
    [1920, 1080],
  ]) {
    for (const theme of ['light', 'dark']) {
      it(`lays out the search, the panel and both tables at ${width}px, ${theme}`, async () => {
        const screen = await abrir({ width, height, theme, panel: ESTADO_PRENDIDO });
        await expect.element(screen.getByRole('table', { name: 'Resumen por modelo' })).toBeVisible();

        expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
        // Both tables fit their card: nothing is cut on the right.
        for (const caja of document.querySelectorAll('.table-container-tesla')) {
          expect(caja.scrollWidth, 'table wider than its card').toBeLessThanOrEqual(caja.clientWidth + 1);
        }
        // Numbers, prices and codes stay on one line.
        const celdas = document.querySelectorAll(`td.${styles.num}, td.${styles.nowrap}, .${styles.codigo}`);
        expect(celdas.length).toBeGreaterThan(20);
        for (const td of celdas) expect(lineas(td), td.textContent).toBe(1);
        await shot(`mercado-${width}-${theme}`);
        const tablas = document.querySelector('section[aria-live]');
        if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/mercado-tablas-${width}-${theme}.png`, element: tablas });
      });
    }
  }

  it('says "Sin datos de mercado" with its reason when Nubimetrics is off, and shows the panel off', async () => {
    const screen = await abrir({ width: 1440, height: 900, theme: 'light', panel: ESTADO_APAGADO, falla: true });
    await expect.element(screen.getByText('Sin datos de mercado')).toBeVisible();
    await expect.element(screen.getByText(/Se apagó solo: Nubimetrics limitó/)).toBeVisible();
    await expect.element(screen.getByText('60/hour', { exact: true })).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(1440);
    await shot('mercado-sin-datos-1440-light');
  });
});
