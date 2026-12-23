import { sellOutResumen } from './sellInOutResumen';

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
  const resumen = sellOutResumen(sellInOut, markupKey);
  if (!resumen) return null;

  return (
    <div className="sell-in-out-line">
      <span className="sell-in-out-line__item" title={resumen.title}>
        {resumen.texto}
      </span>
      {resumen.topes.map((tope) => (
        <span key={tope.campana_id} className="sell-in-out-line__item sell-in-out-line__tope" title={tope.title}>
          {tope.texto}
        </span>
      ))}
    </div>
  );
}
