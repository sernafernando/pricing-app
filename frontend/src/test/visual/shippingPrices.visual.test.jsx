/** Config Operaciones → Precios Envío fits a computer and a phone in both themes. Real Chromium geometry, invented
 * prices. Screenshots only with `VITE_SHIPPING_PRICES_SHOTS_DIR` (a DEV aid, never a committed baseline). */
import { describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import ConfigOperaciones from '../../pages/ConfigOperaciones';
import api from '../../services/api';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const SHOTS_DIR = import.meta.env.VITE_SHIPPING_PRICES_SHOTS_DIR;
const cell = (price) => ({ price, valid_from: '2026-12-28', next_price: null, next_from: null });
const zone = (name, [small, medium, large], costs) => ({
  zone: name,
  prices: { chico: cell(small), mediano: cell(medium), grande: cell(large) },
  cost_min: costs[0],
  cost_max: costs[1],
});
const ZONES = [
  zone('CABA', ['4500.00', '6500.00', '11000.00'], ['2900.00', '3400.00']),
  zone('Cordón 1', ['5500.00', '8500.00', '14000.00'], ['3500.00', '4600.00']),
  zone('Cordón 2', ['7000.00', '10500.00', '17500.00'], ['4800.00', '6200.00']),
  zone('Cordón 3', ['9000.00', '13500.00', '22000.00'], ['6900.00', '8300.00']),
];

describe.each([
  { width: 1440, theme: 'light' },
  { width: 1440, theme: 'dark' },
  { width: 390, theme: 'light' },
  { width: 390, theme: 'dark' },
])('Shipping prices at $width px, $theme', ({ width, theme }) => {
  it('shows the table with a price being changed', async () => {
    api.get.mockImplementation((url) =>
      Promise.resolve({ data: url.endsWith('/precios-envio') ? { zones: ZONES } : [] }),
    );
    await page.viewport(width, width === 1440 ? 800 : 1400);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const screen = await render(
      <MemoryRouter>
        <ConfigOperaciones />
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole('button', { name: 'Precios Envío' }));
    const price = screen.getByRole('spinbutton', { name: 'Cordón 1, mediano' });
    await userEvent.fill(price, '8900');
    await expect.element(screen.getByRole('button', { name: 'Guardar todo' })).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/15-tabla-de-precios-${width}-${theme}.png`, fullPage: true });
  });
});
