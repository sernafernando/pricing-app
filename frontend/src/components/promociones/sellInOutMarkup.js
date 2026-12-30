import { SIN_SO } from '../publicacionesMl/costosTp';

export const SELL_IN_OUT_LABEL = 'c/ SO';

/** What a promo without `markup_sell_in_out` says, by the backend's `sell_out_estado` (only over the Costo TP). */
export const SIN_VALOR = {
  sin_sell_out: SIN_SO,
  pendiente: { label: 'c/ SO Pendiente', title: 'Falta el tipo de cambio o la base para calcular el markup con sell out' },
};

export function isSellInOutShown(value) {
  return value !== null && value !== undefined && Number.isFinite(Number(value));
}

export function formatSellInOutPct(value) {
  return `${Number(value).toFixed(1)}%`;
}

/**
 * The text form of the backend's `markup_sell_in_out` next to a promo markup rendered as text
 * (" · c/ SO 12.3%"); when it sent none, why (`estado`) or ''.
 */
export function sellInOutText(value, format = formatSellInOutPct, estado = null) {
  if (isSellInOutShown(value)) return ` · ${SELL_IN_OUT_LABEL} ${format(value)}`;
  return SIN_VALOR[estado] ? ` · ${SIN_VALOR[estado].label}` : '';
}
