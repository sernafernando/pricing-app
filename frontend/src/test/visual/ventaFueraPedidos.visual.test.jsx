/**
 * CRM → Venta por fuera, empty, searching and with a sale open: it fits a computer and a phone in both themes, with no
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
import { responder } from '../ventaFueraPedidosFixtures';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
// The customer window has its own visual test.
vi.mock('../../components/clientes/ClienteAltaModal', () => ({ default: () => null }));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const SHOTS_DIR = import.meta.env.VITE_VENTA_FUERA_SHOTS_DIR;

beforeEach(() => {
  api.get.mockImplementation(responder());
});

describe.each([
  { width: 1440, height: 1100, theme: 'light' },
  { width: 1440, height: 1100, theme: 'dark' },
  { width: 390, height: 2000, theme: 'light' },
  { width: 390, height: 2000, theme: 'dark' },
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
    await userEvent.fill(screen.getByRole('searchbox', { name: 'Cliente' }), 'comercio');
    await expect.element(screen.getByText('Falta pasarlo a Odoo')).toBeVisible();
    await revisar('buscando');

    await userEvent.fill(screen.getByRole('searchbox', { name: 'Cliente' }), '');
    await userEvent.click(screen.getByRole('button', { name: /Abrir la venta 41/ }));
    await expect.element(screen.getByRole('heading', { name: 'Borrador N° 41' })).toBeVisible();
    await userEvent.fill(screen.getByRole('textbox', { name: /Precio sin IVA de Mouse/ }), '12.5');
    await expect.element(screen.getByText('Precio: por ejemplo 1.234,50')).toBeVisible();
    // The amounts of a line do not leave its card.
    const tarjeta = screen.getByRole('region', { name: 'Datos de la venta' }).element().getBoundingClientRect();
    for (const boton of screen.getByRole('button', { name: /^Usar / }).elements()) {
      expect(boton.getBoundingClientRect().right).toBeLessThanOrEqual(tarjeta.right);
    }
    await revisar('abierta');
  });
});
