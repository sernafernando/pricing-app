/**
 * Operaciones por Fuera (ODD `vpf-operaciones` S2) beside the Ventas ML operations screen it is modelled on, in
 * real Chromium with the app's CSS, at a laptop width and a phone width. One document is opened, showing its lines:
 * a Sin producto line with its cause, a Manual fix and a line to review. Invented data only (public repo).
 *
 * Screenshots (a DEV aid, never a committed baseline) only when `VITE_VENTAS_FUERA_SHOTS_DIR` is set:
 *
 *   VITE_VENTAS_FUERA_SHOTS_DIR=/abs/dir run_tests.sh frontend src/test/visual/ventasFueraOperaciones.visual.test.jsx --project=visual
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import layout from '../../components/AppLayout.module.css';
import VentasFueraOperaciones from '../../pages/VentasFueraOperaciones';
import VentasML from '../../pages/VentasML';
import api from '../../services/api';
import { LISTADO, OPERACION_CON_ENVIO, OPERACION_ENVIO_A_MANO, OPERACION_ENVIO_PROBABLE, RESUMEN_SIN_PRODUCTO } from '../../components/ventasFueraOperaciones/fixtures';
import { SALES_RESPONSE, KPI_RESPONSE, ORDER_DETAIL_RESPONSE, PACK_DETAIL_RESPONSE } from './ventasMlFixtures';

// Same isolation the other page-level visual tests use: a live react-router-dom pulls a second React graph into
// browser mode. Ventas ML only needs search params and a Link; Operaciones por Fuera uses neither.
vi.mock('react-router-dom', async () => {
  const { useState } = await import('react');
  return {
    useSearchParams: () => {
      const [params, setParams] = useState(() => new URLSearchParams());
      return [params, (next) => setParams(new URLSearchParams(typeof next === 'function' ? next(params) : next))];
    },
    Link: ({ to, children, ...rest }) => (
      <a href={to} {...rest}>
        {children}
      </a>
    ),
  };
});

vi.mock('../../services/api', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    patch: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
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
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const routeGet = (url) => {
  if (url === '/ventas-fuera-pdf/operaciones/listado') return { data: LISTADO };
  if (url === '/ventas-fuera-pdf/sin-producto/resumen') return { data: RESUMEN_SIN_PRODUCTO };
  if (url === '/ml-ventas-ops/sales') return { data: SALES_RESPONSE };
  if (url === '/ml-ventas-ops/sales/kpis') return { data: KPI_RESPONSE };
  if (url === '/ml-ventas-ops/sales/sync-status') return { data: { last_synced_at: new Date().toISOString() } };
  if (url.startsWith('/ml-ventas-ops/orders/')) return { data: ORDER_DETAIL_RESPONSE };
  if (url.startsWith('/ml-ventas-ops/packs/')) return { data: PACK_DETAIL_RESPONSE };
  if (url === '/usuarios/pms') return { data: [] };
  return { data: {} };
};

const SHOTS_DIR = import.meta.env.VITE_VENTAS_FUERA_SHOTS_DIR;
// The viewport as the operator sees it, plus the whole page laid out at that width (`-full`), so the lines below
// the fold are seen too.
const shot = async (name, { width, height, name: sizeName }) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
  // On a phone the lines panel covers the screen (SplitPanelLayout): the viewport shot is the whole story.
  if (sizeName === 'phone') return;
  const shell = document.querySelector('[data-shell]');
  await page.viewport(width, Math.max(height, shell.scrollHeight + 16));
  await page.screenshot({ path: `${SHOTS_DIR}/${name}-full.png`, element: shell });
  await page.viewport(width, height);
};

const SIZES = [
  { name: 'desktop', width: 1366, height: 768 },
  { name: 'phone', width: 390, height: 844 },
];

// The app shell on a laptop: fixed TopBar and the collapsed sidebar. A phone has the TopBar only.
const Shell = ({ phone, children }) => (
  <div
    data-shell
    style={{
      paddingTop: 'var(--cf-topbar-height)',
      paddingLeft: phone ? 0 : 'var(--cf-sidebar-width-collapsed)',
    }}
  >
    {children}
  </div>
);

const mount = async ({ width, height, name }, contenido) => {
  await page.viewport(width, height);
  setTheme('light');
  document.body.style.background = 'var(--cf-bg-app)';
  return render(
    <Shell phone={name === 'phone'}>
      {contenido}
    </Shell>,
  );
};

const longTotals = {
  ...LISTADO.totales,
  documentos: 987654321,
  unidades: 875432109,
  lineas: 765432109,
  venta: 987654321.9876,
  costo: -763214598.76,
  total_gauss: 1750868920.74,
  markup: -12345.67,
  sell_out_ars: 998765432.19,
  sell_out_estimado: true,
  sell_out_usd: -123456789.12,
  sell_out_pendientes: 123456789,
  total_gauss_sell: 2749634352.93,
  markup_sell: 98765.43,
  sin_producto_lineas: 123456789,
  sin_producto_venta: 876543219.87,
  revisar_lineas: 234567891,
};

const expectedCards = [
  ['Comprobantes', '987.654.321', '875.432.109 unidades en 765.432.109 líneas'],
  ['Venta', '$ 987.654.321,99', 'Suma de las líneas'],
  ['Costo D', '-$ 763.214.598,76', 'Líneas en pesos con costo'],
  ['Total Gauss', '$ 1.750.868.920,74', 'Venta − costo'],
  ['Markup', '-12.345,7%', 'Venta / costo − 1'],
  ['Sell out', '≈ $ 998.765.432,19', '-USD 123.456.789,12 · 123.456.789 pendientes'],
  ['Total c/ SO', '$ 2.749.634.352,93', 'Total Gauss + sell out'],
  ['Markup c/ SO', '98.765,4%', 'Con el sell out en la ganancia'],
  ['Sin producto', '123.456.789', '$ 876.543.219,87 de venta'],
  ['A revisar', '234.567.891', 'Correcciones que una carga nueva cambió'],
];

const matrix = [[1920, 1080], [1440, 900], [1366, 768], [1024, 768], [390, 844]].flatMap(([width, height]) =>
  ['light', 'dark'].flatMap((theme) => [true, false].map((expanded) => ({ width, height, theme, expanded }))),
);

const KPI_SHOTS_DIR = import.meta.env.VITE_VENTAS_FUERA_KPI_SHOTS_DIR;

it.each(matrix)('Totales: $width px, $theme, menu expanded=$expanded', async ({ width, height, theme, expanded }) => {
  await page.viewport(width, height);
  setTheme(theme);
  api.get.mockReset();
  api.get.mockImplementation((url) => Promise.resolve(url === '/ventas-fuera-pdf/operaciones/listado'
    ? { data: { ...LISTADO, totales: longTotals } }
    : routeGet(url)));
  const screen = await render(
    <div className={layout.appLayout}>
      <div className={layout.mainWrapper} data-sidebar-expanded={String(expanded)}>
        <main className={layout.mainContent}><VentasFueraOperaciones /></main>
      </div>
    </div>,
  );
  const totals = page.getByRole('region', { name: 'Totales' });
  await expect.element(totals.getByText('A revisar', { exact: true })).toBeVisible();
  await document.fonts.ready;
  if (KPI_SHOTS_DIR) {
    await page.screenshot({ path: `${KPI_SHOTS_DIR}/${width}-${theme}-${expanded ? 'open' : 'closed'}.png`, element: totals.element() });
  }

  const cards = [...totals.element().children];
  expect(cards).toHaveLength(expectedCards.length);
  for (const [index, card] of cards.entries()) {
    const [label, value, detail] = card.children;
    expect.soft([label.textContent, value.textContent, detail.textContent]).toEqual(expectedCards[index]);
    const bounds = card.getBoundingClientRect();
    expect.soft(bounds.right, label.textContent).toBeLessThanOrEqual(width + 1);
    expect.soft(bounds.left, label.textContent).toBeGreaterThanOrEqual(0);
    for (const text of [value, detail]) {
      const textRange = document.createRange();
      textRange.selectNodeContents(text);
      const lines = [...textRange.getClientRects()];
      expect.soft(lines.length, text.textContent).toBeGreaterThan(0);
      for (const line of lines) {
        expect.soft(line.right, text.textContent).toBeLessThanOrEqual(bounds.right + 1);
        expect.soft(line.left, text.textContent).toBeGreaterThanOrEqual(bounds.left - 1);
        expect.soft(line.bottom, text.textContent).toBeLessThanOrEqual(bounds.bottom + 1);
      }
      const style = getComputedStyle(text);
      expect.soft(style.textOverflow).not.toBe('ellipsis');
      expect.soft(style.visibility).toBe('visible');
    }
  }
  expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
  screen.unmount();
});

describe('Operaciones por Fuera (visual)', () => {
  beforeEach(() => {
    api.get.mockReset();
    api.get.mockImplementation((url) => Promise.resolve(routeGet(url)));
  });

  for (const size of SIZES) {
    it(`${size.name} ${size.width}: a document open shows its lines, flags and causes; nothing scrolls sideways`, async () => {
      const screen = await mount(size, <VentasFueraOperaciones />);
      await expect.element(screen.getByText('Fc A 00008-00018044')).toBeVisible();
      await shot(`operaciones-por-fuera-${size.name}-lista`, size);
      await screen.getByText('Fc A 00008-00018044').click();

      const panel = screen.getByRole('complementary', { name: 'Líneas del comprobante' });
      await expect.element(panel.getByText('Artículo manual, sin código')).toBeVisible();
      await expect.element(panel.getByText('Manual', { exact: true })).toBeVisible();
      await expect.element(panel.getByText('Revisar', { exact: true })).toBeVisible();
      await expect.element(panel.getByRole('button', { name: 'Editar costo de la línea 2' })).toBeVisible();

      const aside = document.querySelector('aside[aria-label="Líneas del comprobante"]');
      expect(aside.getBoundingClientRect().right).toBeLessThanOrEqual(size.width + 1);
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(size.width);
      await shot(`operaciones-por-fuera-${size.name}`, size);

      if (size.name === 'desktop') {
        // The list beside the panel, as on Ventas ML: the panel shrinks the table, never covers it.
        const tabla = document.querySelector('table[aria-label="Operaciones"]');
        expect(tabla.closest('[data-table-shell-scroller]').getBoundingClientRect().right).toBeLessThanOrEqual(
          aside.getBoundingClientRect().left + 1,
        );
      }
      screen.unmount();
    });
  }
});

describe('Operaciones por Fuera: a sale with its own shipment (visual)', () => {
  beforeEach(() => {
    api.get.mockReset();
    const conEnvios = { ...LISTADO, operaciones: [OPERACION_CON_ENVIO, OPERACION_ENVIO_PROBABLE, OPERACION_ENVIO_A_MANO, ...LISTADO.operaciones] };
    api.get.mockImplementation((url) =>
      Promise.resolve(url === '/ventas-fuera-pdf/operaciones/listado' ? { data: conEnvios } : routeGet(url)),
    );
  });

  for (const size of SIZES) {
    it(`${size.name} ${size.width}: the Gastos de envío row and the question fit the panel`, async () => {
      const screen = await mount(size, <VentasFueraOperaciones />);
      await screen.getByText('Fc A 00008-00018051').click();
      const panel = screen.getByRole('complementary', { name: 'Líneas del comprobante' });
      await expect.element(panel.getByText('Gastos de envío')).toBeVisible();
      await shot(`gastos-de-envio-${size.name}`, size);
      await panel.getByRole('button', { name: 'Cerrar líneas' }).click();

      await screen.getByText('Fc A 00008-00018052').click();
      await expect.element(panel.getByRole('button', { name: 'Sí, es de esta venta' })).toBeVisible();
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(size.width);
      await shot(`envio-por-confirmar-${size.name}`, size);
      await panel.getByRole('button', { name: 'Cerrar líneas' }).click();

      await screen.getByText('Fc A 00008-00018053').click();
      await expect.element(panel.getByText(/Costo real del envío/)).toBeVisible();
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(size.width);
      await shot(`envio-a-mano-${size.name}`, size);
      screen.unmount();
    });
  }
});

describe('Operaciones por Fuera: a sale of Pricing (visual)', () => {
  beforeEach(() => {
    const [product, shipping] = OPERACION_CON_ENVIO.lineas;
    const sale = {
      ...OPERACION_CON_ENVIO,
      sale_id: 53,
      possible_double: 'Fc A 00008-00018060',
      ml_reinvoice: { orders: ['2000000000000555'], counted_in_ml: true, doubt: null },
      lineas: [product, { ...shipping, envio_vinculado: { ...shipping.envio_vinculado, via: 'venta' } }],
    };
    api.get.mockReset();
    api.get.mockImplementation((url) =>
      Promise.resolve(url === '/ventas-fuera-pdf/operaciones/listado' ? { data: { ...LISTADO, operaciones: [sale, ...LISTADO.operaciones] } } : routeGet(url)),
    );
  });

  for (const size of SIZES) {
    it(`${size.name} ${size.width}: the way to the sale and the possible double fit the panel`, async () => {
      const screen = await mount(size, <VentasFueraOperaciones />);
      await expect.element(screen.getByText('Posible doble')).toBeVisible();
      await screen.getByText('Fc A 00008-00018051').click();
      const panel = screen.getByRole('complementary', { name: 'Líneas del comprobante' });
      await expect.element(panel.getByRole('link', { name: 'Ver el pedido N° 53' })).toBeVisible();
      await expect.element(panel.getByText('¿Es la misma venta que Fc A 00008-00018060?')).toBeVisible();
      await expect.element(panel.getByText('Es la refactura de la venta de Mercado Libre 2000000000000555')).toBeVisible();
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(size.width);
      await shot(`venta-de-pricing-${size.name}`, size);
      screen.unmount();
    });
  }
});

describe('Ventas ML operations screen, the model (visual reference)', () => {
  beforeEach(() => {
    api.get.mockReset();
    api.get.mockImplementation((url) => Promise.resolve(routeGet(url)));
  });

  for (const size of SIZES) {
    it(`${size.name} ${size.width}: renders the list for the screenshot pair`, async () => {
      const screen = await mount(size, <VentasML />);
      await expect.element(screen.getByText(/Impresora Multifunción Epson/).first()).toBeVisible();
      await shot(`ventas-ml-${size.name}`, size);
      screen.unmount();
    });
  }
});
