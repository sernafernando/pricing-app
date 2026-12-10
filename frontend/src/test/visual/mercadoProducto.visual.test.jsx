/**
 * The product's "Mercado" tab (handoffs/nubimetrics-plan.md PR4) in real Chromium, at the widths of its two hosts (the
 * Publicaciones ML side panel and the ABM de productos ficha card), light and dark, with the API mocked with demo data
 * shaped like Nubimetrics' answer: nothing overflows its card and numbers stay on one line.
 *
 *   VITE_MERCADO_SHOTS_DIR=/tmp/shots pnpm exec vitest run --project=visual mercadoProducto   (also saves screenshots)
 */
import { describe, it, expect, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import MercadoProducto from '../../components/mercado/MercadoProducto';
import MercadoModal from '../../components/mercado/MercadoModal';
import styles from '../../components/mercado/MercadoProducto.module.css';
import { MERCADO_HEX_S } from '../../components/mercado/mercadoFixtures';

vi.mock('../../services/api', () => ({
  nubimetricsAPI: { mercado: vi.fn(() => Promise.resolve({ data: MERCADO_HEX_S })) },
  productoMaestroAPI: { leer: vi.fn() },
  default: { get: vi.fn(), interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } } },
}));

const SHOTS_DIR = import.meta.env.VITE_MERCADO_SHOTS_DIR;

const PRODUCTO = {
  ean: '4752224009753',
  modelo: 'E60iUGS',
  nombre: 'ROUTER MIKROTIK HEX S E60IUGS',
  marca: 'MIKROTIK',
  stock: 12,
  precioLista: 139900,
};

function lineas(el) {
  const rango = document.createRange();
  rango.selectNodeContents(el);
  return new Set([...rango.getClientRects()].filter((r) => r.width > 0).map((r) => Math.round(r.top))).size;
}

describe('MercadoProducto (visual)', () => {
  for (const ancho of [560, 900]) {
    for (const theme of ['light', 'dark']) {
      for (const [caso, props] of [
        ['coincide', PRODUCTO],
        ['sin-coincidencia', { ...PRODUCTO, ean: '7790000000000', modelo: 'ZZ9' }],
      ]) {
        it(`fits a ${ancho}px card, ${theme}, ${caso}`, async () => {
          await page.viewport(1280, 900);
          setTheme(theme);
          document.body.style.background = 'var(--cf-bg-app)';
          const screen = await render(
            <div data-testid="tarjeta" style={{ width: ancho, padding: 16, background: 'var(--cf-bg-card)' }}>
              <MercadoProducto {...props} />
            </div>,
          );
          await userEvent.click(screen.getByRole('button', { name: /buscar en el mercado/i }).element());
          await expect.element(screen.getByText(/Ventana/)).toBeVisible();

          const tarjeta = screen.getByTestId('tarjeta').element();
          expect(tarjeta.scrollWidth, 'wider than its card').toBeLessThanOrEqual(tarjeta.clientWidth + 1);
          for (const caja of tarjeta.querySelectorAll('.table-container-tesla')) {
            expect(caja.scrollWidth, 'table wider than its card').toBeLessThanOrEqual(caja.clientWidth + 1);
          }
          // Composed classes carry two names ("own reused"): select by the first one.
          const clase = (nombre) => nombre.split(' ')[0];
          const celdas = tarjeta.querySelectorAll(
            `dd, td.${clase(styles.num)}, td.${clase(styles.nowrap)}, .${clase(styles.codigo)}`,
          );
          expect(celdas.length).toBeGreaterThan(3);
          for (const celda of celdas) expect(lineas(celda), celda.textContent).toBe(1);
          if (SHOTS_DIR) {
            await page.screenshot({ path: `${SHOTS_DIR}/mercado-producto-${caso}-${ancho}-${theme}.png`, element: tarjeta });
          }
        });
      }
    }
  }

  // The modal the Publicaciones ML rows and Tienda open: the same tab, inside a large modal, at a laptop's screen.
  for (const theme of ['light', 'dark']) {
    it(`the Mercado modal fits a 1280px screen, ${theme}`, async () => {
      await page.viewport(1280, 800);
      setTheme(theme);
      const screen = await render(<MercadoModal itemId={1} producto={PRODUCTO} onClose={() => {}} />);
      await userEvent.click(screen.getByRole('button', { name: /buscar en el mercado/i }).element());
      await expect.element(screen.getByText(/Ventana/)).toBeVisible();

      const modal = document.querySelector('.modal-tesla');
      expect(modal.getBoundingClientRect().right, 'modal off screen').toBeLessThanOrEqual(1280);
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(1280);
      for (const caja of modal.querySelectorAll('.table-container-tesla')) {
        expect(caja.scrollWidth, 'table wider than the modal').toBeLessThanOrEqual(caja.clientWidth + 1);
      }
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/mercado-modal-1280-${theme}.png` });
    });
  }
});
