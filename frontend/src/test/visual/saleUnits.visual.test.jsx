/** Scanning a sale (captures 7 to 10) -- real CSS, real Chromium, invented data. Set VITE_SERIAR_SHOTS_DIR to keep the
 * captures. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import SeriarProductos from '../../pages/SeriarProductos';
import VentaFueraPedidos from '../../pages/VentaFueraPedidos';
import api from '../../services/api';
import { INVOICES } from '../saleInvoicesFixtures';
import { SHIPMENTS } from '../saleShipmentsFixtures';
import { ANSWERS, SALE_LINES, SALE_PRODUCTS, WAITING, units } from '../saleUnitsFixtures';
import { PEDIDO, responder, responderPost } from '../ventaFueraPedidosFixtures';
import { setTheme } from './visualHelpers';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../store/authStore', () => ({ useAuthStore: (pick) => pick({ user: { id: 1 } }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../components/clientes/ClienteAltaModal', () => ({ default: () => null }));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
const DIR = import.meta.env.VITE_SERIAR_SHOTS_DIR;
const REASONS = ['Monitor demo 24" IPS: falta 1 serie de 3', 'Mouse inalámbrico demo: faltan pistolear 7 de 12', 'PC demo B: 16 GB, disco 480 GB: faltan 1 memoria y 1 disco'];

let sale;
let answer;
beforeEach(() => {
  localStorage.clear();
  const pedido = { ...PEDIDO, lineas: SALE_LINES };
  api.get.mockImplementation(async (url) => {
    if (url === '/config-operaciones/tabs') return { data: [] };
    if (url === '/sale-units') return { data: WAITING };
    if (url.endsWith('/envios')) return { data: SHIPMENTS.loaded };
    const complete = sale.done === sale.needed;
    const documentos = complete ? INVOICES.ready : { ...INVOICES.ready, puede_facturar: false, motivos: REASONS.map((texto) => ({ texto, cust_id: null })) };
    return responder({ '/41': pedido, '/productos/elegidos': SALE_PRODUCTS, units: sale, '/41/documentos': documentos })(url);
  });
  api.post.mockImplementation(async (url, body) =>
    url.startsWith('/sale-units') ? { data: { sale, answer } } : responderPost(pedido)(url, body));
});

describe.each([[1440, 'light'], [1440, 'dark'], [390, 'light'], [390, 'dark']])('Scanning a sale %i %s', (width, theme) => {
  const show = async (Page, path) => {
    await page.viewport(width, 900);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    await render(<MemoryRouter initialEntries={[path]}><Page /></MemoryRouter>);
  };
  const shoot = async (name) => {
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    await page.viewport(width, Math.max(700, Math.ceil(document.body.scrollHeight) + 8));
    if (DIR) await page.screenshot({ path: `${DIR}/${name}-${width}-${theme}.png`, fullPage: true });
  };

  it.each([
    ['7-half-way', false, ANSWERS.same],
    ['8-wrong-reading', false, ANSWERS.other],
    ['9-complete', true, null],
  ])('%s', async (name, full, said) => {
    sale = units(full);
    answer = said;
    await show(VentaFueraPedidos, '/ventas-fuera-pedidos?venta=41');
    await expect.element(page.getByRole('region', { name: 'Pistoleo' })).toBeVisible();
    if (said) {
      await userEvent.fill(page.getByLabelText('Serie o EAN'), '7790000000017');
      await userEvent.keyboard('{Enter}');
      await expect.element(page.getByText(said.title)).toBeVisible();
    } else await expect.element(page.getByText('Lista para facturar')).toBeVisible();
    await shoot(name);
  });

  it('the depot: the list, and one without prices', async () => {
    sale = units();
    answer = ANSWERS.other;
    await show(SeriarProductos, '/seriar-productos?modo=ventas');
    await expect.element(page.getByText('Venta N° 41, Comercio Demo SA')).toBeVisible();
    await shoot('10a-depot-list');
    await userEvent.click(page.getByRole('button', { name: 'Pistolear la venta 41' }));
    await expect.element(page.getByText('Faltan 10 de 20 unidades')).toBeVisible();
    await userEvent.click(page.getByRole('button', { name: 'No tiene EAN' }));
    await userEvent.selectOptions(page.getByLabelText('Producto sin EAN'), '702');
    await expect.element(page.getByRole('button', { name: 'Sumar 7 a mano' })).toBeVisible();
    await shoot('10-depot');
  });
});
