/**
 * The list of the sales loaded in Pricing, with a sale in each state: it fits a computer and a phone in both themes,
 * with no horizontal page scroll. Real Chromium geometry, invented data. Screenshots only with
 * `VITE_SALES_LIST_SHOTS_DIR` (a DEV aid, never a committed baseline).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import VentaFueraPedidos from '../../pages/VentaFueraPedidos';
import api from '../../services/api';
import { INVOICES, LIST_INVOICE } from '../saleInvoicesFixtures';
import { SHIPMENTS } from '../saleShipmentsFixtures';
import { PEDIDO, responder, responderPost, row, salesPage } from '../ventaFueraPedidosFixtures';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../store/authStore', () => ({ useAuthStore: (pick) => pick({ user: { id: 1 } }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../components/clientes/ClienteAltaModal', () => ({ default: () => null }));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const DIR = import.meta.env.VITE_SALES_LIST_SHOTS_DIR;

const invoice = (number, letra = 'A') => ({
  ...LIST_INVOICE,
  letra,
  numero: `00001-${String(number).padStart(8, '0')}`,
});
const shipment = (status, flag = null, count = 1) => ({ status, flag, count });
const sale = (id, day, nombre, documento, seller, total, state, factura = null, sent = null) =>
  row(
    {
      ...PEDIDO,
      id,
      creado_el: `2026-12-${day}T12:00:00-03:00`,
      cliente: { ...PEDIDO.cliente, nombre, documento_tipo: documento.length > 9 ? 'CUIT' : 'DNI', documento },
      vendedor: { sm_id: 11, nombre: seller },
      total,
      factura,
    },
    state,
    sent,
  );
const READY = shipment('ready_to_ship');
const LONG = 'Distribuidora Ejemplo de Nombre Bastante Largo SRL';
const SALES = [
  sale(58, 28, 'Comercio Demo SA', '30000000007', 'Ana Demo', '1469820.00', 'draft'),
  sale(57, 28, 'Librería Inventada SRL', '30000000015', 'Beto Demo', '384500.50', 'draft', null, READY),
  sale(56, 28, LONG, '30000000023', 'Ana Demo', '12750300.00', 'sending', null, shipment('ready_to_ship', null, 2)),
  sale(55, 27, 'Persona de Ejemplo', '00000001', 'Carla Demo', '96400.00', 'invoiced', invoice(31, 'B')),
  sale(54, 27, 'Estudio Ficticio SA', '30000000031', 'Beto Demo', '742100.00', 'refused'),
  sale(53, 26, 'Comercio Demo SA', '30000000007', 'Ana Demo', '2210000.00', 'credited', null, READY),
  sale(52, 26, 'Taller Imaginario', '20000000049', 'Carla Demo', '158900.00', 'invoiced', invoice(18), shipment('shipped')),
  sale(51, 24, 'Kiosco de Muestra', '27000000057', 'Beto Demo', '64250.00', 'cancelled', null, shipment('ready_to_ship', 'envio_cancelado')),
  sale(50, 24, 'Colegio de Prueba', '30000000065', 'Ana Demo', '5480000.00', 'invoiced', invoice(17), shipment('delivered')),
  sale(49, 23, 'Oficina Modelo SRL', '30000000073', 'Carla Demo', '913700.00', 'review', null, READY),
  sale(48, 23, 'Persona de Ejemplo', '00000001', 'Beto Demo', '45990.00', 'unanswered'),
  sale(47, 22, 'Estudio Ficticio SA', '30000000031', 'Ana Demo', '327800.00', 'closed'),
];
const withoutShipment = SALES.filter((s) => !s.shipment);

/** The list as the API filters it, by what these captures use. */
const list = ({ state, no_shipment: noShipment }) => {
  const some = noShipment ? withoutShipment : SALES;
  const shown = state ? some.filter((s) => s.state === state) : some;
  return { ...salesPage(some), total: shown.length, pedidos: shown };
};

beforeEach(() => {
  localStorage.clear();
  api.post.mockImplementation(responderPost());
  api.get.mockImplementation((url, options) => responder({ '': list(options?.params ?? {}) })(url));
});

describe.each([
  { width: 1440, theme: 'light' },
  { width: 1440, theme: 'dark' },
  { width: 390, theme: 'light' },
  { width: 390, theme: 'dark' },
])('The list of sales at $width px, $theme', ({ width, theme }) => {
  const start = async (height, path = '/') => {
    await page.viewport(width, height);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    return render(
      <MemoryRouter initialEntries={[path]}>
        <VentaFueraPedidos />
      </MemoryRouter>,
    );
  };
  const check = async (name) => {
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    if (DIR) await page.screenshot({ path: `${DIR}/${name}-${width}-${theme}.png` });
  };

  it('with sales, and with filters', async () => {
    const screen = await start(width === 1440 ? 1240 : 2050);
    await expect.element(screen.getByText('Oficina Modelo SRL')).toBeVisible();
    const box = screen.getByRole('region', { name: 'Ventas' }).element();
    expect(box.scrollWidth).toBeLessThanOrEqual(box.clientWidth);
    await check('1-lista');
    await userEvent.click(screen.getByRole('button', { name: /^Borradores/ }));
    await userEvent.click(screen.getByRole('switch', { name: 'Sin envío' }));
    await expect.element(screen.getByText('Librería Inventada SRL')).not.toBeInTheDocument();
    await page.viewport(width, 700);
    await check('2-borradores-sin-envio');
    if (width === 390) {
      await userEvent.click(screen.getByRole('button', { name: /^Filtros/ }));
      await expect.element(screen.getByRole('dialog')).toBeVisible();
      if (DIR) await new Promise((resolve) => setTimeout(resolve, 400)); // the panel slides in
      await check('3-filtros');
    }
  });

  it('with none', async () => {
    api.get.mockImplementation(responder({ '': salesPage([]) }));
    const screen = await start(600);
    await expect.element(screen.getByText(/Todavía no hay ventas cargadas/)).toBeVisible();
    await check('4-sin-ventas');
  });

  it('with one open, and the way back', async () => {
    api.get.mockImplementation(responder({ '/41/documentos': INVOICES.ready, '/41/envios': SHIPMENTS.loaded }));
    const screen = await start(width === 1440 ? 1250 : 3300, '/?venta=41');
    await expect.element(screen.getByRole('region', { name: 'Envío' })).toBeVisible();
    await expect.element(screen.getByRole('button', { name: 'Volver a la lista' })).toBeVisible();
    await expect.element(screen.getByText('¿Le confirmamos el precio?')).toBeInTheDocument();
    await vi.waitFor(() => expect(document.querySelector('dl').getAttribute('aria-busy')).toBe('false'));
    await check('5-venta-abierta');
  });
});
