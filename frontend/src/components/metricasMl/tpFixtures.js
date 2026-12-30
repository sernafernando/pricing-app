/**
 * The "Costos TP" answer of `GET /ml-metricas/board` (backend P4): the KPI strip's `kpis.total_tp` block and
 * the row fields `total_tp` / `tp_incompletos`, laid over the shared board fixture. Three kinds of rows: a
 * known Total TP, a known one with incomplete lines, and an unknown one (every TP line without a TP cost).
 */
import { BOARD_RESPONSE } from '../../test/visual/metricasMlFixtures';

export const TP_KPIS = { value: 3125400.5, incompletos: 3 };

const unit = (costo, gbp_list = false) => ({ costo, moneda: 'USD', gbp_list, tipo_cambio: 1500, costo_ars: costo * 1500 });
const ROW_TP = [
  { total_tp: 9850000.25, tp_incompletos: 0, tp_cost: { unit: unit(118.4), unit_read: true, period: 17760000, units: 100 } },
  { total_tp: 1240000, tp_incompletos: 2, tp_cost: { unit: unit(64.25, true), unit_read: true, period: 4336875, units: 47 } },
  { total_tp: null, tp_incompletos: 1, tp_cost: { unit: null, unit_read: true, period: null, units: 1 } },
];
const NO_TP_SALE = { total_tp: null, tp_incompletos: 0, tp_cost: { unit: null, unit_read: true, period: null, units: 0 } };

/** The board as the API answers it with `costos_tp=true`; rows past the third have no TP-store sale. */
export function withTp(board = BOARD_RESPONSE, kpi = TP_KPIS) {
  return {
    ...board,
    kpis: { ...board.kpis, total_tp: kpi },
    rows: board.rows.map((row, index) => ({ ...row, ...(ROW_TP[index] ?? NO_TP_SALE) })),
  };
}

const SOLO_DENY = new Set(['total_gauss', 'sell_in_out', 'cupones', 'costo_si', 'tp_cost']);
const dropGauss = (object) => Object.fromEntries(Object.entries(object).filter(([key]) => !SOLO_DENY.has(key)));

/** The board a `tplink.solo` user gets (backend P5b): TP costs forced on and every Gauss figure absent at any depth. */
export function withTpSolo(board = BOARD_RESPONSE) {
  const tp = withTp(board);
  return { ...tp, kpis: dropGauss(tp.kpis), rows: tp.rows.map(dropGauss) };
}
