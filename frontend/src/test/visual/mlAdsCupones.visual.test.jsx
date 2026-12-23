/**
 * ML Ads, Cupones tab -- the real page, real CSS, real Chromium (cupones-ml-espejo S3, S5).
 *
 * The coupon campaigns table mirrors ML's coupon screen: per store, with Ventas brutas, Unidades vendidas, Cantidad
 * de ventas, Presupuesto consumido and Retorno de inversión, and ML's cut time, plus Aportes, Neto (owner 21/12) and
 * the "Elegir campaña" list. Each campaign's "Aportes" button is on screen without scrolling the table (owner 22/12:
 * "en cupones no pusieron botón") and opens the campaign's aportes detail. Figures are the owner's ML screen for
 * December (TP-Link) and October (Gauss); no personal data. At the widths operators use, in both themes:
 *  - money cells never overflow their cell;
 *  - the table scrolls inside its card and never pushes the page sideways;
 *  - every "Aportes" button lies inside the card's visible width.
 *
 *   pnpm exec vitest run --project=visual mlAdsCupones   (CI; locally only with the owner's OK)
 *   VITE_ML_ADS_SHOTS_DIR=/tmp/shots ...                  (also saves screenshots)
 */
import { describe, it, expect, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import MlAds from '../../pages/MlAds';

const SYNC = '2026-12-21T14:26:00Z';
const campaign = (over) => ({
  ml_id: 'C-MLA0',
  status: 'started',
  start_date: '2026-12-03T03:00:00Z',
  finish_date: '2027-01-01T02:59:59Z',
  synced_at: SYNC,
  ml_used_coupons: null,
  ml_consumed: null,
  diff_orders: null,
  diff_amount: null,
  refunded_orders: 0,
  refunded_amount: 0,
  range_cuts_campaign: false,
  aportes: 0,
  net_amount: 0,
  tienda: 'TP-Link',
  seller_id: 111,
  roi: null,
  ...over,
});

const CAMPAIGNS = {
  desde: '2026-12-01',
  hasta: '2026-12-21',
  synced_at: SYNC,
  campaigns: [
    campaign({
      campaign_id: 1996251,
      name: 'TO TP-LINK NEW FOLL',
      percentage: 15,
      min_purchase: 1,
      max_discount: 30000,
      gross: 19368372.22,
      units: 241,
      our_orders: 176,
      our_amount: 2271074.85,
      roi: 8.53,
      ml_consumed: 2275932,
      ml_used_coupons: 179,
      aportes: 227107.49,
      net_amount: 2043967.36,
    }),
    campaign({
      campaign_id: 1996242,
      name: 'Cupón para carritos abandonados',
      percentage: 12,
      min_purchase: 164889,
      max_discount: 24000,
      gross: 0,
      units: 0,
      our_orders: 0,
      our_amount: 0,
      ml_consumed: 0,
      ml_used_coupons: 0,
    }),
    campaign({
      campaign_id: 1996224,
      name: 'Cupón de recompra',
      percentage: 10,
      min_purchase: 20000,
      max_discount: 30000,
      gross: 33768,
      units: 2,
      our_orders: 1,
      our_amount: 3376.8,
      roi: 10,
      ml_consumed: 3376,
      ml_used_coupons: 1,
    }),
    campaign({
      campaign_id: -202610005,
      ml_id: 'SEED-202610005',
      name: 'CARRITO',
      status: 'finished',
      tienda: 'Gauss',
      start_date: '2026-10-10T03:00:00Z',
      finish_date: '2026-11-01T02:59:59Z',
      percentage: 5,
      min_purchase: 20000,
      max_discount: 20000,
      gross: 148176179.4,
      units: 844,
      our_orders: 756,
      our_amount: 5189208.06,
      roi: 28.55,
    }),
  ],
  // "Elegir campaña": a line the oldest-campaign rule decided and one with no campaign.
  pending: [
    { order_id: 2000001, detail_index: 0, item_index: 0, item_id: 'MLA1', sold_at: '2026-12-06T15:00:00Z', amount_seller: 30000, how: 'oldest', campaign_id: 1996224, candidates: [1996224, 1996251] },
    { order_id: 2000002, detail_index: 0, item_index: 0, item_id: 'MLA2', sold_at: '2026-12-07T15:00:00Z', amount_seller: 7000, how: 'none', campaign_id: null, candidates: [] },
  ],
  por_regla_orders: 1,
  sin_asignar_orders: 1,
  devueltas_orders: 16,
};

// Per store: each campaign's figures, the sales outside every campaign and the store's total (the tab's store row).
const figures = (c) => ({ kind: 'campaign', campaign_id: c.campaign_id, amount: c.our_amount, orders: c.our_orders, units: c.units, gross: c.gross });
const sum = (rows) =>
  rows.reduce(
    (t, r) => ({ ...t, amount: t.amount + r.amount, orders: t.orders + r.orders, units: t.units + r.units, gross: t.gross + r.gross }),
    { kind: 'total', campaign_id: null, amount: 0, orders: 0, units: 0, gross: 0 },
  );
const section = (tienda, extra = []) => {
  const rows = [...CAMPAIGNS.campaigns.filter((c) => c.tienda === tienda).map(figures), ...extra];
  return { tienda, rows, total: sum(rows) };
};
CAMPAIGNS.sections = [
  section('Gauss'),
  section('TP-Link', [
    { kind: 'sin_asignar', campaign_id: null, amount: 7000, orders: 1, units: 1, gross: 100000 },
    { kind: 'devueltas', campaign_id: null, amount: 182000, orders: 16, units: 17, gross: 1540000 },
    { kind: 'pagado_ml', campaign_id: null, amount: 0, orders: 120, units: 131, gross: 9800000 },
  ]),
];

const CONTRIBUTIONS = {
  contributions: [
    {
      id: 9,
      channel: 'coupon',
      advertiser_id: 111,
      campaign_id: 1996251,
      kind: 'fixed_amount',
      value: 227107.49,
      date_from: '2026-12-01',
      date_to: '2026-12-31',
      settlement: 'full',
      brand: 'TP-Link',
      note: null,
      campaign_name: 'TO TP-LINK NEW FOLL',
      covered: 227107.49,
    },
  ],
  totals: { product_ads_cost: 0, display_cost: 0, no_campaign_cost: 0 },
};

// The sales behind "Cupón pagado por ML", with a two-publication cart and long titles.
const PAID_BY_ML = {
  desde: '2026-12-01',
  hasta: '2026-12-21',
  page: 1,
  page_size: 50,
  total: 120,
  stores: [
    { tienda: 'Gauss', orders: 340, gross: 51000000 },
    { tienda: 'TP-Link', orders: 120, gross: 9800000 },
    { tienda: null, orders: 3, gross: 210000 },
  ],
  sales: Array.from({ length: 50 }, (_, i) => ({
    order_id: 2000020000000000 + i,
    sold_at: SYNC,
    tienda: 'TP-Link',
    gross: 1234567.89,
    units: 1,
    items: [
      { item_id: 'MLA1234567890', title: 'Router inalámbrico de prueba con un título largo como los de la publicación' },
      ...(i === 1 ? [{ item_id: 'MLA1234567891', title: 'Placa de red de prueba' }] : []),
    ],
  })),
};

const CUPONES = { desde: '2026-12-01', hasta: '2026-12-21', agrupar: 'cupon', amount_seller: 0, amount_total: 0, ventas: 0, unidades: 0, grupos: [] };

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../../services/api', () => ({
  default: {
    get: vi.fn((url) =>
      Promise.resolve({
        data:
          url === '/ml-ads/cupones/campanias'
            ? CAMPAIGNS
            : url === '/ml-ads/cupones'
              ? CUPONES
              : url === '/ml-ads/cupones/pagados-ml'
                ? PAID_BY_ML
                : url === '/ml-ads/contributions'
                  ? CONTRIBUTIONS
                  : { campaigns: [] },
      }),
    ),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  },
}));

