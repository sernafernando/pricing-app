/**
 * The shipment inside a venta por fuera: its box, its window, what follows a credit note and annulling the sale. It fits
 * a computer and a phone in both themes. Real Chromium geometry, invented data. Screenshots only with
 * `VITE_SHIPMENTS_SHOTS_DIR` (a DEV aid, never a committed baseline).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import VentaFueraPedidos from '../../pages/VentaFueraPedidos';
import api from '../../services/api';
import { INVOICES } from '../saleInvoicesFixtures';
import { CHARGE, SHIPMENTS, TYPED, WAIVED, withCharges } from '../saleShipmentsFixtures';
import { PEDIDO, responder, responderPost, withShipping } from '../ventaFueraPedidosFixtures';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../store/authStore', () => ({ useAuthStore: (pick) => pick({ user: { id: 1 } }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../components/clientes/ClienteAltaModal', () => ({ default: () => null }));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const SHOTS_DIR = import.meta.env.VITE_SHIPMENTS_SHOTS_DIR;
const CONFIRMED = { ...PEDIDO, estado: 'confirmado', editable: false };
const CANCELLED = { ...PEDIDO, estado: 'anulado', editable: false };
const STATES = {
  '1-vacio': [PEDIDO, INVOICES.ready, SHIPMENTS.none],
  '3-cargado': [PEDIDO, INVOICES.ready, SHIPMENTS.loaded],
  '4-venta-anulada': [CANCELLED, INVOICES.cancelled, SHIPMENTS.cancelled],
  '5-anulada-con-envio-en-la-calle': [CANCELLED, INVOICES.cancelled, SHIPMENTS.onItsWay],
  '6-tras-la-nota-de-credito': [CONFIRMED, INVOICES.credited, SHIPMENTS.loaded],
  '10-se-cobra': [withShipping(CHARGE), { ...INVOICES.ready, total: '9969.81' }, withCharges(CHARGE)],
  '11-bonificado': [withShipping(WAIVED), { ...INVOICES.ready, total: '1469.82' }, withCharges(WAIVED)],
  '12-precio-a-mano': [withShipping(TYPED), { ...INVOICES.ready, total: '8469.81' }, withCharges(TYPED)],
  '13-dos-envios': [withShipping(CHARGE), { ...INVOICES.ready, total: '9969.81' }, withCharges(CHARGE, null)],
  '14-ventana-con-precio': [PEDIDO, INVOICES.ready, withCharges()],
  '8-cliente-cambiado': [PEDIDO, INVOICES.reopened, SHIPMENTS.otherCustomer],
};

beforeEach(() => {
  localStorage.clear();
  api.post.mockImplementation(responderPost());
});

describe.each([
  { width: 1440, theme: 'light' },
  { width: 1440, theme: 'dark' },
  { width: 390, theme: 'light' },
  { width: 390, theme: 'dark' },
])('Shipment of a sale at $width px, $theme', ({ width, theme }) => {
  const check = async (name, fullPage = true) => {
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}-${width}-${theme}.png`, fullPage });
  };
  const inside = (outer, inners) => {
    const { left, right } = outer.getBoundingClientRect();
    for (const inner of inners) {
      const at = inner.getBoundingClientRect();
      expect(at.left).toBeGreaterThanOrEqual(left);
      expect(at.right).toBeLessThanOrEqual(right);
    }
  };

  it.each(Object.keys(STATES))('%s', async (name) => {
    const [sale, documents, shipments] = STATES[name];
    const get = responder({
      '/41': sale,
      '/41/documentos': documents,
      '/41/envios': shipments,
    });
    api.get.mockImplementation((url) =>
      url.endsWith('/cordon')
        ? Promise.resolve({ data: { cordon: 'Cordón 1' } })
        : url.endsWith('/envios/precio')
          ? Promise.resolve({ data: { zone: 'Cordón 1', size: 'mediano', price: '8500.00' } })
          : get(url),
    );
    await page.viewport(width, width === 1440 ? 1700 : 3400);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const screen = await render(
      <MemoryRouter>
        <VentaFueraPedidos />
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole('button', { name: /Abrir la venta 41/ }));
    const box = screen.getByRole('region', { name: 'Envío' });
    await expect.element(box).toBeVisible();
    await expect.element(screen.getByText('¿Le confirmamos el precio?')).toBeInTheDocument();
    if (sale.editable) {
      await vi.waitFor(() => expect(document.querySelector('dl').getAttribute('aria-busy')).toBe('false'));
    }
    inside(box.element(), box.element().querySelectorAll('button, dd, p'));
    // Below the invoice and above the chat.
    const top = (label) => screen.getByRole('region', { name: label }).element().getBoundingClientRect().top;
    expect(top('Factura')).toBeLessThan(top('Envío'));
    expect(top('Envío')).toBeLessThan(top('Mensajes e historial'));
    await check(name);

    await page.viewport(width, width === 1440 ? 1000 : 1200);
    if (name.startsWith('6')) {
      await userEvent.click(screen.getByRole('button', { name: 'Anular la venta' }));
      await userEvent.fill(screen.getByRole('textbox', { name: 'Motivo' }), 'El cliente se arrepintió de la compra');
      window.scrollTo(0, 0);
      await check('7-anular-con-motivo', false);
    }
    if (name.startsWith('1-') || name.startsWith('14')) {
      await userEvent.click(box.getByRole('button', { name: 'Cargar envío' }));
      const shipment = screen.getByRole('dialog', { name: /Crear envío/ });
      await expect.element(shipment.getByText('Cordón 1', { exact: true })).toBeVisible();
      if (name.startsWith('14')) {
        await expect.element(shipment.getByLabelText('Se le cobra al cliente, con IVA')).toHaveValue('8500');
      }
      inside(shipment.element(), shipment.element().querySelectorAll('input, select, textarea, button'));
      window.scrollTo(0, 0);
      await check(name.startsWith('14') ? '14-ventana-abierta' : '2-cargando', false);
    }
    if (name.startsWith('3')) {
      await userEvent.click(box.getByRole('button', { name: 'Imprimir etiqueta' }));
      await expect.element(screen.getByRole('spinbutton', { name: /Bultos/ })).toBeVisible();
      window.scrollTo(0, 0);
      await check('9-imprimir', false);
    }
  });
});
