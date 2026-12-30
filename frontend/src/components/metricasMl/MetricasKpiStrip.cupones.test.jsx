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
    // Owner (30/12): no "coupons we paid" line, it would read as a second subtraction.
    expect(card.getAllByText(/^(Total|Markup|Aportes|Ganancia|Cupones pagados)/)).toHaveLength(3);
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
