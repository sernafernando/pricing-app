import { describe, it, expect } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import MetricasKpiStrip from './MetricasKpiStrip';
import { metricasKpiOptions } from './metricasKpiOptions';
import { BOARD_RESPONSE } from '../../test/visual/metricasMlFixtures';

// The board's KPIs with every toggle off (no publicidad, no "Costos TP"); each test sets its own sell figures.
// No coupons in the period: with them the big figure adds them too (`MetricasKpiStrip.cupones.test.jsx`).
const OFF = { ...BOARD_RESPONSE.kpis, cupones: null };
// Costo SI T3 D1: the cost is costo SI; the sell out is added to the profit ("c/ SO"), no sell in.
// The figures add up like the backend's: 14.120.900,10 + 1.180.000,50 = 15.300.900,60, and 23,4% of the cost.
const SELL = { ...OFF.sell_in_out, sell_out_pendientes: 0, sell_out_estimados: 0 };
const EMPTY = { ...SELL, sell_out: null, total_gauss: null, markup_pct: null };
const cardOf = (label) => screen.getByText(label, { selector: 'span' }).closest('div[class*="card"]');
const strip = (kpis, canSeeMargin = true) => render(<MetricasKpiStrip kpis={kpis} canSeeMargin={canSeeMargin} groupBy="product" />);

