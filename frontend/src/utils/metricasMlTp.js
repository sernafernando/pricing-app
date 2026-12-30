/**
 * "Costos TP" on the Métricas ML board (backend P4, `costos_tp`): the request param, the words the screen uses
 * and how a Total TP reads. Nothing here computes a TP figure -- the API does.
 */

import { formatUnits } from './metricasMlFormat';

export const TP_MARKUP_HINT = 'Usa el costo TP en las operaciones de la tienda TP-Link';

/** The one "Agrupado" dimension a `tplink.solo` user's board takes (backend P5b). */
export const TP_SOLO_DIMENSION = 'tienda';

/** A `tplink.solo` board refuses a Total Gauss sort (422): Total TP, which replaces it, takes its place. */
export function tpSoloSortKey(key, tpSolo) {
  return tpSolo && key === 'total_gauss' ? 'total_tp' : key;
}

/** The board's query for the toggle: absent while off, so the request is exactly the one made without it. */
export function tpRequestParams(on) {
  return on ? { costos_tp: true } : {};
}

const TP_OFF = 'Se desactivó "Costos TP".';
const TP_ERRORS = {
  403: `No tenés permiso para ver los costos TP. ${TP_OFF}`,
  503: `Los costos TP no están disponibles: no hay una tienda TP-Link configurada. ${TP_OFF}`,
};

/** The message for a status the TP view answers with (403 no profit view, 503 no TP store); `null` otherwise. */
export function tpErrorMessage(status) {
  return TP_ERRORS[status] ?? null;
}

/** The hover text of the "lines without a TP cost" count. */
export function tpIncompleteTitle(count, tpSolo = false) {
  if (tpSolo) return `${count} ${count === 1 ? 'venta' : 'ventas'} sin costo: el Total está incompleto`;
  return `${count} ${count === 1 ? 'venta' : 'ventas'} de la tienda TP-Link sin costo TP: el Total TP está incompleto`;
}

/**
 * How a Total TP reads: `complete`, `partial` (known, but some TP lines lack a TP cost), `incomplete` (unknown
 * because every TP line lacks it) or `none` (no TP-store sale at all). Unknown is never 0.
 */
export function tpCellState(value, incompletos) {
  const known = value !== null && value !== undefined;
  const missing = incompletos || 0;
  let kind = 'none';
  if (known) kind = missing > 0 ? 'partial' : 'complete';
  else if (missing > 0) kind = 'incomplete';
  return { known, incompletos: missing, kind };
}

/** What a row's period TP cost covers: the TP store's part of its units when it is not all of them, and its TP-store
 * sales without a TP cost, which it leaves out. */
export function tpPeriodNotes({ units, tp_incompletos: missing, tp_cost: figures }) {
  return [
    figures.units !== units && `${formatUnits(figures.units)} de ${formatUnits(units)} u. en tienda TP`,
    figures.period != null && missing > 0 && `${formatUnits(missing)} ${missing === 1 ? 'venta' : 'ventas'} sin costo TP`,
  ].filter(Boolean);
}
