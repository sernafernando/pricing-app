import { describe, it, expect } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import MetricasKpiStrip from './MetricasKpiStrip';
import { metricasKpiOptions } from './metricasKpiOptions';
import { BOARD_RESPONSE } from '../../test/visual/metricasMlFixtures';

// ml-coupon-campaigns S5b: the period's coupon campaign aportes, added to Total Gauss (already net of the seller
// coupon), and the markup with them.
const OFF = BOARD_RESPONSE.kpis;
const CUPONES = OFF.cupones;
const cardOf = (label) => screen.getAllByText(label, { selector: 'span' })[0].closest('div[class*="card"]');
const strip = (kpis, canSeeMargin = true) => render(<MetricasKpiStrip kpis={kpis} canSeeMargin={canSeeMargin} groupBy="product" />);

describe('MetricasKpiStrip: Cupones card', () => {
  it('shows only the total with sell out and coupons, its markup and the aportes', () => {
    strip({ ...OFF, cupones: CUPONES });

    const card = within(cardOf('Cupones'));
    expect(card.getByTestId('kpi-ganancia-cupones')).toHaveTextContent('$ 15.710.900,60');
    expect(card.getByTestId('kpi-markup-cupones')).toHaveTextContent('24,0%');
    expect(card.getByTestId('kpi-aportes-cupones')).toHaveTextContent('$ 410.000,00');
    // The three totals add up: Total Gauss + sell out + aportes.
    expect(OFF.sell_in_out.total_gauss + CUPONES.cupon_aportes).toBeCloseTo(CUPONES.total_gauss, 2);
    expect(card.getByText('Total con sell out y cupones')).toBeInTheDocument();
    expect(card.getByText('Markup con sell out y cupones')).toBeInTheDocument();
    // Nothing on us: no line for it.
    expect(card.getAllByText(/^(Total|Markup|Aportes|Ganancia|Cupones|A cargo)/, { selector: '[class*="subtitle"]' })).toHaveLength(3);
  });

  // Owner (30/12): "si es negativo no aporta...". The total is the same sum in every case.
  it.each([
    ['nobody pays them', { cupon_aportes: 0, cupon_costo: 500000, a_cargo_nuestro: 500000 }, ['Cupones a cargo nuestro-$ 500.000,00']],
    [
      'a part is paid',
      { cupon_aportes: 410000, cupon_costo: 500000, a_cargo_nuestro: 90000 },
      ['Aportes de cupón$ 410.000,00', 'A cargo nuestro-$ 90.000,00'],
    ],
    ['all is paid', { cupon_aportes: 410000, cupon_costo: 410000, a_cargo_nuestro: null }, ['Aportes de cupón$ 410.000,00']],
    ['there are no coupons', { cupon_aportes: 0, cupon_costo: 0, a_cargo_nuestro: null }, []],
  ])('under the total, when %s', (_, figures, lines) => {
    const total = OFF.sell_in_out.total_gauss + figures.cupon_aportes;
    strip({ ...OFF, cupones: { total_gauss: total, markup_pct: 24, ...figures } });

    const card = within(cardOf('Cupones'));
    const shown = [...card.queryAllByTestId('kpi-aportes-cupones'), ...card.queryAllByTestId('kpi-a-cargo-cupones')];
    expect(shown.map((line) => line.textContent)).toEqual(lines);
    expect(card.getByTestId('kpi-ganancia-cupones')).toHaveTextContent(figures.cupon_aportes ? '$ 15.710.900,60' : '$ 15.300.900,60');
  });

  it('is not there without the figures nor without the profit view', () => {
    strip({ ...OFF, cupones: null });
    expect(screen.queryByTestId('kpi-ganancia-cupones')).not.toBeInTheDocument();
    expect(metricasKpiOptions({ ...OFF, cupones: CUPONES }, { canSeeMargin: false, groupBy: 'product' }).map((o) => o.id)).not.toContain('cupones');
  });

  it('can be hidden from the Indicadores picker', () => {
    const ids = metricasKpiOptions({ ...OFF, cupones: CUPONES }, { canSeeMargin: true, groupBy: 'product' }).map((o) => o.id);
    expect(ids).toContain('cupones');
  });
});
