/**
 * Control Depósito with its old backlog -- the real page, real CSS, real Chromium, invented data. Checks that the
 * page never scrolls sideways with the old ones shown and some selected, and that the tag stays next to the state.
 *
 *   VITE_DEPOSITO_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/controlDepositoViejos.visual.test.jsx
 */
import { describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import ControlDeposito from '../../pages/ControlDeposito';

const FILAS = vi.hoisted(() => {
  const base = { ean: '7790000000001', producto_desc: 'Router Inventado De Prueba Doble Banda Con Nombre Largo', viejo: false };
  return [
    { ...base, id: 1, serial_number: 'SN-DEMO-0001', numero_caso: 'RMA-2026-0901', estado: 'pendiente' },
    { ...base, id: 2, serial_number: 'SN-DEMO-0002', numero_caso: 'RMA-2026-0902', estado: 'rma', pistoleado_rma_fecha: '2026-12-23T13:00:00Z' },
    { ...base, id: 3, serial_number: 'SN-DEMO-0003', numero_caso: 'RMA-2026-0101', estado: 'pendiente', viejo: true },
    { ...base, id: 4, serial_number: null, numero_caso: 'RMA-2026-0102', estado: 'pendiente', viejo: true },
  ];
});

vi.mock('../../services/api', () => ({
  default: {
    post: vi.fn(() =>
      Promise.reject({
        response: {
          data: { elegir: true, items: Array.from({ length: 14 }, (_, i) => ({ ...FILAS[2 + (i % 2)], id: 100 + i, estado: i % 2 ? 'pendiente' : 'rma', created_at: '2026-04-23T12:00:00Z' })) },
        },
      }),
    ),
    get: vi.fn((url) => {
      const ver = url.includes('ver_viejos=true');
      const items = FILAS.filter((f) => ver || !f.viejo);
      return Promise.resolve({
        data: url.includes('/stats')
          ? { pendiente: ver ? 1838 : 1, rma: 1, deposito: 0, no_baja: 0, viejos: 1837 }
          : { items, total: items.length, page: 1, page_size: 50, total_pages: 1 },
      });
    }),
  },
}));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

const SHOTS_DIR = import.meta.env.VITE_DEPOSITO_SHOTS_DIR;

describe('Control Depósito, old backlog (visual)', () => {
  for (const [name, width, height, theme] of [
    ['light', 1366, 768, 'light'],
    ['dark', 1366, 768, 'dark'],
    ['phone', 390, 844, 'light'],
  ]) {
    it(`fits with the old ones shown and selected (${name})`, async () => {
      await page.viewport(width, height);
      setTheme(theme);
      document.body.style.background = 'var(--cf-bg-app)';
      const screen = await render(<ControlDeposito />);
      await expect.element(screen.getByText('SN-DEMO-0001')).toBeVisible();
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/deposito-${name}-actuales.png` });

      await screen.getByRole('checkbox', { name: 'Ver viejos (1837)' }).click();
      await expect.element(screen.getByText('SN-DEMO-0003')).toBeVisible();
      await screen.getByRole('checkbox', { name: 'Seleccionar todos los pendientes' }).click();
      await expect.element(screen.getByRole('button', { name: 'Sacar de viejos (2)' })).toBeVisible();

      const etiqueta = screen.getByText('Viejo', { exact: true }).first().element();
      const estado = etiqueta.parentElement.firstElementChild.getBoundingClientRect();
      expect(Math.abs(etiqueta.getBoundingClientRect().top - estado.top)).toBeLessThan(6);
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/deposito-${name}-viejos.png` });

      await screen.getByPlaceholder('Escanear serie o EAN...').fill('7790000000001');
      await userEvent.keyboard('{Enter}');
      const ventana = screen.getByRole('dialog', { name: '¿Cuál es?' });
      await expect.element(ventana).toBeVisible();
      // A long list scrolls inside: the window and its Cancelar stay on screen.
      expect(ventana.element().getBoundingClientRect().bottom).toBeLessThanOrEqual(window.innerHeight);
      await expect.element(screen.getByRole('button', { name: 'Cancelar' })).toBeInViewport();
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/deposito-${name}-elegir.png` });
    });
  }
});
