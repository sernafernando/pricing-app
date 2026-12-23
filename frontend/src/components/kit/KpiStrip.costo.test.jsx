/**
 * The strip follows the server (#2496): when `GET /sales/kpis` flags `costo_oculto` (the set holds a list-cost sale,
 * user without `productos.ver_costos`), Total Gauss and Markup promedio show "***", never "—" or 0. Otherwise (a
 * costo SI set, or a permitted user) they render as usual.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import KpiStrip from './KpiStrip';

const kpi = (over) => ({
  groups_count: 1,
  orders_count: 1,
  gross_billed_ars: 1000,
  gross_billed_other: {},
  neto_sum: 800,
  neto_unknown_count: 0,
  total_gauss_sum: 400,
  total_gauss_ok_count: 1,
  total_gauss_provisional_count: 0,
  total_gauss_unresolved_count: 0,
  markup_weighted_pct: 26.3,
  recalculating_count: 0,
  pending_count: 0,
  failed_count: 0,
  markup_skipped_count: 0,
  excluded_non_money_orders_count: 0,
  excluded_non_money_ars: 0,
  worker_alive: true,
  excluded_by_toggle: { a_revisar: 0, en_disputa: 0, mixta: 0, provisorio: 0 },
  effective_switches: {},
  costo_oculto: false,
  ...over,
});

const card = (label) => screen.getByText(label).parentElement;

describe('KpiStrip and costo_oculto', () => {
  it('shows *** for Total Gauss and Markup promedio when the server hid them', () => {
    render(<KpiStrip kpi={kpi({ total_gauss_sum: null, markup_weighted_pct: null, costo_oculto: true })} loading={false} error={null} />);
    expect(card('Total Gauss')).toHaveTextContent('***');
    expect(card('Markup promedio')).toHaveTextContent('***');
    expect(card('Total Gauss')).not.toHaveTextContent('0,00');
  });

  it('renders both as usual when the server did not hide them', () => {
    render(<KpiStrip kpi={kpi({})} loading={false} error={null} />);
    expect(card('Total Gauss')).toHaveTextContent('400,00');
    expect(card('Markup promedio')).toHaveTextContent('26,3');
    expect(screen.queryByText('***')).not.toBeInTheDocument();
  });
});
