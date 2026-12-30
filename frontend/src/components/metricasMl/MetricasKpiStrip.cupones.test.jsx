import { describe, it, expect } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import MetricasKpiStrip from './MetricasKpiStrip';
import { KpiGrid } from './mobile/MetricasPhone';
import { metricasKpiOptions } from './metricasKpiOptions';
import { BOARD_RESPONSE } from '../../test/visual/metricasMlFixtures';

// Owner (30/12): "Acá tendría que estar primero el markup con SO y Cupones sino parece perdida todo, lo mismo en el de
// total [...] sacalos de esa card ponelos en las que corresponde y dejá solo aportes y lo que cubrimos nosotros ahí."
const KPIS = BOARD_RESPONSE.kpis;
const { cupones: CUPONES, sell_in_out: SELL } = KPIS;
const NO_COUPONS = { cupon_aportes: 0, cupon_costo: 0, a_cargo_nuestro: null, total_gauss: SELL.total_gauss, markup_pct: SELL.markup_pct };
const NO_SELL_OUT = { ...SELL, sell_out: null, sell_out_pendientes: 0, sell_out_estimados: 0, total_gauss: null, markup_pct: null };
const cardOf = (label) => screen.getAllByText(label, { selector: 'span' })[0].closest('div[class*="card"]');
const strip = (kpis, canSeeMargin = true) => render(<MetricasKpiStrip kpis={kpis} canSeeMargin={canSeeMargin} groupBy="product" />);

describe('MetricasKpiStrip: the figures with sell out and coupons go first', () => {
  it('Total Gauss: with both big, then c/ SO with the sell out next to it, then Sin SO', () => {
    strip(KPIS);

    const card = within(cardOf('Total Gauss'));
    expect(card.getByText('$ 15.710.900,60')).toHaveAttribute('data-kpi-value');
    expect(card.getByText('c/ SO y cupones')).toBeInTheDocument();
    expect(card.getByTestId('kpi-solo-sell-out')).toHaveTextContent('c/ SO: $ 15.300.900,60$ 1.180.000,50');
    expect(card.getByTestId('kpi-sin-sell-out')).toHaveTextContent(/^Sin SO: \$ 14\.120\.900,10$/);
    // The caveats of the sell out stay by it.
    expect(within(card.getByTestId('kpi-solo-sell-out')).getByTitle(/12 ventas/)).toBeInTheDocument();
  });

  it('Markup: with both big, then c/ SO, then Sin SO', () => {
    strip(KPIS);

    const card = within(cardOf('Markup promedio'));
    expect(card.getByText('24,0%')).toHaveAttribute('data-kpi-value');
    expect(card.getByText('c/ SO y cupones')).toBeInTheDocument();
    expect(card.getByTestId('kpi-solo-sell-out')).toHaveTextContent(/^c\/ SO: 23,4%$/);
    expect(card.getByTestId('kpi-sin-sell-out')).toHaveTextContent(/^Sin SO: 21,6%$/);
  });

  it('a markup that cannot be told c/ SO still says what the one with coupons adds', () => {
    strip({ ...KPIS, sell_in_out: { ...SELL, markup_pct: null } });

    const card = within(cardOf('Markup promedio'));
    expect(card.getByText('c/ SO y cupones')).toBeInTheDocument();
    expect(card.queryByTestId('kpi-solo-sell-out')).not.toBeInTheDocument();
    expect(card.getByTestId('kpi-sin-sell-out')).toHaveTextContent(/^Sin SO: 21,6%$/);
  });

  it('the numbers add up: c/ SO = sin SO + sell out; with coupons = c/ SO + aportes; markup = profit / cost', () => {
    expect(KPIS.total_gauss.value + SELL.sell_out).toBeCloseTo(SELL.total_gauss, 2);
    expect(SELL.total_gauss + CUPONES.cupon_aportes).toBeCloseTo(CUPONES.total_gauss, 2);
    for (const [profit, markup] of [
      [KPIS.total_gauss.value, KPIS.markup.value],
      [SELL.total_gauss, SELL.markup_pct],
      [CUPONES.total_gauss, CUPONES.markup_pct],
    ]) {
      expect((profit / SELL.costo) * 100).toBeCloseTo(markup, 1);
    }
  });

  it('the change is the one of the big figure, and no other is shown', () => {
    strip(KPIS);

    for (const [label, text] of [
      ['Total Gauss', '+1,7%'],
      ['Markup promedio', '-0,6 pp'],
    ]) {
      const deltas = cardOf(label).querySelectorAll('[class*="delta"][data-tone]');
      expect([...deltas].map((el) => el.textContent.replace(/^[▲▼] /, ''))).toEqual([text]);
      expect(deltas[0].closest('[data-testid]')).toHaveAttribute('data-testid', 'kpi-con-sell-out');
    }
  });

  it('shows no change, never the one of another figure, when the previous one is unknown', () => {
    strip({ ...KPIS, cupones: { ...CUPONES, total_gauss_delta_pct: null, markup_delta_pp: null } });

    for (const label of ['Total Gauss', 'Markup promedio']) {
      expect(cardOf(label).querySelector('[class*="delta"][data-tone]')).toBeNull();
    }
  });

  it.each([
    ['no coupons in the period', NO_COUPONS],
    ['por fuera, or who may not see them', null],
  ])('%s: c/ SO first, like before', (_, cupones) => {
    strip({ ...KPIS, cupones });

    const card = within(cardOf('Total Gauss'));
    expect(card.getByText('$ 15.300.900,60')).toHaveAttribute('data-kpi-value');
    expect(card.getByTestId('kpi-con-sell-out')).toHaveTextContent(/^c\/ SO\$ 1\.180\.000,50/);
    expect(card.getByTestId('kpi-sin-sell-out')).toHaveTextContent('Sin SO: $ 14.120.900,10');
    expect(within(cardOf('Markup promedio')).getByText('23,4%')).toHaveAttribute('data-kpi-value');
    expect(document.body.textContent).not.toMatch(/cupones/i);
  });

  it('without sell out: with the coupons first, and the small one never says "sin cupones" (they are taken off it)', () => {
    strip({ ...KPIS, sell_in_out: NO_SELL_OUT, cupones: { ...CUPONES, total_gauss: 14530900.1, markup_pct: 22.2 } });

    const card = within(cardOf('Total Gauss'));
    expect(card.getByText('$ 14.530.900,10')).toHaveAttribute('data-kpi-value');
    expect(card.getByText('c/ cupones')).toBeInTheDocument();
    expect(card.getByTestId('kpi-sin-sell-out')).toHaveTextContent(/^Sin aportes de cupón: \$ 14\.120\.900,10$/);
    expect(card.queryByTestId('kpi-solo-sell-out')).not.toBeInTheDocument();
  });
});

