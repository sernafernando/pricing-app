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
 * Subordinate companion line for the markup with sell out of a product today
 * (backend `sell_in_out`, sell-in-sell-out T9). Renders next to the PPP line
 * under the real cost/markup value, never replacing it.
 *
 * - `sellInOut` null/undefined, or no sell out → renders nothing: the row stays
 *   as it was. There is no sell in (costo SI T5 PR B; D1: markups are over
 *   costo SI and sell out adds to the sale's profit).
 * - The cost cell is `CostoCell` (S10b: one line, in the cost's currency).
 * - `markupKey`: the markup with sell out (`markups_sell_in_out`, labelled
 *   "c/ SO"), same keys and scale as the PPP markups.
 * - A sell out without rate/base shows as "pendiente", never as a made-up
 *   number. A key that was not recorded is omitted, never replaced by a
 *   sibling key.
 */
export default function SellInOutLine({ sellInOut, markupKey }) {
  const sellOut = sellInOut?.sell_out ?? null;
  if (!sellOut) return null;

  const sinMonto = sellOut.monto_unit === null || sellOut.monto_unit === undefined;
  const valor = sinMonto ? null : markupTexto(sellInOut.markups_sell_in_out?.[markupKey], markupKey);
  if (valor === null && !sinMonto) return null;
  const topes = sellOut.topes ?? [];

  return (
    <div className="sell-in-out-line">
      <span className="sell-in-out-line__item" title={sellOutTitle(sellOut)}>
        {`c/ SO: ${valor ?? PENDIENTE}`}
      </span>
      {topes.map((tope) => {
        const { texto, title } = topeTexto(tope, topes.length > 1);
        return (
          <span key={tope.campana_id} className="sell-in-out-line__item sell-in-out-line__tope" title={title}>
            {texto}
          </span>
        );
      })}
    </div>
  );
}
