/**
 * Mercado › Por categoría (nubimetrics-plan.md PR6): the real page, real CSS, real Chromium, with the API MOCKED in
 * the shapes of handoffs/nubimetrics-categorias-contrato.md (invented figures).
 *
 * At the widths operators use, in both themes: the tabs, the category list and the ranking fit without the page
 * scrolling sideways, the ranking fits its card, and numbers, prices and percentages stay on one line.
 *
 *   VITE_MERCADO_CATEGORIAS_SHOTS_DIR=/tmp/shots pnpm exec vitest run --project=visual mercadoCategorias
 */
import { describe, it, expect, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import styles from '../../pages/Mercado.module.css';
import Mercado from '../../pages/Mercado';
import { ESTADO_PRENDIDO } from '../../components/mercado/mercadoFixtures';
import { CATEGORIAS_ROUTER, RANKING_ROUTERS } from '../../components/mercado/mercadoCategoriasFixtures';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../../services/api', () => ({
  nubimetricsAPI: {
    estado: vi.fn(() => Promise.resolve({ data: ESTADO_PRENDIDO })),
    guardarEstado: vi.fn(),
    mercado: vi.fn(),
    categorias: vi.fn(() => Promise.resolve({ data: CATEGORIAS_ROUTER })),
    ranking: vi.fn(() => Promise.resolve({ data: RANKING_ROUTERS })),
  },
  default: { get: vi.fn(), interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } } },
}));

const SHOTS_DIR = import.meta.env.VITE_MERCADO_CATEGORIAS_SHOTS_DIR;
const shot = async (name) => SHOTS_DIR && page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });

function lineas(el) {
  const rango = document.createRange();
  rango.selectNodeContents(el);
  return new Set([...rango.getClientRects()].filter((r) => r.width > 0).map((r) => Math.round(r.top))).size;
}

function cabe(width) {
  expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
  for (const caja of document.querySelectorAll('.table-container-tesla')) {
    expect(caja.scrollWidth, 'table wider than its card').toBeLessThanOrEqual(caja.clientWidth + 1);
  }
  for (const td of document.querySelectorAll(`td.${styles.num}, td.${styles.nowrap}`)) expect(lineas(td), td.textContent).toBe(1);
}

describe('Mercado › Por categoría (visual)', () => {
  for (const [width, height] of [
    [1280, 800],
    [1920, 1080],
  ]) {
    for (const theme of ['light', 'dark']) {
      it(`lays out the category list and the ranking at ${width}px, ${theme}`, async () => {
        await page.viewport(width, height);
        setTheme(theme);
        document.body.style.background = 'var(--cf-bg-app)';
        window.history.pushState({}, '', '/mercado?vista=categorias');
        try {
          const screen = await render(<Mercado />, { wrapper: MemoryRouter });
          await userEvent.fill(screen.getByRole('textbox', { name: 'Categoría', exact: true }).element(), 'router');
          await userEvent.click(screen.getByRole('button', { name: 'Buscar categoría' }).element());
          await expect.element(screen.getByRole('table', { name: 'Categorías encontradas' })).toBeVisible();
          cabe(width);
          await shot(`categorias-lista-${width}-${theme}`);

          await userEvent.click(screen.getByRole('button', { name: 'Ver Routers', exact: true }).element());
          await expect.element(screen.getByRole('table', { name: 'Ranking de Routers' })).toBeVisible();
          cabe(width);
          await shot(`categorias-ranking-${width}-${theme}`);
        } finally {
          window.history.pushState({}, '', '/');
        }
      });
    }
  }
});
