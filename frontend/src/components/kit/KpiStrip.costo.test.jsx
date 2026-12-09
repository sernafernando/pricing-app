/**
 * The weighted markup without `productos.ver_costos` (#2496): `GET /sales/kpis` sends it null, and the strip shows
 * it hidden (***), never as an unknown "—" or a 0%.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

const permisos = { verCostos: true };
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => codigo === 'productos.ver_costos' && permisos.verCostos }),
}));

import KpiStrip from './KpiStrip';

const kpi = (markup) => ({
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
  markup_weighted_pct: markup,
  recalculating_count: 0,
  pending_count: 0,
  failed_count: 0,
  markup_skipped_count: 0,
  excluded_non_money_orders_count: 0,
  excluded_non_money_ars: 0,
  worker_alive: true,
  excluded_by_toggle: { a_revisar: 0, en_disputa: 0, mixta: 0, provisorio: 0 },
  effective_switches: {},
});

beforeEach(() => {
  permisos.verCostos = true;
});

describe('KpiStrip, weighted markup and productos.ver_costos', () => {
  it('hides the weighted markup as *** without the permission', () => {
    permisos.verCostos = false;
    render(<KpiStrip kpi={kpi(null)} loading={false} error={null} />);
    expect(screen.getByText('Markup promedio').parentElement).toHaveTextContent('***');
  });

  it('shows the weighted markup with the permission', () => {
    render(<KpiStrip kpi={kpi(26.3)} loading={false} error={null} />);
    expect(screen.getByText('Markup promedio').parentElement).toHaveTextContent('26,3');
    expect(screen.queryByText('***')).not.toBeInTheDocument();
  });
});
