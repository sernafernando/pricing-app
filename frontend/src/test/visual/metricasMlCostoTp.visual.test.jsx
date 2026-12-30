/**
 * Métricas ML, the TP cost of each row ("Costos TP" on), in real Chromium: "Costo TP unit." and "Costo TP del período"
 * next to "Costo SI unit." at the widths operators use, and in the phone's card. The figures add up: a row's markup is
 * its total over its cost, and the period's TP cost is part of that cost. Screenshots only when
 * `VITE_METRICAS_SHOTS_DIR` is set (a DEV aid, never a committed baseline).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import MetricasML from '../../pages/MetricasML';
import api from '../../services/api';
import { BOARD_RESPONSE, BOARD_ROWS } from './metricasMlFixtures';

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
const TC = 1500;
const usd = (costo, extra) => ({ costo, moneda: 'USD', tipo_cambio: TC, costo_ars: costo * TC, ...extra });

/** A product's row: `tp` is its TP cost, `si` its costo SI, `tpUnits` how many of `units` the TP store sold. */
function row(key, title, { units, tpUnits, si, tp = null, gbp = false, gross, total, totalTp = null, missing = 0 }) {
  const period = tp && tpUnits ? tp * TC * tpUnits : null;
  const costo = (period ?? 0) + si * TC * (units - tpUnits) || null;
  const markup = costo ? Number(((total / costo) * 100).toFixed(1)) : null;
  return {
    ...BOARD_ROWS[0],
    key: String(key),
    product_item_id: key,
    title,
    sku: `TPL-${key}`,
    marca: 'TP-Link',
    publications_count: 2,
    units,
    units_24h: 1,
    units_3d: 3,
    units_7d: Math.round(units / 4),
    units_15d: Math.round(units / 2),
    units_30d: units,
    gross,
    total_gauss: total,
    markup_pct: markup,
    markup_prev_pct: null,
    markup_delta_pp: null,
    sell_in_out: { sell_out: 0, sell_out_pendientes: 0, sell_out_estimados: 0, costo, total_gauss: total, markup_pct: markup },
    costo_si: usd(si, { fuente: 'costo_si', desde: '2026-09-01', tipo_cambio_fecha: '2026-09-30' }),
    total_tp: totalTp,
    tp_incompletos: missing,
    tp_cost: { unit: tp ? usd(tp, { gbp_list: gbp }) : null, unit_read: true, period, units: tpUnits },
  };
}

const ROWS = [
  row(5101, 'Router TP-Link Archer AX55 Wi-Fi 6', { units: 100, tpUnits: 35, si: 27, tp: 24, gross: 6400000, total: 973125, totalTp: 340000 }),
  row(5102, 'Sistema Mesh TP-Link Deco X50 pack x2', { units: 40, tpUnits: 40, si: 70, tp: 62, gross: 6000000, total: 1116000, totalTp: 1116000 }),
  row(5103, 'Switch TP-Link 8 puertos Gigabit', { units: 30, tpUnits: 0, si: 13.5, tp: 12, gross: 1000000, total: 121500 }),
  row(5104, 'Cámara Tapo C200 interior', { units: 20, tpUnits: 20, si: 19, tp: 18.5, gbp: true, gross: 900000, total: 111000, totalTp: 111000 }),
  row(5105, 'Repetidor TP-Link RE315', { units: 6, tpUnits: 6, si: 21, gross: 400000, total: 0, missing: 6 }),
];
const BOARD = {
  ...BOARD_RESPONSE,
  total: 5,
  with_sales_count: 5,
  kpis: {
    ...BOARD_RESPONSE.kpis,
    units: { ...BOARD_RESPONSE.kpis.units, value: 196 },
    gross: { ...BOARD_RESPONSE.kpis.gross, value: 14700000 },
    total_gauss: { ...BOARD_RESPONSE.kpis.total_gauss, value: 2321625 },
    markup: { ...BOARD_RESPONSE.kpis.markup, value: 26.5 },
    rows_with_sales: { value: 5, of_total: 5 },
    operations: { ...BOARD_RESPONSE.kpis.operations, value: 180 },
    ticket: { ...BOARD_RESPONSE.kpis.ticket, value: 81666.67 },
    units_per_sale: { value: 1.09, delta_pct: 2.6 },
    sell_in_out: null,
    cupones: null,
    total_tp: { value: 1567000, incompletos: 6 },
  },
  rows: ROWS,
};

