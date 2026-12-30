/**
 * The KPI cards of Métricas with a real month's amounts -- the real component and CSS, real Chromium. Every amount
 * is shown whole, on one line and inside its card's padding (owner, on Operaciones por fuera: the totals went past the
 * border), at the widths operators use, with the sidebar open or collapsed, and in every channel.
 *
 * Screenshots (a DEV aid, never a committed baseline) only when `VITE_METRICAS_SHOTS_DIR` is set.
 */
import { describe, it, expect } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import MetricasKpiStrip from '../../components/metricasMl/MetricasKpiStrip';
import AuditoriaValorStock from '../../components/metricasMl/auditoria/AuditoriaValorStock';
import { ADS_KPIS } from '../../components/metricasMl/adsFixtures';
import { BOARD_RESPONSE } from './metricasMlFixtures';
import { stockAuditResponse } from './stockAuditFixtures';
import { FUERA_BOARD_RESPONSE, TODO_BOARD_RESPONSE } from './metricasMlCanalFixtures';

// Each month adds up: total c/ SO = total + sell out; with coupons = that + aportes; a cargo nuestro = cost - aportes.
const MONTHS = {
  'cientos-de-millones': { gross: 984920450, total: 118926991.24, sellOut: 19225976.6, aportes: 6309169.03, cost: 560000000, markups: [21.2, 24.7, 25.8] },
  negativo: { gross: 104539669.72, total: -12926991.24, sellOut: 1225976.6, aportes: 309169.03, cost: 110000000, markups: [-11.8, -10.6, -10.4] },
  limite: { gross: 2984920450, total: -326926991.24, sellOut: 101225976.6, aportes: 6309169.03, cost: 3100000000, markups: [-10.5, -7.3, -7.1] },
};
const A_CARGO = 107965.92;

const kpisOf = (base, { gross, total, sellOut, cost, markups }) => ({
  ...base,
  gross: { ...base.gross, value: gross },
  ticket: { ...base.ticket, value: 1292829.91 },
  total_gauss: { ...base.total_gauss, value: total },
  markup: { ...base.markup, value: markups[0] },
  sell_in_out: { ...base.sell_in_out, sell_out: sellOut, costo: cost, total_gauss: total + sellOut, markup_pct: markups[1] },
});
const withCoupons = (kpis, { total, sellOut, aportes, markups }) => ({
  ...kpis,
  cupones: {
    cupon_aportes: aportes,
    cupon_costo: aportes + A_CARGO,
    a_cargo_nuestro: A_CARGO,
    total_gauss: total + sellOut + aportes,
    markup_pct: markups[2],
    total_gauss_delta_pct: 1234.5,
    markup_delta_pp: 12.4,
  },
});

const VIEWS = {
  ml: { canal: 'ml', kpis: (month) => withCoupons(kpisOf(BOARD_RESPONSE.kpis, month), month) },
  // Eight cards: the TP costs on; and the ads subtracted, with the figure as it was.
  'ml-tp-ads': {
    canal: 'ml',
    kpis: (month) => ({
      ...withCoupons(kpisOf(BOARD_RESPONSE.kpis, month), month),
      ads: ADS_KPIS,
      total_tp: { value: month.total, incompletos: 26, con_cupones: month.total + month.aportes },
    }),
  },
  // The TP-Link user's: its own total and markup with coupons, no sell out.
  'tp-solo': {
    canal: 'ml',
    tpSolo: true,
    kpis: (month) => {
      const { total_gauss: _gauss, sell_in_out: _sell, cupones: _cupones, ...own } = kpisOf(BOARD_RESPONSE.kpis, month);
      return {
        ...own,
        costo_tp: month.cost,
        total_tp: { value: month.total, incompletos: 26, con_cupones: month.total + month.aportes },
        cupones_tp: { cupon_aportes: month.aportes, a_cargo_nuestro: A_CARGO, markup_pct: month.markups[1], markup_delta_pp: 12.4 },
      };
    },
  },
  todo: {
    canal: 'todo',
    kpis: (month) => ({
      ...withCoupons(kpisOf(TODO_BOARD_RESPONSE.kpis, month), month),
      por_canal: {
        ml: { units: 13412, gross: month.gross * 0.6, margin: month.total * 0.6, markup_pct: 21.6 },
        fuera: { units: 1240, gross: month.gross * 0.4, margin: month.total * 0.4, markup_pct: 19.8 },
      },
    }),
  },
  fuera: {
    canal: 'fuera',
    kpis: (month) => ({
      ...kpisOf(FUERA_BOARD_RESPONSE.kpis, month),
      fuera: {
        ...FUERA_BOARD_RESPONSE.kpis.fuera,
        otro_costo: { ...FUERA_BOARD_RESPONSE.kpis.fuera.otro_costo, margin: month.total * 0.9 },
        sin_producto: { lineas: 1234, monto: month.gross * 0.1 },
      },
    }),
  },
};

