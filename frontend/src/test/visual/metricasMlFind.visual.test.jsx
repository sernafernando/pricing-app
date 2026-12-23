/**
 * Métricas ML — buscar en la tabla: the real page, real CSS, real Chromium, fixtures shaped like the backend's.
 *
 * At 1440 in both themes: the open find bar sits on one line inside the board card, its counter reads whole, and the
 * row the find landed on is in view and painted with the find highlight (not the card's own background).
 *
 * Screenshots (a DEV aid, never a committed baseline) only when `VITE_BUSCAR_SHOTS_DIR` is set.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import MetricasML from '../../pages/MetricasML';
import api from '../../services/api';
import { BOARD_RESPONSE, BOARD_ROWS } from './metricasMlFixtures';

vi.mock('react-router-dom', async () => ({
  useSearchParams: (await import('./searchParamsMock')).useSearchParams,
  useNavigate: () => () => {},
  Link: ({ to, children, ...rest }) => (
    <a href={to} {...rest}>
      {children}
    </a>
  ),
}));

vi.mock('../../services/api', () => ({
  // The audit's table imports these from Publicaciones ML's cells; never called here.
  preciosAPI: {},
  promocionesAPI: {},
  offsetsGananciaAPI: {},
  mlItemOverridesAPI: {},
  productoBanlistAPI: {},
  productosPropiosAPI: {},
  // The stock audit's panels import it; this test denies their permission (MetricasML.auditoria.test.jsx has them).
  publicacionesMlAPI: { stockAudit: vi.fn(), items: vi.fn() },
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn((url, body) => Promise.resolve({ data: body })),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  },
  productosAPI: {
    marcas: vi.fn(() => Promise.resolve({ data: { marcas: [] } })),
    subcategorias: vi.fn(() => Promise.resolve({ data: { categorias: [] } })),
    obtenerMarcasPorPMs: vi.fn(() => Promise.resolve({ data: { marcas: [] } })),
    obtenerSubcategoriasPorPMs: vi.fn(() => Promise.resolve({ data: { subcategorias: [] } })),
  },
  authAPI: { login: vi.fn(), me: vi.fn() },
  registerAuthFailureHandler: vi.fn(),
}));

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (code) => code !== 'ml_publicaciones.ver_auditoria_stock', cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const TARGET = BOARD_ROWS[3];
const SHOTS_DIR = import.meta.env.VITE_BUSCAR_SHOTS_DIR;

beforeEach(() => {
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/ml-metricas/board/find') {
      const matches = [3, 5, 6].map((index) => ({ index, key: String(BOARD_ROWS[index].key) }));
      return Promise.resolve({ data: { total: matches.length, matches } });
    }
    if (url === '/ml-metricas/board') {
      return Promise.resolve({ data: { ...BOARD_RESPONSE, refreshed_at: new Date().toISOString() } });
    }
    if (url === '/usuarios/pms') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
});

describe.each(['light', 'dark'])('Métricas ML buscar en la tabla at 1440 (%s)', (theme) => {
  it('the bar fits on one line in the card and the found row is in view, highlighted', async () => {
    await page.viewport(1440, 900);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const screen = await render(
      <div style={{ paddingTop: 'var(--cf-topbar-height)', paddingLeft: 'var(--cf-sidebar-width-collapsed)' }}>
        <MetricasML />
      </div>,
    );
    await expect.element(screen.getByText(TARGET.title).first()).toBeVisible();

    await screen.getByRole('button', { name: /buscar en la tabla/i }).click();
    await screen.getByRole('searchbox', { name: 'Buscar en toda la tabla' }).fill('epson');
    await userEvent.keyboard('{Enter}');
    await expect.element(screen.getByText('1 de 3').first()).toBeVisible();

    const bar = document.querySelector('[role="search"]');
    const card = bar.closest('section');
    const barBox = bar.getBoundingClientRect();
    const cardBox = card.getBoundingClientRect();
    expect(barBox.height).toBeLessThan(40);
    expect(barBox.right).toBeLessThanOrEqual(cardBox.right);

    const row = await vi.waitFor(() => {
      const found = document.querySelector('tr[data-find-match]');
      if (!found) throw new Error('no marked row yet');
      return found;
    });
    expect(row).toHaveTextContent(TARGET.title);
    const rowBox = row.getBoundingClientRect();
    expect(rowBox.top).toBeGreaterThanOrEqual(0);
    expect(rowBox.bottom).toBeLessThanOrEqual(window.innerHeight);
    const cell = row.querySelector('td');
    expect(getComputedStyle(cell).backgroundImage).toContain('gradient');

    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/metricas-buscar-1440-${theme}.png`, element: card });
  });
});
