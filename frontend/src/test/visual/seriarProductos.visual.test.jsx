/** Seriar productos -- the real page, real CSS, real Chromium, invented data. Set VITE_SERIAR_SHOTS_DIR to keep the
 * captures. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import SeriarProductos from '../../pages/SeriarProductos';
import api from '../../services/api';
import { purchase, purchases } from '../serialsFixtures';
import { setTheme } from './visualHelpers';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
const DIR = import.meta.env.VITE_SERIAR_SHOTS_DIR;

beforeEach(() => {
  api.get.mockImplementation(async (url) => ({
    data: url.endsWith('/tabs') ? [] : url.endsWith('/7') ? purchase() : purchases,
  }));
  api.post.mockResolvedValue({
    data: { purchase: purchase(), rejected: { serial: 'SN-1', code: 'taken', reason: 'Es de Monitor demo 24" IPS: la cargó Operador Demo el 28/12/2026 10:42' } },
  });
});

describe.each([[1440, 'light'], [1440, 'dark'], [390, 'light'], [390, 'dark']])('Seriar productos %i %s', (width, theme) => {
  const show = async (path) => {
    await page.viewport(width, 900);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    await render(<MemoryRouter initialEntries={[path]}><SeriarProductos /></MemoryRouter>);
  };
  const shoot = async (name) => {
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    await page.viewport(width, Math.max(700, Math.ceil(document.body.scrollHeight) + 8));
    if (DIR) await page.screenshot({ path: `${DIR}/${name}-${width}-${theme}.png`, fullPage: true });
  };

  it('the purchases', async () => {
    await show('/seriar-productos');
    await expect.element(page.getByText('Compra N° P-1204, Proveedor Demo SRL')).toBeVisible();
    await shoot('1-compras');
  });

  it('one purchase, with a refused scan', async () => {
    await show('/seriar-productos?compra=7');
    await userEvent.fill(page.getByLabelText('Serie o EAN'), 'SN-1');
    await userEvent.keyboard('{Enter}');
    await expect.element(page.getByText('Esa serie ya está cargada')).toBeVisible();
    await shoot('2-una-compra');
  });
});
