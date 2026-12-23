/**
 * The whole Auditoría de stock page -- Métricas ML with `vistaFija="auditoria"` -- in real Chromium: the header with
 * its pickers, the top bar (search and Período), the Filtros panel, the six KPI cards and the audit table, over
 * invented answers, at 1440 in both themes. Checks nothing is cut or overlapping and, with
 * `VITE_AUDITORIA_PAGINA_SHOTS_DIR`, takes the review screenshots.
 *
 *   VITE_AUDITORIA_PAGINA_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/metricasAuditoriaPagina.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import MetricasML from '../../pages/MetricasML';
import api from '../../services/api';
import { seedTiendasOficiales } from '../tiendasOficialesFixtures';
import { AUDIT_CARTRIDGE_ITEMS, AUDIT_NOTEBOOK_ITEMS, AUDIT_PACK_ITEMS, stockAuditLevelResponse } from './stockAuditFixtures';

vi.mock('react-router-dom', async () => ({
  // The page keeps its filters in the URL: an in-memory query, empty at the start.
  useSearchParams: (await import('./searchParamsMock')).useSearchParams,
  useNavigate: () => () => {},
  Link: ({ to, children, ...rest }) => (
    <a href={to} {...rest}>
      {children}
    </a>
  ),
}));

vi.mock('../../services/api', () => {
  const get = vi.fn();
  return {
    // The audit's table imports these from Publicaciones ML's cells; never called here.
    preciosAPI: {},
    promocionesAPI: {},
    offsetsGananciaAPI: {},
    mlItemOverridesAPI: {},
    productoBanlistAPI: {},
    productosPropiosAPI: {},
    default: { get, put: vi.fn(), post: vi.fn(), interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } } },
    publicacionesMlAPI: {
      stockAudit: (params, config) => get('/ml-publications/view/stock-audit', { params, ...config }),
      stockAuditFacets: (params, config) => get('/ml-publications/view/stock-audit/facets', { params, ...config }),
      items: (params, config) => get('/ml-publications/view/items', { params, ...config }),
    },
    productosAPI: {
      marcas: () => Promise.resolve({ data: { marcas: [] } }),
      subcategorias: () => Promise.resolve({ data: { categorias: [] } }),
      categorias: () => Promise.resolve({ data: { categorias: [] } }),
      pms: () => Promise.resolve({ data: [] }),
    },
    registerAuthFailureHandler: vi.fn(),
  };
});

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const SHOTS_DIR = import.meta.env.VITE_AUDITORIA_PAGINA_SHOTS_DIR;
const WIDTH = 1440;
const BRANCHES = { 9001: AUDIT_NOTEBOOK_ITEMS, 9101: AUDIT_CARTRIDGE_ITEMS, 9102: AUDIT_PACK_ITEMS };

const frame = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));

const shoot = async (name) => {
  window.scrollTo(0, 0);
  await frame();
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

const renderPage = async (theme) => {
  await page.viewport(WIDTH, 1300);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  window.scrollTo(0, 0);
  const screen = await render(
    <div data-shell style={{ paddingTop: 'var(--cf-topbar-height)', paddingLeft: 'var(--cf-sidebar-width-collapsed)' }}>
      <MetricasML vistaFija="auditoria" />
    </div>,
  );
  await expect.element(screen.getByText('DEMO', { exact: true }).first()).toBeVisible();
  return screen;
};

beforeEach(() => {
  localStorage.clear();
  seedTiendasOficiales();
  api.get.mockReset();
  api.get.mockImplementation((url, { params } = {}) => {
    if (url === '/ml-publications/view/stock-audit') return Promise.resolve({ data: { ...stockAuditLevelResponse(params), can_see_sales: true, can_see_margin: true } });
    if (url === '/ml-publications/view/stock-audit/facets') {
      return Promise.resolve({ data: { product: { marcas: ['DEMO'], subcategorias: [] }, promo: { con_promo: 12, sin_promo: 31 } } });
    }
    if (url === '/ml-publications/view/items') {
      return Promise.resolve({ data: BRANCHES[params?.item_ids] ?? { items: [], total: 0, limit: 100, offset: 0 } });
    }
    if (url.startsWith('/ml-publications/layouts/')) return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/ml-publications/presets') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
});

describe('Auditoría de stock, the whole page', () => {
  for (const theme of ['light', 'dark']) {
    it(`${WIDTH} ${theme}: header, top bar, filters, six KPI cards and the table fit without overlap`, async () => {
      const screen = await renderPage(theme);
      await userEvent.click(screen.getByRole('group', { name: 'Ver por' }).getByRole('button', { name: 'Producto' }));
      await expect.element(screen.getByText('Cartucho Demo 01 negro', { exact: true }).first()).toBeVisible();

      // The six cards sit in one row, none cut by its neighbour or by the window.
      const cards = [...document.querySelector('section[aria-label="Indicadores de la auditoría de stock"]').children];
      expect(cards).toHaveLength(6);
      const boxes = cards.map((card) => card.getBoundingClientRect());
      boxes.forEach((box, i) => {
        expect(box.right).toBeLessThanOrEqual(WIDTH);
        if (i > 0) expect(box.left).toBeGreaterThanOrEqual(boxes[i - 1].right - 1);
        expect(cards[i].scrollWidth).toBeLessThanOrEqual(cards[i].clientWidth + 1);
      });
      // The header's pickers, the top bar and the filters are there, and the page never scrolls sideways.
      for (const name of ['Columnas', 'Indicadores', 'Paneles']) await expect.element(screen.getByRole('button', { name }).first()).toBeVisible();
      await expect.element(screen.getByRole('region', { name: 'Período y búsqueda' })).toBeVisible();
      await expect.element(screen.getByRole('region', { name: 'Filtros' })).toBeVisible();
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(WIDTH);
      await shoot(`auditoria-pagina-${theme}`);
      screen.unmount();
    });
  }
});
