/**
 * The content of Tienda's product cells, shared by today's table (`pages/Tienda.jsx`, which keeps its own `<td>`)
 * and the new one (`TiendaTabla`). Each cell takes the row (`p`) and, when it edits or reads page state, the
 * page's cell context (`ctx`, built once in `Tienda.jsx`): both tables render the same content and every write goes
 * through the same `useTiendaPricing` functions.
 */
import CostoCell from '../CostoCell';
import CostoSiCell from '../CostoSiCell';
import SellInOutLine from '../SellInOutLine';
import { tiendaSellInOutDe } from '../../utils/tiendaSellInOut';
import { Ban, CreditCard } from 'lucide-react';
import { formatCostoLista, getMarkupColor } from './tiendaCellUtils';

/** Description with the ML catalog badge (winner / price to win in its tooltip). */
export function DescripcionCell({ p }) {
  return (
    <>
      {p.descripcion}
      {p.has_catalog && p.catalog_status && (
        <span
          className="catalog-badge"
          style={{
            backgroundColor:
              p.catalog_status === 'winning' ? 'var(--success)' :
              p.catalog_status === 'sharing_first_place' ? 'var(--info)' :
              p.catalog_status === 'competing' ? 'var(--warning)' :
              'var(--text-secondary)'
          }}
          title={
            p.catalog_status === 'winning' && p.catalog_winner_price ?
              `Ganando a $${p.catalog_winner_price.toFixed(2)}` :
            p.catalog_status === 'competing' && p.catalog_price_to_win ?
              `Precio para ganar: $${p.catalog_price_to_win.toFixed(2)}` :
            p.catalog_status === 'sharing_first_place' && p.catalog_winner_price ?
              `Empatando a $${p.catalog_winner_price.toFixed(2)}` :
            ''
          }
        >
          {p.catalog_status === 'winning' ? '🏆' :
           p.catalog_status === 'sharing_first_place' ? '🤝' :
           p.catalog_status === 'competing' ? '⚠️' :
           ''}
        </span>
      )}
    </>
  );
}

/** The list cost in its own currency, "-" without one. */
export function CostoListaCell({ p }) {
  return (
    <>
      {p.costo === null || p.costo === undefined ? (
        <span className="text-muted">-</span>
      ) : (
        <CostoCell monto={p.costo} moneda={p.moneda_costo} format={formatCostoLista} />
      )}
    </>
  );
}

/** The costo SI: "lista" tag, "—", tooltip with date and exchange rate. */
export function CostoSiListaCell({ p }) {
  return (
    <>
      <CostoSiCell costoSi={p.costo_si} format={formatCostoLista} />
    </>
  );
}

/** Precio Clásica (read only): price, markup, c/ SO and the Rebate summary. */
export function ClasicaCell({ p }) {
  return (
    <>
      {/* Precio solo lectura en Tienda */}
      <div>
        <div>
          {p.precio_lista_ml ? `$${p.precio_lista_ml.toLocaleString('es-AR')}` : 'Sin precio'}
        </div>
        {p.markup !== null && p.markup !== undefined && (
          <div className="markup-display" style={{ color: getMarkupColor(p.markup) }}>
            {p.markup.toFixed(2)}%
          </div>
        )}
        <SellInOutLine sellInOut={tiendaSellInOutDe(p.sell_in_out, 'clasica')} markupKey="clasica" />
        {/* A price without a known cost: its markup is unknown, never a figure (§7). */}
        {(p.markup === null || p.markup === undefined) && p.precio_lista_ml ? (
          <div className="markup-display text-muted" title="Sin costo en pesos: no se calcula el markup">
            —
          </div>
        ) : null}
        {/* Resumen de la columna Rebate (solo lectura) */}
        {p.participa_rebate && p.precio_rebate ? (
          <div className="clasica-rebate-resumen">
            <span className="clasica-rebate-label">Rebate</span>
            <div className="rebate-price">
              ${p.precio_rebate.toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </div>
            {p.markup_rebate !== null && p.markup_rebate !== undefined && (
              <div className="markup-display" style={{ color: getMarkupColor(p.markup_rebate) }}>
                {p.markup_rebate.toFixed(2)}%
              </div>
            )}
            <SellInOutLine sellInOut={tiendaSellInOutDe(p.sell_in_out, 'rebate')} markupKey="rebate" />
            <div className={`clasica-out-of-cards ${p.out_of_cards ? 'is-out' : 'is-in'}`}>
              {p.out_of_cards ? <Ban size={12} aria-hidden="true" /> : <CreditCard size={12} aria-hidden="true" />}
              <span>{p.out_of_cards ? 'Out of Cards' : 'En cards'}</span>
            </div>
          </div>
        ) : null}
      </div>
    </>
  );
}

/** Web Tarjeta: Web Transf. plus the card markup. */
export function WebTarjetaCell({ p, ctx }) {
  const {
    markupWebTarjeta,
  } = ctx;
  return (
    <>
      {p.precio_web_transferencia && markupWebTarjeta > 0 ? (
        <div className="web-tarjeta-info">
          <div className="web-tarjeta-precio">
            ${(p.precio_web_transferencia * (1 + markupWebTarjeta / 100)).toLocaleString('es-AR', { minimumFractionDigits: 0, maximumFractionDigits: 0 })}
          </div>
          <div className="web-tarjeta-markup">
            +{markupWebTarjeta}%
          </div>
        </div>
      ) : p.precio_web_transferencia ? (
        <div className="web-tarjeta-info">
          <div className="web-tarjeta-precio">
            ${p.precio_web_transferencia.toLocaleString('es-AR', { minimumFractionDigits: 0, maximumFractionDigits: 0 })}
          </div>
          <div className="web-tarjeta-markup text-muted">
            Sin markup
          </div>
        </div>
      ) : (
        <span className="text-muted">-</span>
      )}
    </>
  );
}

/** One instalment column (`cuotas` = '3' | '6' | '9' | '12'): price, markup, c/ SO and its inline edit. */
export function CuotaCell({ p, ctx, cuotas }) {
  const {
    puedeEditar, editandoCuota, setEditandoCuota, cuotaTemp, setCuotaTemp, guardarCuota, iniciarEdicionCuota,
  } = ctx;
  const precio = p[`precio_${cuotas}_cuotas`];
  const markup = p[`markup_${cuotas}_cuotas`];
  const sellOutKey = `cuota_clasica_${cuotas}`;
  return editandoCuota?.item_id === p.item_id && editandoCuota?.tipo === cuotas ? (
    <div className="inline-edit">
      <input
        type="text"
        inputMode="decimal"
        value={cuotaTemp}
        onChange={(e) => setCuotaTemp(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            guardarCuota(p.item_id, cuotas);
          }
        }}
        onFocus={(e) => e.target.select()}
        autoFocus
      />
      <button onClick={() => guardarCuota(p.item_id, cuotas)}>✓</button>
      <button onClick={() => setEditandoCuota(null)}>✗</button>
    </div>
  ) : (
    <div onClick={() => puedeEditar && iniciarEdicionCuota(p, cuotas)}>
      <div className={puedeEditar ? 'editable-field' : ''}>
        {precio ? `$${precio.toLocaleString('es-AR')}` : '-'}
      </div>
      {markup !== null && markup !== undefined && (
        <div className="markup-display" style={{ color: getMarkupColor(markup) }}>
          {markup.toFixed(2)}%
        </div>
      )}
      <SellInOutLine sellInOut={tiendaSellInOutDe(p.sell_in_out, sellOutKey)} markupKey={sellOutKey} />
    </div>
  );
}