beforeEach(() => {
  api.get.mockReset();
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/ml-metricas/board' ? BOARD : {} }));
});

const cell = (id, title) =>
  [...document.querySelectorAll('tbody tr')].find((tr) => tr.textContent.includes(title)).querySelector(`td[data-col-id="${id}"]`);

/** Texts of the cells that wrap or do not fit. */
const broken = (ids) =>
  ids
    .flatMap((id) => [...document.querySelectorAll(`td[data-col-id="${id}"]`)])
    .filter((td) => td.scrollWidth > td.clientWidth + 1)
    .map((td) => td.textContent);

async function renderAt(width, height, theme) {
  await page.viewport(width, height);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  document.body.style.margin = '0';
  const phone = width < 768;
  const screen = await render(
    <div data-shell style={{ paddingTop: 'var(--cf-topbar-height)', paddingLeft: phone ? 0 : 'var(--cf-sidebar-width-collapsed)' }}>
      <div style={{ padding: phone ? 16 : 0 }}>
        <MetricasML />
      </div>
    </div>,
  );
  await expect.element(screen.getByText(/Archer AX55/).first()).toBeVisible();
  return screen;
}

describe('Métricas ML: the TP cost of each row', () => {
  it.each([
    [1366, 'light'],
    [1440, 'light'],
    [1366, 'dark'],
  ])('both columns read whole next to Costo SI unit. at %i (%s)', async (width, theme) => {
    const screen = await renderAt(width, 900, theme);
    await userEvent.click(screen.getByRole('switch', { name: 'Costos TP' }));
    await expect.element(screen.getByRole('columnheader', { name: /^Costo TP unit\./ })).toBeInTheDocument();
    const scroller = document.querySelector('[data-table-scroll]');
    const costo = scroller.querySelector('th[data-col-id="costo"], td[data-col-id="costo"]');
    scroller.scrollLeft = costo.offsetLeft - 420;

    expect(cell('tp_cost_unit', 'AX55').textContent).toBe('USD 24,00');
    expect(cell('tp_cost_period', 'AX55').textContent).toBe('$ 1.260.000,0035 de 100 u. en tienda TP');
    expect(cell('tp_cost_unit', 'Tapo').textContent).toBe('USD 18,50lista GBP');
    expect(cell('tp_cost_unit', 'Switch').textContent).toBe('USD 12,00');
    expect(cell('tp_cost_period', 'Switch').textContent).toBe('—');
    expect(cell('tp_cost_unit', 'RE315').textContent).toBe('sin costo TP');
    expect(broken(['costo_si', 'tp_cost_unit', 'tp_cost_period'])).toEqual([]);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(document.documentElement.clientWidth);
    if (SHOTS_DIR) {
      await page.screenshot({ path: `${SHOTS_DIR}/costo-tp-${width}-${theme}.png`, element: scroller });
    }
  });

  it.each(['light', 'dark'])('the phone card opens with both costs, inside the screen (%s)', async (theme) => {
    const screen = await renderAt(390, 844, theme);
    await userEvent.click(screen.getByText(/Archer AX55/).first());
    await expect.element(screen.getByText('Costo TP del período')).toBeVisible();
    await expect.element(screen.getByText('35 de 100 u. en tienda TP')).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);
    if (SHOTS_DIR) {
      await page.viewport(390, 1500);
      await page.screenshot({ path: `${SHOTS_DIR}/costo-tp-celular-${theme}.png` });
    }
  });
});
