/**
 * The whole Auditoría de stock page -- Métricas ML with `vistaFija="auditoria"` -- in real Chromium: the header with
 * its pickers, the top bar (search and Período), the Filtros panel, the Métricas KPIs, the six stock cards and the
 * audit table, over invented answers, at 1440 and on a phone in both themes, next to Métricas itself with the same
 * Período: both strips say the same. Checks nothing is cut or overlapping and, with `VITE_AUDITORIA_PAGINA_SHOTS_DIR`,
 * takes the review screenshots of both screens.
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
import { BOARD_RESPONSE } from './metricasMlFixtures';
import { withTp } from '../../components/metricasMl/tpFixtures';
import { ADS_KPIS } from '../../components/metricasMl/adsFixtures';
import { AUDIT_BUILT_PC, AUDIT_CARTRIDGE, AUDIT_CARTRIDGE_ITEMS, AUDIT_NOTEBOOK, AUDIT_PC_BASE, AUDIT_PRODUCTION, AUDIT_NOTEBOOK_ITEMS, AUDIT_PACK_ITEMS, stockAuditLevelResponse, stockAuditResponse } from './stockAuditFixtures';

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
const PHONE = 390;
const STRIP = 'section[aria-label="Indicadores del período"]';
const BRANCHES = { 9001: AUDIT_NOTEBOOK_ITEMS, 9101: AUDIT_CARTRIDGE_ITEMS, 9102: AUDIT_PACK_ITEMS };

// Invented brands.
const MARCAS = ['Marca Demo Uno', 'Marca Demo Dos', 'Marca Demo Tres', 'Marca Demo Cuatro', 'Marca Demo Cinco'].map((title, i) => ({
  key: `demo-${i}`,
  title,
  operations: 940 - i * 170,
  units: 1120 - i * 190,
  gross: 32450000 - i * 5800000,
  total_gauss: 6120000 - i * 1100000,
  markup_pct: 27.4 - i * 2.3,
  sell_in_out: null,
}));

const frame = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));

const shoot = async (name) => {
  window.scrollTo(0, 0);
  await frame();
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

const mount = async (theme, vistaFija, width = WIDTH, height = 1500) => {
  await page.viewport(width, height);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  window.scrollTo(0, 0);
  const paddingLeft = width > PHONE ? 'var(--cf-sidebar-width-collapsed)' : 0;
  return render(
    <div data-shell style={{ paddingTop: 'var(--cf-topbar-height)', paddingLeft }}>
      <MetricasML vistaFija={vistaFija} />
    </div>,
  );
};

const renderPage = async (theme, width, height) => {
  const screen = await mount(theme, 'auditoria', width, height);
  await expect.element(screen.getByText('DEMO', { exact: true }).first()).toBeVisible();
  await expect.poll(() => document.querySelector(`${STRIP} [data-kpi-value]`)).not.toBeNull();
  return screen;
};

const cardTexts = () => [...document.querySelector(STRIP).children].map((card) => card.textContent);

// None of the strip's cards is cut by the window or cuts its own figures.
const expectStripFits = (width) => {
  for (const card of document.querySelector(STRIP).children) {
    expect(card.getBoundingClientRect().right).toBeLessThanOrEqual(width);
    expect(card.scrollWidth).toBeLessThanOrEqual(card.clientWidth + 1);
  }
};

// "Ranking de marcas" (owner 23/12) comes right after Resumen, its brands whole inside the window.
const expectRankingUnderResumen = (screen, width) => {
  const panels = [...document.querySelectorAll('[data-panel]')].map((el) => el.dataset.panel);
  expect(panels[panels.indexOf('kpis') + 1]).toBe('ranking_marcas_auditoria');
  const brands = screen.getByRole('region', { name: 'Ranking de marcas' }).element().querySelectorAll('tbody tr');
  expect(brands.length).toBe(MARCAS.length);
  for (const brand of brands) {
    expect(brand.getBoundingClientRect().right).toBeLessThanOrEqual(width);
    expect(brand.querySelectorAll('[data-figure]').length).toBe(5);
  }
};

beforeEach(() => {
  localStorage.clear();
  seedTiendasOficiales();
  api.get.mockReset();
  api.get.mockImplementation((url, { params } = {}) => {
    if (url === '/ml-publications/view/stock-audit') return Promise.resolve({ data: { ...stockAuditLevelResponse(params), can_see_sales: true, can_see_margin: true } });
    if (url === '/ml-publications/view/stock-audit/facets') {
      return Promise.resolve({ data: { product: { marcas: ['DEMO'], subcategorias: [] }, promo: { con_promo: 12, sin_promo: 31 }, stock: { con_stock: 28, sin_stock: 13, sin_dato: 2, anywhere: 33 } } });
    }
    if (url === '/ml-publications/view/items') {
      return Promise.resolve({ data: BRANCHES[params?.item_ids] ?? { items: [], total: 0, limit: 100, offset: 0 } });
    }
    if (url === '/ml-metricas/board/ranking-marcas') return Promise.resolve({ data: { rows: MARCAS } });
    if (url === '/ml-metricas/board') {
      const board = params?.costos_tp ? withTp() : BOARD_RESPONSE;
      return Promise.resolve({ data: params?.publicidad ? { ...board, kpis: { ...board.kpis, ads: ADS_KPIS } } : board });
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
      expectStripFits(WIDTH);
      expectRankingUnderResumen(screen, WIDTH);
      await shoot(`auditoria-escritorio-${theme}`);
      const audit = cardTexts();
      screen.unmount();

      const metricas = await mount(theme, null);
      await expect.poll(() => document.querySelector(`${STRIP} [data-kpi-value]`)).not.toBeNull();
      expect(cardTexts()).toEqual(audit);
      await shoot(`metricas-escritorio-${theme}`);
      metricas.unmount();
    });

    it(`${WIDTH} ${theme}: the Stock option for stock anywhere, picked, reads apart from the ERP ones in both screens`, async () => {
      for (const vista of ['auditoria', null]) {
        const screen = await mount(theme, vista);
        await expect.poll(() => document.querySelector(`${STRIP} [data-kpi-value]`)).not.toBeNull();
        const stock = screen.getByRole('group', { name: 'Filtrar por stock' });
        await userEvent.click(stock.getByRole('button', { name: /^Con stock, esté donde esté/ }));
        await expect.element(stock.getByRole('button', { name: /^Con stock, esté donde esté/ })).toHaveAttribute('aria-pressed', 'true');
        for (const chip of stock.element().children) expect(chip.getBoundingClientRect().right).toBeLessThanOrEqual(WIDTH);
        if (SHOTS_DIR) await screen.getByRole('region', { name: 'Filtros' }).screenshot({ path: `${SHOTS_DIR}/filtro-stock-${vista ?? 'metricas'}-${theme}.png` });
        screen.unmount();
      }
    });

    it(`${WIDTH} ${theme}: with Costos TP and Publicidad on, every card still fits`, async () => {
      const screen = await renderPage(theme);
      await userEvent.click(screen.getByRole('switch', { name: 'Costos TP' }));
      await userEvent.click(screen.getByRole('button', { name: 'Restar Ads de publicaciones' }));
      await expect.poll(() => cardTexts().join(' ')).toContain('Ajustado');
      expect(cardTexts().join(' ')).toContain('Total TP');
      expectStripFits(WIDTH);
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(WIDTH);
      await shoot(`auditoria-escritorio-tp-publicidad-${theme}`);
      screen.unmount();
    });

    // auditoria-pcs B (owner 24/12: "sí, pero con badge")
    for (const width of [WIDTH, PHONE]) {
      it(`${width} ${theme}: the badge of what can be built is whole in the PC's row`, async () => {
        const answer = api.get.getMockImplementation();
        const rows = [AUDIT_NOTEBOOK, AUDIT_CARTRIDGE, AUDIT_BUILT_PC, { ...AUDIT_BUILT_PC, key: 'p9303', product_item_id: 9303, codigo: 'PC-DEMO-R3', descripcion: 'PC Demo Ryzen 3 8GB', buildable: 0 }, AUDIT_PC_BASE];
        api.get.mockImplementation((url, config) =>
          url === '/ml-publications/view/stock-audit' ? Promise.resolve({ data: stockAuditResponse(rows) }) : answer(url, config),
        );
        const screen = await mount(theme, 'auditoria', width, 1500);
        const byProduct = screen.getByRole('group', { name: 'Ver por' }).getByRole('button', { name: 'Producto' });
        await userEvent.click(byProduct);
        const badge = screen.getByText('Se pueden armar 10', { exact: true });
        await expect.element(badge).toBeVisible();
        const expectWhole = async () => {
          await frame();
          const cell = badge.element().closest('td').getBoundingClientRect();
          const box = badge.element().getBoundingClientRect();
          expect(box.left).toBeGreaterThanOrEqual(cell.left);
          expect(box.right).toBeLessThanOrEqual(Math.min(cell.right, width));
          expect(box.bottom).toBeLessThanOrEqual(cell.bottom);
        };
        await expectWhole();
        const panel = page.elementLocator(badge.element().closest('[data-panel]'));
        if (SHOTS_DIR) await panel.screenshot({ path: `${SHOTS_DIR}/pcs-${width}-${theme}.png` });
        // "Filas finas" cuts that line where it ends: the badge comes before the code, so it stays whole.
        await userEvent.click(screen.getByRole('button', { name: 'Filas finas' }));
        await expectWhole();
        if (SHOTS_DIR) await panel.screenshot({ path: `${SHOTS_DIR}/pcs-${width}-${theme}-filas-finas.png` });
        screen.unmount();
      });
    }

    // owner 24/12: "sí, pero que aparezcan con algo que es de producción"
    for (const width of [WIDTH, PHONE]) {
      it(`${width} ${theme}: a product of Producción and the notice of one without publications are whole in their rows`, async () => {
        const answer = api.get.getMockImplementation();
        const lost = { ...AUDIT_PRODUCTION, key: 'p9305', product_item_id: 9305, codigo: 'AUR-DEMO-01', descripcion: 'Auricular Demo sin publicaciones', production: false };
        const rows = [AUDIT_NOTEBOOK, AUDIT_CARTRIDGE, AUDIT_PRODUCTION, { ...AUDIT_PRODUCTION, key: 'p9306', product_item_id: 9306, codigo: 'PROD-DEMO-02', descripcion: 'Disco Demo 512GB para armado', not_for_sale: true }, lost];
        api.get.mockImplementation((url, config) =>
          url === '/ml-publications/view/stock-audit' ? Promise.resolve({ data: stockAuditResponse(rows) }) : answer(url, config),
        );
        const screen = await mount(theme, 'auditoria', width, 1500);
        await userEvent.click(screen.getByRole('group', { name: 'Ver por' }).getByRole('button', { name: 'Producto' }));
        const mark = screen.getByText('· Producción', { exact: true }).first();
        await expect.element(mark).toBeVisible();
        const panel = page.elementLocator(mark.element().closest('[data-panel]'));
        for (const dense of [false, true]) {
          if (dense) await userEvent.click(screen.getByRole('button', { name: 'Filas finas' }));
          await frame();
          // the notice of the last row used to be cut at the edge of the cell on a phone
          for (const said of [mark, screen.getByText('Con stock sin publicación activa', { exact: true }).last()]) {
            const cell = said.element().closest('td').getBoundingClientRect();
            const box = said.element().getBoundingClientRect();
            expect(box.right).toBeLessThanOrEqual(Math.min(cell.right, width));
            expect(box.bottom).toBeLessThanOrEqual(cell.bottom);
            expect(said.element().scrollWidth).toBeLessThanOrEqual(said.element().clientWidth);
          }
          if (SHOTS_DIR) await panel.screenshot({ path: `${SHOTS_DIR}/produccion-${width}-${theme}${dense ? '-filas-finas' : ''}.png` });
        }
        screen.unmount();
      });
    }

    it(`${PHONE} ${theme}: the KPIs fit the phone`, async () => {
      const screen = await renderPage(theme, PHONE, 2600);
      expectStripFits(PHONE);
      expectRankingUnderResumen(screen, PHONE);
      await shoot(`auditoria-celular-${theme}`);
      screen.unmount();

      const metricas = await mount(theme, null, PHONE, 2600);
      await expect.poll(() => document.body.textContent).toContain('Facturado');
      await shoot(`metricas-celular-${theme}`);
      metricas.unmount();
    });

    for (const [width, height] of [[360, 640], [PHONE, 844]]) {
      it(`${width} ${theme}: the filters wait in a sheet, the button says how many are set`, async () => {
        const screen = await renderPage(theme, width, height);
        const boton = () => screen.getByRole('button', { name: /^Filtros/ });
        const asked = () => api.get.mock.calls.filter(([url]) => url === '/ml-publications/view/stock-audit').at(-1)[1].params;
        // On the page: the channel and the button. The filters, in the sheet.
        await expect.element(boton()).toBeVisible();
        expect(boton().element().textContent).toBe('Filtros');
        await expect.element(screen.getByRole('group', { name: 'Canal' })).toBeVisible();
        expect(screen.getByRole('group', { name: 'Alertas' }).query()).toBeNull();
        expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
        await shoot(`auditoria-filtros-pagina-${width}-${theme}`);

        await boton().click();
        const hoja = screen.getByRole('dialog', { name: 'Filtros' });
        await expect.element(hoja).toBeVisible();
        for (const fold of ['Producto', 'Publicación', 'Cálculo']) await hoja.getByRole('button', { name: new RegExp(`^${fold}`) }).click();
        // Every filter of the computer is here, inside the screen.
        for (const legend of ['Tienda', 'Promo aplicada', 'Stock y ventas', 'Ageing', 'Alertas']) await expect.element(hoja.getByRole('group', { name: legend }).first()).toBeInTheDocument();
        for (const name of ['Marca', 'Categoría', 'PM']) await expect.element(hoja.getByRole('button', { name: new RegExp(name) }).first()).toBeInTheDocument();
        await expect.element(hoja.getByRole('group', { name: 'Comparar con' })).toBeInTheDocument();
        for (const control of hoja.element().querySelectorAll('button, input, select')) expect(control.getBoundingClientRect().right, control.textContent).toBeLessThanOrEqual(width);
        await shoot(`auditoria-filtros-hoja-${width}-${theme}`);
        const cuerpo = hoja.element().querySelector('[class*="_body_"]');
        cuerpo.scrollTop = cuerpo.scrollHeight;
        await shoot(`auditoria-filtros-hoja-final-${width}-${theme}`);

        // They apply as they are tapped, and the button counts them.
        await hoja.getByRole('button', { name: /^Sin stock/ }).click();
        await hoja.getByRole('button', { name: /^Con promo/ }).click();
        await hoja.getByRole('switch', { name: /^Solo con ventas/ }).click();
        await hoja.getByRole('button', { name: /^Ver \d+ / }).click();
        await expect.element(hoja).not.toBeInTheDocument();
        expect(boton().element().textContent).toBe('Filtros3');
        await expect.poll(() => JSON.stringify(asked())).toContain('sin_stock');

        await boton().click();
        await screen.getByRole('button', { name: 'Limpiar', exact: true }).click();
        await screen.getByRole('button', { name: /^Ver \d+ / }).click();
        expect(boton().element().textContent).toBe('Filtros');
        await expect.poll(() => JSON.stringify(asked())).not.toContain('sin_stock');
        screen.unmount();
      });

      it(`${width} ${theme}: outside ML the sheet also has those sales' filters`, async () => {
        const screen = await renderPage(theme, width, height);
        // "Con IVA" is Por fuera's only, as on a computer.
        for (const [canal, nombre, costo, conIva] of [['Todo', 'todo', 'Costo por fuera:', 0], ['Por fuera', 'fuera', 'Costo:', 1]]) {
          await screen.getByRole('group', { name: 'Canal' }).getByRole('button', { name: canal }).click();
          await screen.getByRole('button', { name: /^Filtros/ }).click();
          const hoja = screen.getByRole('dialog', { name: 'Filtros' });
          const seccion = hoja.getByRole('group', { name: 'Ventas por fuera' });
          for (const text of ['Empresa:', 'Vendedor:', costo]) await expect.element(seccion.getByText(text, { exact: true })).toBeInTheDocument();
          expect(seccion.getByRole('switch', { name: 'Con IVA' }).elements()).toHaveLength(conIva);
          seccion.element().scrollIntoView();
          for (const control of seccion.element().querySelectorAll('button, input')) expect(control.getBoundingClientRect().right, control.textContent).toBeLessThanOrEqual(width);
          await shoot(`auditoria-filtros-${nombre}-${width}-${theme}`);
          await hoja.getByRole('button', { name: 'Cerrar' }).click();
        }
        screen.unmount();
      });
    }
  }
});