describe('MetricasKpiStrip: Cupones card', () => {
  // "si es negativo no aporta...": what is on us is told apart, and never taken off the total again.
  it.each([
    ['nobody pays them', { cupon_aportes: 0, a_cargo_nuestro: 500000 }, ['A cargo nuestro-$ 500.000,00'], '$ 15.300.900,60'],
    ['a part is paid', { cupon_aportes: 410000, a_cargo_nuestro: 90000 }, ['Aportes$ 410.000,00', 'A cargo nuestro-$ 90.000,00'], '$ 15.710.900,60'],
    ['all is paid', { cupon_aportes: 410000, a_cargo_nuestro: null }, ['Aportes$ 410.000,00'], '$ 15.710.900,60'],
  ])('has only who pays them, when %s', (_, figures, lines, total) => {
    strip({ ...KPIS, cupones: { ...CUPONES, ...figures, total_gauss: SELL.total_gauss + figures.cupon_aportes } });

    const card = cardOf('Cupones');
    expect([...card.querySelectorAll('[data-testid]')].map((line) => line.textContent)).toEqual(lines);
    expect(card.textContent).not.toMatch(/Total|Markup|%/);
    expect(within(cardOf('Total Gauss')).getByText(total, { selector: '[data-kpi-value]' })).toBeInTheDocument();
  });

  it('is in the strip and in Indicadores only with coupons and the profit view', () => {
    const ids = (kpis, canSeeMargin = true) => metricasKpiOptions(kpis, { canSeeMargin, groupBy: 'product' }).map((o) => o.id);
    expect(ids(KPIS)).toContain('cupones');
    expect(ids({ ...KPIS, cupones: NO_COUPONS })).not.toContain('cupones');
    expect(ids({ ...KPIS, cupones: null })).not.toContain('cupones');
    expect(ids(KPIS, false)).not.toContain('cupones');

    strip({ ...KPIS, cupones: NO_COUPONS });
    expect(screen.queryByText('Cupones')).not.toBeInTheDocument();
  });

  it('hiding it leaves the total and the markup with coupons first', () => {
    render(<MetricasKpiStrip kpis={KPIS} canSeeMargin groupBy="product" isVisible={(id) => id !== 'cupones'} />);

    expect(screen.queryByText('Aportes')).not.toBeInTheDocument();
    expect(within(cardOf('Total Gauss')).getByText('$ 15.710.900,60')).toHaveAttribute('data-kpi-value');
  });
});

describe('the phone cards', () => {
  const grid = (props) => render(<KpiGrid canSeeMargin noun="Productos" grossLabel="Facturado" isVisible={() => true} {...props} />);
  const phoneCard = (label) => screen.getByText(label).parentElement.textContent;

  it('show the same big figures, say what they add, and compare that figure', () => {
    grid({ kpis: KPIS });

    expect(phoneCard('Total Gauss')).toMatch(/^Total Gauss\$ 15,7 M.*c\/ SO y cupones.*\+1,7%$/);
    expect(phoneCard('Markup promedio')).toMatch(/^Markup promedio24,0%c\/ SO y cupones.*-0,6 pp$/);
  });

  it('without coupons are the ones of before', () => {
    grid({ kpis: { ...KPIS, cupones: null } });

    expect(phoneCard('Total Gauss')).toMatch(/^Total Gauss\$ 14,1 M.*-2,3%$/);
    expect(phoneCard('Markup promedio')).toMatch(/^Markup promedio21,6%.*-1,4 pp$/);
  });

  it('for a TP-Link user add the coupons, with no "TP" nor sell out', () => {
    const { total_gauss: _gauss, sell_in_out: _sell, cupones: _cupones, ...own } = KPIS;
    grid({
      kpis: {
        ...own,
        total_tp: { value: 3125400.5, incompletos: 0, con_cupones: 3425400.5 },
        cupones_tp: { cupon_aportes: 300000, a_cargo_nuestro: null, markup_pct: 25.1, markup_delta_pp: 3.2 },
      },
      tpSolo: true,
    });

    expect(phoneCard('Total')).toMatch(/^Total\$ 3,4 M.*c\/ cupones$/);
    expect(phoneCard('Markup')).toMatch(/^Markup25,1%c\/ cupones.*\+3,2 pp$/);
    expect(document.body.textContent).not.toMatch(/TP|SO\b/);
  });
});
