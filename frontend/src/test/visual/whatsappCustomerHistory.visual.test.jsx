/**
 * The customer's history in the chat (owner 03/12), in real Chromium: the panel's section and the "Ver todo" window at
 * 375 and 1366, both themes; nothing wider than the screen. Invented data. Screenshots (review aid, never a committed
 * baseline):
 *
 *   VITE_WA_HISTORY_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/whatsappCustomerHistory.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import CustomerHistory from '../../components/whatsappBandeja/CustomerHistory';

const SHOTS_DIR = import.meta.env.VITE_WA_HISTORY_SHOTS_DIR;
const tag = (text, tone) => ({ text, tone });
const row = (key, day, title, amount, extra) => ({ key, day, title, amount, detail: [], tags: [], doubt: null, void: false, ...extra });
const ANSWERS = {
  fuera: {
    rows: [
      row('fuera:3', '2026-10-27', 'Factura A 0004-00018402', 362691, {
        detail: ['1 producto', 'Reemplaza a la Factura A 0003-00091744'],
        tags: [tag('Misma venta, refacturada', 'neutro')],
      }),
      row('fuera:2', '2026-11-24', 'Factura A 0004-00018734', 742180, { detail: ['5 productos'] }),
      row('fuera:1', '2026-03-12', 'Factura A 0004-00017002', 100900, { detail: ['1 producto'] }),
    ],
    count: 3,
    total: 1205771,
    purchases: 3,
    last_purchase: '2026-11-24',
  },
  ml: {
    rows: [
      row('ml:3', '2026-11-29', 'Teclado mecánico', 61300, {
        detail: ['Venta 2000000000000003', 'Unida por el mismo CUIT'],
        tags: [tag('Sin factura vinculada', 'aviso')],
      }),
      row('ml:1', '2026-11-14', 'SSD 1 TB, 2 unidades', 158900, { detail: ['Venta 2000000000000001'], tags: [tag('Entregada', 'ok')] }),
      row('nc:93150', '2026-10-27', 'Nota de crédito A 0003-00093150', -362691, {
        detail: ['Anula la Factura A 0003-00091744'],
        tags: [tag('Devolución', 'neutro')],
      }),
      row('fc:91774', '2026-10-16', 'Factura A 0003-00091744', 362691, {
        detail: ['Venta 2000000000000005', 'Notebook 14 pulgadas'],
        tags: [tag('Anulada con nota de crédito', 'peligro')],
      }),
      row('ml:2', '2026-09-30', 'Mouse inalámbrico', 24300, { detail: ['Venta 2000000000000002'], tags: [tag('Cancelada', 'peligro')], void: true }),
      row('ml:4', '2026-05-20', 'Auriculares', 38700, { doubt: 'La factura es de este cliente, pero el comprador tiene otro documento' }),
    ],
    doubtful: 1,
    count: 6,
    total: 220200,
    purchases: 2,
    last_purchase: '2026-11-29',
  },
  tn: {
    rows: [
      row('tn:4471', '2026-11-02', 'Pedido 4471', 96500, { tags: [tag('Enviado', 'ok')] }),
      row('tn:3920', '2026-06-18', 'Pedido 3920', 41200, { doubt: 'Coincide solo el teléfono' }),
    ],
    doubtful: 1,
    count: 2,
    total: 96500,
    purchases: 1,
    last_purchase: '2026-11-02',
  },
  orders: {
    rows: [row('order:1', '2026-12-01', 'N° 20931', 186400, { detail: ['2 productos'], tags: [tag('Sin facturar', 'aviso')] })],
    count: 1,
    total: 0,
    purchases: 0,
    last_purchase: null,
  },
  guarantees: {
    rows: [
      row('case:1', '2026-11-10', 'RMA-2026-0312 · Fuente 650 W', null, { tags: [tag('Abierto', 'aviso')] }),
      row('case:2', '2026-05-02', 'RMA-2026-0107 · Placa madre', null, { doubt: 'Coincide el DNI, sin número de cliente' }),
    ],
    doubtful: 1,
    count: 2,
    total: 0,
    purchases: 0,
    last_purchase: null,
  },
};

beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation((url) => Promise.resolve({ data: ANSWERS[url.split('/').at(-1)] }));
});
afterAll(() => vi.restoreAllMocks());

const fits = (selector, width) => {
  for (const el of document.querySelectorAll(selector)) expect(el.getBoundingClientRect().right).toBeLessThanOrEqual(width);
};

describe.each([
  [375, 'light'],
  [375, 'dark'],
  [1366, 'light'],
  [1366, 'dark'],
])('customer history at %i, %s theme', (width, theme) => {
  it('fits in the panel and in the window', async () => {
    await page.viewport(width, 900);
    setTheme(theme);
    const screen = await render(
      <div style={{ width: Math.min(width, 340), background: 'var(--cf-bg-surface)' }}>
        <CustomerHistory chatId={1} custId={48213} customer="Electricidad Demo SRL" sources={Object.keys(ANSWERS)} now={new Date('2026-12-03T15:00:00Z')} />
      </div>,
    );
    await expect.element(screen.getByText('$ 1.522.471')).toBeVisible();
    fits('section *', Math.min(width, 340));
    const total = screen.getByText('$ 1.522.471').element();
    expect(total.scrollWidth).toBeLessThanOrEqual(total.clientWidth);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/panel-${width}-${theme}.png` });
    await screen.getByRole('button', { name: 'Ver todo' }).click();
    await expect.element(screen.getByRole('heading', { name: 'Pueden ser de este cliente' })).toBeInTheDocument();
    fits('.modal-tesla *', width);
    if (SHOTS_DIR) {
      await page.viewport(width, 1500);
      await page.screenshot({ path: `${SHOTS_DIR}/ver-todo-${width}-${theme}.png` });
    }
  });
});