const SIZES = [
  { width: 1366, height: 768, sidebar: 'open' },
  { width: 1366, height: 768, sidebar: 'collapsed' },
  { width: 1440, height: 900, sidebar: 'open' },
  { width: 1920, height: 1080, sidebar: 'open' },
  { width: 1024, height: 768, sidebar: 'collapsed' },
  { width: 390, height: 844, sidebar: 'none' },
];
const LEFT = { open: 'calc(var(--cf-sidebar-width-expanded) + 24px)', collapsed: 'calc(var(--cf-sidebar-width-collapsed) + 24px)', none: '12px' };
const SHOTS_DIR = import.meta.env.VITE_METRICAS_SHOTS_DIR;

const FIGURES = '[data-money], [data-kpi-value], [data-split] > *, [data-testid="kpi-con-sell-out"] > *, [class*="delta"], [class*="warn"]';

/** The figures broken in lines or past their card's padding, as "text (px over)". */
const cut = (strip) =>
  [...strip.querySelectorAll(FIGURES)].flatMap((el) => {
    const card = el.closest('div[class*="card"]');
    const box = card.getBoundingClientRect();
    const { paddingLeft, paddingRight } = getComputedStyle(card);
    const { left, right } = el.getBoundingClientRect();
    const over = Math.max(right - (box.right - 1 - parseFloat(paddingRight)), box.left + 1 + parseFloat(paddingLeft) - left);
    const isAmount = el.matches('[data-money]');
    const range = document.createRange();
    range.selectNodeContents(el);
    const lines = new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size;
    return over > 0.5 || (isAmount && lines > 1) ? [`${el.textContent.trim()} (${over.toFixed(1)})`] : [];
  });

describe('Métricas KPI cards with a real month (visual)', () => {
  for (const [view, { canal, kpis, tpSolo = false }] of Object.entries(VIEWS)) {
    for (const [name, month] of Object.entries(MONTHS)) {
      it(`${view}, ${name}: every amount whole, on one line and inside its card`, async () => {
        setTheme('light');
        document.body.style.background = 'var(--cf-bg-app)';
        const problems = {};
        for (const { width, height, sidebar } of SIZES) {
          await page.viewport(width, height);
          const screen = await render(
            <div data-shell style={{ padding: `16px ${sidebar === 'none' ? 12 : 24}px 16px ${LEFT[sidebar]}` }}>
              <MetricasKpiStrip kpis={kpis(month)} canSeeMargin groupBy="product" canal={canal} tpSolo={tpSolo} />
            </div>,
          );
          const strip = document.querySelector('section[aria-label="Indicadores del período"]');
          const found = cut(strip);
          if (found.length) problems[`${width} ${sidebar}`] = found;
          // No card left alone in a second row: the rows differ by one card at most.
          const rows = Object.values(Object.groupBy([...strip.children], (card) => Math.round(card.getBoundingClientRect().top)));
          if (width >= 1280 && rows.length > 1) expect(rows[0].length - rows.at(-1).length).toBeLessThanOrEqual(1);
          if (SHOTS_DIR) {
            await page.screenshot({ path: `${SHOTS_DIR}/importes-${view}-${name}-${width}-${sidebar}.png`, element: document.querySelector('[data-shell]') });
          }
          screen.unmount();
        }
        expect(problems).toEqual({});
      });
    }
  }
});

// The stock audit draws its KPIs with the same cards.
describe('Auditoría de stock KPI cards with real amounts (visual)', () => {
  const VALUES = ['valor_erp', 'valor_full', 'valor_total', 'unidades', 'sin_publicacion_activa', 'promo'];

  it.each([
    ['all its cards', VALUES],
    ['one of them hidden', VALUES.slice(1)],
  ])('%s: every amount whole and inside its card, the rows even', async (_, shown) => {
    setTheme('light');
    const base = stockAuditResponse();
    const money = { usd: 12926991, ars: 18485597130, unidades: 1234567 };
    const data = {
      ...base,
      kpis: { ...base.kpis, erp: money, full: money, total: money, valor_sin_publicacion_activa: { usd: 1292699, ars: 1848559713 } },
    };
    for (const { width, height, sidebar } of SIZES) {
      await page.viewport(width, height);
      const screen = await render(
        <div style={{ padding: `16px ${sidebar === 'none' ? 12 : 24}px 16px ${LEFT[sidebar]}` }}>
          <AuditoriaValorStock audit={{ data, error: null, reload: () => {} }} isVisible={(id) => shown.includes(id)} />
        </div>,
      );
      const strip = document.querySelector('section[aria-label="Indicadores de la auditoría de stock"]');
      // The "USD · $" line under a count is two amounts and may break between them.
      expect(cut(strip).filter((text) => !text.includes(' · '))).toEqual([]);
      expect(strip.scrollWidth).toBeLessThanOrEqual(strip.clientWidth);
      if (width >= 1280) {
        const sizes = Object.values(Object.groupBy([...strip.children], (card) => Math.round(card.getBoundingClientRect().top))).map((row) => row.length);
        expect(Math.max(...sizes) - Math.min(...sizes)).toBeLessThanOrEqual(1);
      }
      screen.unmount();
    }
  });
});
