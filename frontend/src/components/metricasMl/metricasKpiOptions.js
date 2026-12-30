import { couponsOf } from './kpiHeadlines';

export const nounOf = (groupBy) => ({ publication: 'Publicaciones', group: 'Grupos' }[groupBy] ?? 'Productos');

/**
 * The KPIs this viewer sees on the board right now, in the strip's order, for the "Indicadores" picker:
 * the strip's cards plus the ads block (`ads`, drawn by `AdsKpiBlock` while the ads are on).
 */
export function metricasKpiOptions(kpis, { canSeeMargin, groupBy, tpSolo = false }) {
  const tp = canSeeMargin && kpis?.total_tp != null;
  return [
    { id: 'units', label: 'Unidades vendidas' },
    { id: 'gross', label: 'Facturado bruto' },
    !tpSolo && { id: 'total_gauss', label: 'Total Gauss' },
    tp && { id: 'total_tp', label: tpSolo ? 'Total' : 'Total TP' },
    { id: 'markup', label: tpSolo ? 'Markup' : 'Markup promedio' },
    // Who pays the period's coupons (the backend sends them with the profit view only).
    couponsOf(kpis, canSeeMargin) && { id: 'cupones', label: 'Cupones' },
    { id: 'rows_with_sales', label: `${nounOf(groupBy)} con ventas` },
    { id: 'ageing', label: 'Ageing promedio' },
    canSeeMargin && kpis?.ads && { id: 'ads', label: 'Publicidad (ML Ads)' },
  ].filter(Boolean);
}