const SHOTS_DIR = import.meta.env.VITE_ML_ADS_SHOTS_DIR;
const shot = async (name, width, height) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
  const shell = document.querySelector('[data-shell]');
  await page.viewport(width, Math.max(height, shell.scrollHeight + 16));
  await page.screenshot({ path: `${SHOTS_DIR}/${name}-full.png`, element: shell });
  await page.viewport(width, height);
};

describe('ML Ads Cupones tab, coupon campaigns (visual)', () => {
  for (const [width, height] of [
    [1366, 768],
    [1920, 1080],
  ]) {
    for (const theme of ['light', 'dark']) {
      it(`keeps the campaigns table inside its card at ${width}px, ${theme}`, async () => {
        await page.viewport(width, height);
        setTheme(theme);
        document.body.style.background = 'var(--cf-bg-app)';
        const screen = await render(
          <div data-shell>
            <MemoryRouter initialEntries={['/ml-ads-aportes?tab=cupones']}>
              <Routes>
                <Route path="/ml-ads-aportes" element={<MlAds />} />
              </Routes>
            </MemoryRouter>
          </div>,
        );
        await expect.element(screen.getByText('TO TP-LINK NEW FOLL', { exact: true }).first()).toBeVisible();
        await expect.element(screen.getByText('Corte de ML: 21/12 11:26')).toBeVisible();

        for (const cell of document.querySelectorAll('section[aria-label="Campañas de cupón"] td[class*="num"]')) {
          expect(cell.scrollWidth).toBeLessThanOrEqual(cell.clientWidth + 1);
        }
        expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
        const card = document.querySelector('section[aria-label="Campañas de cupón"] table').parentElement;
        const cardBox = card.getBoundingClientRect();
        const buttons = [...card.querySelectorAll('button')].filter((b) => b.textContent === 'Aportes');
        expect(buttons.length).toBeGreaterThan(0);
        for (const button of buttons) {
          const box = button.getBoundingClientRect();
          expect(box.left).toBeGreaterThanOrEqual(cardBox.left);
          expect(box.right).toBeLessThanOrEqual(cardBox.right);
        }
        await shot(`cupones-campanias-${width}-${theme}`, width, height);
      });

      it(`opens a campaign's aportes detail at ${width}px, ${theme}`, async () => {
        await page.viewport(width, height);
        setTheme(theme);
        document.body.style.background = 'var(--cf-bg-app)';
        const screen = await render(
          <div data-shell>
            <MemoryRouter initialEntries={['/ml-ads-aportes?tab=cupones']}>
              <Routes>
                <Route path="/ml-ads-aportes" element={<MlAds />} />
              </Routes>
            </MemoryRouter>
          </div>,
        );
        await expect.element(screen.getByText('TO TP-LINK NEW FOLL', { exact: true }).first()).toBeVisible();
        await screen.getByRole('row', { name: /^TO TP-LINK NEW FOLL/ }).getByRole('button', { name: 'Aportes' }).click();
        await expect.element(screen.getByText('Aportes · TO TP-LINK NEW FOLL')).toBeVisible();
        await expect.element(screen.getByRole('button', { name: 'Editar' })).toBeVisible();
        await expect.element(screen.getByRole('button', { name: 'Agregar aporte' })).toBeVisible();
        if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/cupones-aportes-detalle-${width}-${theme}.png` });
      });

      it(`opens the sales of "Cupón pagado por ML" at ${width}px, ${theme}`, async () => {
        await page.viewport(width, height);
        setTheme(theme);
        document.body.style.background = 'var(--cf-bg-app)';
        const screen = await render(
          <div data-shell>
            <MemoryRouter initialEntries={['/ml-ads-aportes?tab=cupones']}>
              <Routes>
                <Route path="/ml-ads-aportes" element={<MlAds />} />
              </Routes>
            </MemoryRouter>
          </div>,
        );
        await screen.getByRole('button', { name: 'Cupón pagado por ML' }).click();
        await expect.element(screen.getByText('1–50 de 120 ventas')).toBeVisible();
        await expect.element(screen.getByRole('button', { name: 'Sin tienda (3)' })).toBeVisible();
        const table = document.querySelector('.modal-tesla table');
        const card = table.parentElement;
        expect(card.scrollWidth).toBeLessThanOrEqual(card.clientWidth + 1); // nothing hidden sideways
        for (const cell of table.querySelectorAll('td[class*="num"]')) {
          expect(cell.scrollWidth).toBeLessThanOrEqual(cell.clientWidth + 1);
        }
        if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/cupones-pagado-ml-${width}-${theme}.png` });
      });
    }
  }
});
