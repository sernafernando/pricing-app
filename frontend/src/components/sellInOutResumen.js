import { PPP_RATIO_KEYS } from '../hooks/useProductosOffsets';
import { formatEntero, formatMonto, formatNumero } from './sellIn/sellInFormat';

const PENDIENTE = 'pendiente';

/** The markup c/ SO in es-AR (`25,25 %`), on the PPP markups' scale (a ratio key is x100). */
function markupTexto(value, markupKey) {
  if (value === null || value === undefined) return null;
  return `${formatNumero(PPP_RATIO_KEYS.has(markupKey) ? value * 100 : value)} %`;
}

const montoTope = (monto, moneda) => `${moneda} ${formatNumero(monto)}`;

/**
 * Where a capped campaign stands (backend `TopeSellOut`, owner 2026-12-02 "c."): the units sold against a unit cap,
 * else what is left of a money cap. Several capped campaigns are named by id.
 */
function topeTexto(tope, conId) {
  const id = conId ? `#${tope.campana_id} ` : '';
  if (tope.tope_unidades !== null && tope.tope_unidades !== undefined) {
    return {
      texto: `${id}vendidas ${formatEntero(tope.vendidas)} / tope ${formatEntero(tope.tope_unidades)}`,
      title: `Campaña #${tope.campana_id}: quedan ${formatEntero(Math.max(tope.tope_unidades - tope.vendidas, 0))} u con sell out`,
    };
  }
  return {
    texto: `${id}quedan ${montoTope(tope.monto_restante ?? 0, tope.moneda)} de ${montoTope(tope.tope_monto, tope.moneda)}`,
    title: `Campaña #${tope.campana_id}: ${formatEntero(tope.vendidas)} u vendidas con sell out`,
  };
}

function sellOutTitle(sellOut) {
  if (sellOut.monto_unit === null || sellOut.monto_unit === undefined) {
    return 'Monto de sell out pendiente: falta el tipo de cambio o la base de la campaña';
  }
  const campanas = (sellOut.campana_ids ?? []).map((id) => `#${id}`).join(', ');
  return `Sell out por unidad: ${formatMonto(sellOut.monto_unit, 'ARS')} · Campañas: ${campanas}`;
}

/**
 * The "c/ SO" label, hover tooltip and capped-campaign rows for one markup key, shared by `SellInOutLine`
 * (normal rows) and `CeldaFina` / `TiendaTarjetas` (compact rows & phone cards). Returns `null` when there is
 * no sell out or no calculated markup (missing cost never coalesces to 0).
 */
export function sellOutResumen(sellInOut, markupKey) {
  const sellOut = sellInOut?.sell_out ?? null;
  if (!sellOut) return null;

  const sinMonto = sellOut.monto_unit === null || sellOut.monto_unit === undefined;
  const valor = sinMonto ? null : markupTexto(sellInOut.markups_sell_in_out?.[markupKey], markupKey);
  if (valor === null && !sinMonto) return null;

  const rawTopes = sellOut.topes ?? [];
  const topes = rawTopes.map((tope) => ({
    campana_id: tope.campana_id,
    ...topeTexto(tope, rawTopes.length > 1),
  }));

  return {
    texto: `c/ SO: ${valor ?? PENDIENTE}`,
    title: sellOutTitle(sellOut),
    topes,
  };
}
