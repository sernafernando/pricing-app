/** The reception in Compras of a purchase with serials, and undoing it -- real CSS, real Chromium, invented data. Set
 * VITE_SERIAR_SHOTS_DIR to keep the captures. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import TabRecepcionDeposito from '../../components/compras/TabRecepcionDeposito';
import api from '../../services/api';
import { balances, order } from '../serialsFixtures';
import { setTheme } from './visualHelpers';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
const DIR = import.meta.env.VITE_SERIAR_SHOTS_DIR;

beforeEach(() => {
  api.get.mockImplementation(async (url) => {
    if (url.endsWith('/pedidos')) return { data: { items: [order()], total: 1 } };
    return { data: url.endsWith('/saldos') ? balances() : [] };
  });
});

describe.each([[1440, 'light'], [1440, 'dark'], [390, 'light'], [390, 'dark']])('Reception with serials %i %s', (width, theme) => {
  const show = async () => {
    await page.viewport(width, 900);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    await render(<TabRecepcionDeposito onSerials={() => {}} />);
    await userEvent.click(page.getByRole('button', { name: /#P-1204/, expanded: false }));
    await expect.element(page.getByText('Mouse inalámbrico demo')).toBeVisible();
  };
  const shoot = async (name) => {
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    await page.viewport(width, Math.max(700, Math.ceil(document.body.scrollHeight) + 8));
    if (DIR) await page.screenshot({ path: `${DIR}/${name}-${width}-${theme}.png`, fullPage: true });
  };

  it('counting', async () => {
    await show();
    await userEvent.fill(page.getByLabelText('EAN de una caja'), 'MOU-DEMO-W');
    await userEvent.keyboard('{Enter}');
    await userEvent.fill(page.getByLabelText('Recibidas de Mouse inalámbrico demo'), '50');
    await userEvent.fill(page.getByLabelText('Recibidas de Memoria demo 8 GB'), '4');
    await expect.element(page.getByText('Llegaron 8 unidades sin serie')).toBeVisible();
    await shoot('6-recepcion');
  });

  it('undoing it with its serials', async () => {
    await show();
    await page.viewport(width, Math.ceil(document.body.scrollHeight) + 8); // so that nothing scrolls behind the question
    await userEvent.click(page.getByRole('button', { name: 'Deshacer el control y sacar las series' }));
    await expect.element(page.getByText('Salen 5 series de 2 productos.')).toBeVisible();
    if (DIR) await page.screenshot({ path: `${DIR}/7-deshacer-con-series-${width}-${theme}.png` });
  });
});
