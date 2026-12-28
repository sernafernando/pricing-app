/**
 * CRM → Venta por fuera, a new sale while searching, and one open: it fits a computer and a phone in both themes, with no
 * horizontal page scroll. Real Chromium geometry, invented data. Screenshots only with `VITE_VENTA_FUERA_SHOTS_DIR`
 * (a DEV aid, never a committed baseline).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import VentaFueraPedidos from '../../pages/VentaFueraPedidos';
import api from '../../services/api';
import { INVOICES } from '../saleInvoicesFixtures';
import { APAGADO, PASANDO, PEDIDO, responder, responderPost } from '../ventaFueraPedidosFixtures';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../store/authStore', () => ({ useAuthStore: (elegir) => elegir({ user: { id: 1 } }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
// The customer window has its own visual test.
vi.mock('../../components/clientes/ClienteAltaModal', () => ({ default: () => null }));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const SHOTS_DIR = import.meta.env.VITE_VENTA_FUERA_SHOTS_DIR;

beforeEach(() => {
  localStorage.clear();
  api.get.mockImplementation(responder());
  api.post.mockImplementation(responderPost());
});

describe.each([
  { width: 1440, height: 1100, theme: 'light' },
  { width: 1440, height: 1100, theme: 'dark' },
  { width: 390, height: 2800, theme: 'light' },
  { width: 390, height: 2800, theme: 'dark' },
])('Venta por fuera at $width px, $theme', ({ width, height, theme }) => {
  const revisar = async (nombre) => {
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${nombre}-${width}-${theme}.png`, fullPage: true });
  };

  it('fits while searching and with a sale open', async () => {
    await page.viewport(width, height);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const screen = await render(
      <MemoryRouter>
        <VentaFueraPedidos />
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole('button', { name: 'Nueva venta' }));
    await userEvent.fill(screen.getByRole('searchbox', { name: 'Cliente' }), 'comercio');
    await expect.element(screen.getByText('Está inactivo')).toBeVisible();
    await revisar('buscando');

    await userEvent.fill(screen.getByRole('searchbox', { name: 'Cliente' }), '');
    await userEvent.click(screen.getByRole('button', { name: 'Volver a la lista' }));
    await userEvent.click(screen.getByRole('button', { name: /Abrir la venta 41/ }));
    await expect.element(screen.getByRole('heading', { name: 'Borrador N° 41' })).toBeVisible();
    await expect.element(screen.getByText(/^Sin IVA \$ 100,50/)).toBeVisible();
    // The chat is beside the sale on a computer and right below it on a phone.
    const chat = screen.getByRole('region', { name: 'Mensajes e historial' });
    await expect.element(chat.getByText('¿Le confirmamos el precio?')).toBeInTheDocument();
    const caja = (nombre) => screen.getByRole('region', { name: nombre }).element().getBoundingClientRect();
    const [datos, mensajes] = ['Datos de la venta', 'Mensajes e historial'].map(caja);
    const factura = caja('Factura');
    expect(mensajes.top).toBeGreaterThanOrEqual(factura.bottom);
    if (width > 1024) expect(mensajes.left).toBeGreaterThanOrEqual(datos.right);
    else expect(mensajes.top).toBeGreaterThanOrEqual(datos.bottom);
    await revisar('abierta');
    await userEvent.click(screen.getByRole('button', { name: /Fijar el precio de Mouse/ }));
    await userEvent.fill(screen.getByRole('textbox', { name: 'Total del pedido con IVA' }), '6.000');
    await userEvent.click(screen.getByRole('button', { name: 'Aplicar al pedido' }));
    await expect.element(screen.getByRole('button', { name: 'Deshacer' })).toBeVisible();
    await expect.element(screen.getByText('$ 6.000,00')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Markup %' }));
    await expect.element(screen.getByText(/El markup no cuenta/)).toBeVisible();
    await revisar('markup');
    await userEvent.click(screen.getByRole('button', { name: 'Con IVA', exact: true }));
    await userEvent.fill(screen.getByRole('textbox', { name: /Precio con IVA de Mouse/ }), '12.5');
    await expect.element(screen.getByText('Precio: por ejemplo 1.234,50')).toBeVisible();
    await vi.waitFor(() => expect(document.querySelector('dl').getAttribute('aria-busy')).toBe('false'));
    // The amounts of a line do not leave its card.
    const tarjeta = screen.getByRole('region', { name: 'Datos de la venta' }).element().getBoundingClientRect();
    for (const boton of screen.getByRole('button', { name: /^Usar / }).elements()) {
      expect(boton.getBoundingClientRect().right).toBeLessThanOrEqual(tarjeta.right);
    }
    await revisar('error');
  });

  it.each([
    ['pasando', PASANDO],
    ['apagado', APAGADO],
  ])('fits with what is not in Odoo: %s', async (nombre, aviso) => {
    const odoo = { cliente: aviso, productos: { 7001: aviso, 7002: aviso } };
    const motivos = [
      { texto: `Cliente: ${aviso.texto}`, cust_id: 501, item_id: null },
      { texto: `Mouse inalámbrico demo: ${aviso.texto}`, cust_id: null, item_id: 7002 },
    ];
    api.get.mockImplementation(
      responder({ '/odoo': odoo, '/41/documentos': { ...INVOICES.ready, puede_facturar: false, motivos } }),
    );
    api.post.mockImplementation(responderPost(PEDIDO, odoo));
    await page.viewport(width, height);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const screen = await render(
      <MemoryRouter>
        <VentaFueraPedidos />
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole('button', { name: /Abrir la venta 41/ }));
    await vi.waitFor(() => expect(screen.getByText(aviso.texto, { exact: true }).elements()).toHaveLength(3));
    await expect.element(screen.getByText(/^Sin IVA \$ 100,50/)).toBeVisible();
    await revisar(nombre);
  });
});
