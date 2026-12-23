import { formatMoney } from '../../utils/formatMoney';
import { formatPct, formatUnits } from '../../utils/metricasMlFormat';

/** The board sort that ranks by `metric` (`/ml-metricas/board` `sort`). */
export function rankingSort(metric, { conSellOut = false, sinIva = false } = {}) {
  if (metric === 'gross') return sinIva ? 'gross_sin_iva' : 'gross';
  if (metric === 'total_gauss') return conSellOut ? 'total_gauss_sell' : 'total_gauss';
  if (metric === 'markup') return conSellOut ? 'markup_sell' : 'markup';
  return metric;
}

/** A brand's figure for `metric`, big first: `[main, secondary]` (secondary = without sell out, or null). */
export function rankingFigure(row, metric, { conSellOut = false, sinIva = false } = {}) {
  const sell = conSellOut ? row.sell_in_out : null;
  if (metric === 'gross') return [formatMoney(sinIva ? (row.gross_sin_iva ?? row.gross) : row.gross), null];
  if (metric === 'operations') return [formatUnits(row.operations), null];
  if (metric === 'units') return [formatUnits(row.units), null];
  if (metric === 'total_gauss') {
    if (sell?.total_gauss != null) return [formatMoney(sell.total_gauss), `Sin SO: ${formatMoney(row.total_gauss)}`];
    return [formatMoney(row.total_gauss), null];
  }
  if (sell?.markup_pct != null) return [formatPct(sell.markup_pct), `Sin SO: ${formatPct(row.markup_pct)}`];
  return [formatPct(row.markup_pct), null];
}
