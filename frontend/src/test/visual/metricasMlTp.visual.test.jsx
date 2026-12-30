/**
 * Métricas ML "Costos TP" toggle — the board with the TP costs on, in real Chromium, light and dark, at the
 * 1366 width operators use: the Total TP card joins the KPI row, the Total TP column sits next to Total Gauss,
 * and an unknown Total TP reads as an "incompleto" dash. Nothing wraps or pokes out of the page. Screenshots
 * only when `VITE_METRICAS_SHOTS_DIR` is set (a DEV aid, never a committed baseline).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import MetricasML from '../../pages/MetricasML';
import api from '../../services/api';
import { BOARD_RESPONSE } from './metricasMlFixtures';
import { withTp } from '../../components/metricasMl/tpFixtures';

vi.mock('react-router-dom', async () => ({
  // The page keeps its filters in the URL (U1): an in-memory query, empty at the start.
  useSearchParams: (await import('./searchParamsMock')).useSearchParams,
  // The board renders the PDF upload modal, which navigates to the upload history.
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
  default: { get: vi.fn(), post: vi.fn(), interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } } },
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

const SHOTS_DIR = import.meta.env.VITE_METRICAS_SHOTS_DIR;

beforeEach(() => {
  api.get.mockReset();
  api.get.mockImplementation((url, config) => {
    if (url === '/ml-metricas/board') return Promise.resolve({ data: config?.params?.costos_tp ? withTp() : BOARD_RESPONSE });
    return Promise.resolve({ data: {} });
  });
});

const shot = async (name) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
  // The table scrolls inside its card: bring Total Gauss and Total TP into view for the second shot.
  const scroller = document.querySelector('[data-table-scroll]');
  const gauss = scroller.querySelector('th[data-col-id="total_gauss"], td[data-col-id="total_gauss"]');
  scroller.scrollLeft = gauss.offsetLeft - 520;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}-tabla.png`, element: scroller });
};

const wrappedMoney = () =>
  [...document.querySelectorAll('[data-money]')]
    .filter((el) => el.getClientRects().length > 1 || el.scrollWidth > el.clientWidth + 1)
    .map((el) => el.textContent.trim());

/** How many cards each row of the strip has. */
const rowSizes = (kpis) =>
  Object.values(Object.groupBy([...kpis.children], (card) => Math.round(card.getBoundingClientRect().top))).map((row) => row.length);

const renderPage = async (theme) => {
  await page.viewport(1366, 900);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  const screen = await render(
    <div data-shell style={{ paddingTop: 'var(--cf-topbar-height)', paddingLeft: 'var(--cf-sidebar-width-collapsed)' }}>
      <MetricasML />
    </div>,
  );
  await expect.element(screen.getByText(/Impresora Multifunción Epson EcoTank/).first()).toBeVisible();
  return screen;
};

describe.each(['light', 'dark'])('Métricas ML Costos TP (%s)', (theme) => {
  it('off: no Total TP card or column', async () => {
    const screen = await renderPage(theme);
    await expect.element(screen.getByRole('switch', { name: 'Costos TP' })).toBeVisible();
    expect(document.body.textContent).not.toContain('Total TP');
  });

  it('on: the Total TP card and column read whole, the eight KPI cards go in two rows of four', async () => {
    const screen = await renderPage(theme);
    await userEvent.click(screen.getByRole('switch', { name: 'Costos TP' }));
    await expect.element(screen.getByRole('columnheader', { name: 'Total TP' })).toBeVisible();
    await expect.element(screen.getByText('$ 3.125.400,50')).toBeVisible();
    await expect.element(screen.getByText('incompleto').first()).toBeVisible();
    expect(wrappedMoney()).toEqual([]);
    // Eight cards: Total TP and Cupones join them. One row would leave them too narrow for a month's amounts
    // (`metricasKpiAmounts`), so two even rows. The sell out has no card of its own (owner
    // 30/12): its amount is a badge of Total Gauss, whole even in the narrowest card.
    const kpis = document.querySelector('section[aria-label="Indicadores del período"]');
    expect(kpis.textContent).toContain('Total TP');
    expect(kpis.textContent).not.toContain('Sell out');
    const badge = kpis.querySelector('[data-testid="kpi-sell-out"]');
    expect(badge.textContent).toBe('$ 1.180.000,50');
    expect(badge.getBoundingClientRect().right).toBeLessThanOrEqual(badge.closest('div[class*="card"]').getBoundingClientRect().right);
    expect(kpis.textContent).not.toMatch(/sell in/i);
    expect(rowSizes(kpis)).toEqual([4, 4]);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(document.documentElement.clientWidth);
    await shot(`costos-tp-${theme}`);
  });

  it('sin-costo-filtro: the "N sin costo" count and the "Sin costo" alert read as one filter, nothing wraps', async () => {
    const screen = await renderPage(theme);
    await userEvent.click(screen.getByRole('switch', { name: 'Costos TP' }));
    const count = screen.getByRole('button', { name: /3 sin costo/ });
    await expect.element(count).toBeVisible();
    await userEvent.click(count);
    await expect.element(count).toHaveAttribute('aria-pressed', 'true');
    await expect.element(screen.getByRole('button', { name: /^Sin costo/ })).toHaveAttribute('aria-pressed', 'true');
    expect(wrappedMoney()).toEqual([]);
    const kpis = document.querySelector('section[aria-label="Indicadores del período"]');
    expect(rowSizes(kpis)).toEqual([4, 4]);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(document.documentElement.clientWidth);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/sin-costo-${theme}.png` });
  });
});