describe('MetricasKpiStrip with sell out c/ SO', () => {
  // metricas-auditoria S9 (owner: "que el número que se vea sea primero el con sell out y en chico esté el sin sell
  // out, al revés de ahora"): the big figure adds the sell out, the one without it goes small underneath.
  it('shows Total Gauss and markup c/ SO big, and the figures without them small underneath', () => {
    strip({ ...OFF, sell_in_out: SELL });

    const tg = within(cardOf('Total Gauss'));
    expect(tg.getByText('$ 15.300.900,60')).toHaveAttribute('data-kpi-value');
    expect(tg.getByTestId('kpi-con-sell-out')).toHaveTextContent('c/ SO');
    expect(tg.getByTestId('kpi-sin-sell-out')).toHaveTextContent('Sin SO: $ 14.120.900,10');
    const markup = within(cardOf('Markup promedio'));
    expect(markup.getByText('23,4%')).toHaveAttribute('data-kpi-value');
    expect(markup.getByTestId('kpi-sin-sell-out')).toHaveTextContent(/^Sin SO: /);
  });

  it('without a sell out keeps the figure of always, big and alone', () => {
    strip({ ...OFF, sell_in_out: EMPTY });

    expect(within(cardOf('Total Gauss')).getByText('$ 14.120.900,10')).toHaveAttribute('data-kpi-value');
    expect(screen.queryByTestId('kpi-sin-sell-out')).not.toBeInTheDocument();
    expect(screen.queryByTestId('kpi-con-sell-out')).not.toBeInTheDocument();
  });

  it('warns how many sales still have a sell out without its rate', () => {
    strip({ ...OFF, sell_in_out: { ...SELL, sell_out_pendientes: 3 } });

    expect(within(cardOf('Total Gauss')).getByTitle('3 ventas con sell out en dólares sin tipo de cambio: no se suman')).toBeInTheDocument();
  });

  it("keeps Total Gauss' ⚠ and ≈ flags in one block apart from the amount, so ≈ never wraps alone", () => {
    strip({ ...OFF, sell_in_out: { ...SELL, sell_out_pendientes: 12, sell_out_estimados: 3 } });

    const card = within(cardOf('Total Gauss'));
    const pending = card.getByTitle('12 ventas con sell out en dólares sin tipo de cambio: no se suman');
    const estimated = card.getByTitle('3 ventas con tipo de cambio estimado');
    const amount = card.getByText('$ 15.300.900,60');
    expect(pending.parentElement).toBe(estimated.parentElement);
    expect(estimated.parentElement).not.toBe(amount.parentElement);
    expect(estimated.parentElement.className).toMatch(/sellFlags/);
  });

  // Owner (30/12): "la card me parece al pedo, el sell out puede estar chiquito al lado del c/SO del total, a método
  // informativo incluso con un badge".
  it("shows the period's sell out as a neutral badge next to the c/ SO mark of Total Gauss, and only there", () => {
    strip({ ...OFF, sell_in_out: SELL });

    const mark = within(cardOf('Total Gauss')).getByTestId('kpi-con-sell-out');
    expect(mark).toHaveTextContent(/^c\/ SO\$ 1\.180\.000,50$/);
    const badge = within(mark).getByTestId('kpi-sell-out');
    expect(badge).toHaveAttribute('title', 'Sell out del período');
    // Informative: never the green or red of a variation.
    expect(badge).not.toHaveAttribute('data-tone');
    expect(within(cardOf('Markup promedio')).getByTestId('kpi-con-sell-out')).toHaveTextContent(/^c\/ SO$/);
    expect(screen.getAllByTestId('kpi-sell-out')).toHaveLength(1);
  });

  it('has no Sell out card nor its Costo, and does not offer it in Indicadores', () => {
    strip({ ...OFF, sell_in_out: SELL });

    expect(screen.queryByText('Sell out', { selector: 'span' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('kpi-costo')).not.toBeInTheDocument();
    expect(metricasKpiOptions({ ...OFF, sell_in_out: SELL }, { canSeeMargin: true, groupBy: 'product' }).map((o) => o.id)).not.toContain('sell_in_out');
  });

  it('with only pending sell outs (no known amount yet) keeps the notice and shows no "$ 0" badge', () => {
    strip({ ...OFF, sell_in_out: { ...SELL, sell_out: 0, sell_out_pendientes: 2, total_gauss: OFF.total_gauss.value, markup_pct: OFF.markup.value } });

    const card = within(cardOf('Total Gauss'));
    expect(card.getByTitle('2 ventas con sell out en dólares sin tipo de cambio: no se suman')).toBeInTheDocument();
    expect(card.queryByTestId('kpi-sell-out')).not.toBeInTheDocument();
  });

  it('flags how many sales add a sell out on an estimated rate, like the rows do (audit A5)', () => {
    strip({ ...OFF, sell_in_out: { ...SELL, sell_out_estimados: 3 } });

    const estimated = '3 ventas con tipo de cambio estimado';
    expect(within(cardOf('Total Gauss')).getByTitle(estimated)).toHaveTextContent('≈ 3');
  });

  it('shows both flags side by side when some sell outs lack a rate and others use an estimate', () => {
    strip({ ...OFF, sell_in_out: { ...SELL, sell_out_pendientes: 2, sell_out_estimados: 3 } });

    const sellOut = cardOf('Total Gauss');
    expect(within(sellOut).getByTitle('2 ventas con sell out en dólares sin tipo de cambio: no se suman')).toHaveTextContent('2');
    expect(within(sellOut).getByTitle('3 ventas con tipo de cambio estimado')).toHaveTextContent('≈ 3');
  });

  it('shows no estimated-rate flag when every sell out has its final rate', () => {
    strip({ ...OFF, sell_in_out: SELL });

    expect(screen.queryByText(/≈/)).not.toBeInTheDocument();
  });

  it('shows nothing of it when no sale in the period has a sell out', () => {
    strip({ ...OFF, sell_in_out: EMPTY });

    expect(screen.queryByTestId('kpi-sin-sell-out')).not.toBeInTheDocument();
  });

  it('shows no amount when no sale in the period has a sell out, nor without the profit view', () => {
    const { unmount } = strip({ ...OFF, sell_in_out: EMPTY });
    expect(screen.queryByTestId('kpi-sell-out')).not.toBeInTheDocument();
    unmount();

    strip({ ...OFF, sell_in_out: SELL }, false);
    expect(screen.queryByTestId('kpi-sell-out')).not.toBeInTheDocument();
    expect(screen.queryByText('$ 1.180.000,50')).not.toBeInTheDocument();
  });

  it('shows nothing of it without the figures', () => {
    strip({ ...OFF, sell_in_out: null });

    expect(screen.queryByTestId('kpi-sin-sell-out')).not.toBeInTheDocument();
  });
});
