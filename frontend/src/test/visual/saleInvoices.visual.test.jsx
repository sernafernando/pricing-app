/**
 * The Factura box of a sale, in each of its states: it fits a computer and a phone in both themes, with no horizontal
 * scroll. Real Chromium geometry, invented data. Screenshots only with `VITE_SALE_INVOICES_SHOTS_DIR` (a DEV aid, never
 * a committed baseline).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import VentaFueraPedidos from '../../pages/VentaFueraPedidos';
import api from '../../services/api';
import { INVOICES, LIST_INVOICE } from '../saleInvoicesFixtures';
import { COMERCIO, PEDIDO, PEDIDO_CONFIRMADO, responder, responderPost } from '../ventaFueraPedidosFixtures';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../store/authStore', () => ({ useAuthStore: (choose) => choose({ user: { id: 1 } }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../components/clientes/ClienteAltaModal', () => ({ default: () => null }));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const SHOTS_DIR = import.meta.env.VITE_SALE_INVOICES_SHOTS_DIR;
const INVOICED = { ...PEDIDO_CONFIRMADO, cliente: COMERCIO };
const SALES = {
  total: 6,
  pedidos: [
    PEDIDO,
    INVOICED,
    ...[
      [39, { estado: 'enviando' }],
      [38, { estado: 'enviando', sin_respuesta: true }],
      [37, { estado: 'rechazado' }],
      [36, { acreditada: true }],
    ].map(([id, invoice]) => ({
      ...INVOICED,
      id,
      factura: { ...LIST_INVOICE, ...(invoice.estado && { letra: null, numero: null }), ...invoice },
    })),
  ],
};

beforeEach(() => {
  localStorage.clear();
  api.post.mockImplementation(responderPost());
});

describe.each([
  { width: 1440, height: 1900, theme: 'light' },
  { width: 1440, height: 1900, theme: 'dark' },
  { width: 390, height: 3300, theme: 'light' },
  { width: 390, height: 3300, theme: 'dark' },
])('Factura at $width px, $theme', ({ width, height, theme }) => {
  const check = async (name, fullPage = true) => {
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    const box = document.querySelector('[aria-label="Factura"]');
    expect(box.scrollWidth).toBeLessThanOrEqual(box.clientWidth);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}-${width}-${theme}.png`, fullPage });
  };
  const open = async (sale, state, tall = height) => {
    await page.viewport(width, tall);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    api.get.mockImplementation(responder({ '': SALES, '/40': INVOICED, [`/${sale}/documentos`]: INVOICES[state] }));
    const screen = await render(
      <MemoryRouter>
        <VentaFueraPedidos />
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole('button', { name: new RegExp(`Abrir la venta ${sale}`) }));
    if (sale === 41) await expect.element(screen.getByText('Subtotal con IVA').first()).toBeVisible();
    if (sale === 41) await vi.waitFor(() => expect(document.querySelector('dl').getAttribute('aria-busy')).toBe('false'));
    return { screen, box: screen.getByRole('region', { name: 'Factura' }) };
  };

  it.each([
    ['1-lista-para-facturar', 41, 'ready', 'Responsable Inscripto'],
    ['2-falta-algo', 41, 'blocked', /todavía no está en Odoo/],
    ['4-enviando', 40, 'sending', /Pidiendo el CAE/],
    ['5-emitida', 40, 'issued', '76510000000001'],
    ['6-rechazada', 40, 'refused', /El CUIT del receptor no figura/],
    ['7-sin-respuesta', 40, 'noAnswer', /Lo seguimos preguntando/],
    ['8-necesita-persona', 40, 'needsPerson', /Ya le avisamos a un administrador/],
    ['11-para-resolver', 40, 'toSolve', /Hace falta que la revises/],
    ['13-cerrada-sin-emitir', 40, 'closed', /La cerró Admin Demo/],
    ['9-con-nota-de-credito', 40, 'credited', 'Nota de crédito A 00001-00000002'],
  ])('%s', async (name, sale, state, text) => {
    const { box } = await open(sale, state);
    await expect.element(box.getByText(text)).toBeVisible();
    await check(name);
  });

  it('3-confirmar and 10-pedir-nota-de-credito: the windows', async () => {
    const { screen, box } = await open(41, 'ready', width === 390 ? 844 : 900);
    await userEvent.click(box.getByRole('button', { name: 'Facturar (prueba)' }));
    await expect.element(screen.getByText('Es una prueba: no tiene validez fiscal.')).toBeVisible();
    await check('3-confirmar', false);
    await userEvent.click(screen.getByRole('button', { name: 'Cancelar' }));

    await userEvent.click(screen.getByRole('button', { name: /Abrir la venta 40/ }));
    await userEvent.click(box.getByRole('button', { name: 'Nota de crédito', exact: true }));
    await userEvent.fill(screen.getByRole('textbox', { name: 'Motivo' }), 'El cliente devolvió la mercadería');
    await check('10-pedir-nota-de-credito', false);
  });

  it('12-cerrar-sin-factura: the window', async () => {
    const { screen, box } = await open(40, 'toSolve', width === 390 ? 844 : 900);
    await userEvent.click(box.getByRole('button', { name: 'Cerrar sin factura' }));
    await userEvent.fill(screen.getByRole('textbox', { name: 'Qué encontraste' }), 'No está en ARCA: la busqué por importe y fecha.');
    await check('12-cerrar-sin-factura', false);
  });
});
