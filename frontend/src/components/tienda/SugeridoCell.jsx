import SellInOutLine from '../SellInOutLine';
import { sellOutResumen } from '../sellInOutResumen';
import { tiendaSellInOutDe } from '../../utils/tiendaSellInOut';
import { costoSiArs } from '../../utils/tiendaGremio';
import { getMarkupColor } from './tiendaCellUtils';
import { CeldaFina } from './CeldaFina';

/** Whether Sugerido is shown in dollars: its toggle is on and there is a dollar of the day to convert with. */
export const sugeridoEnUsd = ({ vistaModoPrecioSugeridoUSD, dolarVenta }) => Boolean(vistaModoPrecioSugeridoUSD && dolarVenta);

/** The Sugerido amount in the currency of its toggle: dollars at the page's dollar, as Gremio shows them, or pesos.
 * Without a dollar it stays in pesos; a missing amount is a dash, never "U$S 0,00". */
export function montoSugerido(valor, { vistaModoPrecioSugeridoUSD, dolarVenta }) {
  if (valor == null) return '—';
  if (vistaModoPrecioSugeridoUSD && dolarVenta) {
    return `U$S ${(valor / dolarVenta).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }
  return `$ ${valor?.toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

/** "Filas finas": price without IVA (ARS or USD), total markup and c/ SO; c/IVA, the "(+x%)" and caps in the tooltip. */
function SugeridoFina({ p, ctx }) {
  const { puedeEditarMarkupSugerido, iniciarEdicionMarkupSugerido } = ctx;
  if (!p.precio_sugerido_sin_iva) {
    return (
      <CeldaFina detalle={[costoSiArs(p) == null ? 'Sin costo en pesos: no se calcula' : 'Sin config']}>
        <span className="text-muted">—</span>
      </CeldaFina>
    );
  }
  const individual = p.markup_sugerido_valor !== null && p.markup_sugerido_valor !== undefined;
  return (
    <CeldaFina
      markup={p.markup_sugerido_total}
      decimales={1}
      sellOut={sellOutResumen(tiendaSellInOutDe(p.sell_in_out, 'sugerido'), 'sugerido')}
      editable={puedeEditarMarkupSugerido}
      onClick={puedeEditarMarkupSugerido ? () => iniciarEdicionMarkupSugerido(p) : undefined}
      detalle={[
        `${montoSugerido(p.precio_sugerido_con_iva, ctx)} c/IVA`,
        individual && `Markup sugerido: +${p.markup_sugerido_valor}%${p.markup_sugerido_origen === 'producto' ? ' (individual)' : ''}`,
        puedeEditarMarkupSugerido && (individual ? 'Clic para editar markup sugerido' : 'Clic para agregar markup sugerido individual'),
      ]}
    >
      {montoSugerido(p.precio_sugerido_sin_iva, ctx)}
    </CeldaFina>
  );
}

/** Precio Sugerido (ARS/USD): without/with IVA, total markup, the inline "(+x%)" markup edit and c/ SO. */
export function SugeridoCell({ p, ctx }) {
  const {
    puedeEditarMarkupSugerido, editandoMarkupSugerido, setEditandoMarkupSugerido, markupSugeridoTemp, setMarkupSugeridoTemp, iniciarEdicionMarkupSugerido, guardarMarkupSugerido, densa,
  } = ctx;
  if (densa && editandoMarkupSugerido !== p.item_id) return <SugeridoFina p={p} ctx={ctx} />;
  return (
    <>
      {p.precio_sugerido_sin_iva ? (
        <div className="gremio-info">
          <div className="gremio-price">{montoSugerido(p.precio_sugerido_sin_iva, ctx)}</div>
          <div className="gremio-price-iva">
            {montoSugerido(p.precio_sugerido_con_iva, ctx)}
            <span className="iva-label"> c/IVA</span>
          </div>
          {p.markup_sugerido_total !== null && p.markup_sugerido_total !== undefined && (
            <div className="gremio-markup" style={{ color: getMarkupColor(p.markup_sugerido_total) }}>
              {p.markup_sugerido_total.toFixed(1)}%
              {editandoMarkupSugerido === p.item_id && puedeEditarMarkupSugerido ? (
                <input
                  type="text"
                  inputMode="decimal"
                  className="markup-sugerido-edit-input"
                  value={markupSugeridoTemp}
                  onChange={(e) => setMarkupSugeridoTemp(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') guardarMarkupSugerido(p.item_id);
                    if (e.key === 'Escape') setEditandoMarkupSugerido(null);
                  }}
                  onBlur={() => setEditandoMarkupSugerido(null)}
                  autoFocus
                />
              ) : (p.markup_sugerido_valor !== null && p.markup_sugerido_valor !== undefined) ? (
                <span
                  className="info-text-11"
                  onClick={puedeEditarMarkupSugerido ? () => iniciarEdicionMarkupSugerido(p) : undefined}
                  style={{ cursor: puedeEditarMarkupSugerido ? 'pointer' : 'default' }}
                  title={puedeEditarMarkupSugerido ? 'Clic para editar markup sugerido' : undefined}
                >
                  {' '}(+{p.markup_sugerido_valor}%)
                  {p.markup_sugerido_origen === 'producto' && (
                    <span
                      className="markup-sugerido-origen-indicator"
                      title="Markup individual (producto)"
                      aria-label="Markup individual"
                      role="img"
                    />
                  )}
                </span>
              ) : puedeEditarMarkupSugerido ? (
                <span
                  className="info-text-11 markup-sugerido-add"
                  onClick={() => iniciarEdicionMarkupSugerido(p)}
                  style={{ cursor: 'pointer' }}
                  title="Agregar markup sugerido individual"
                >
                  {' '}(+)
                </span>
              ) : null}
            </div>
          )}
          <SellInOutLine sellInOut={tiendaSellInOutDe(p.sell_in_out, 'sugerido')} markupKey="sugerido" />
        </div>
      ) : (
        <div className="text-muted">
          {costoSiArs(p) == null ? 'Sin costo en pesos: no se calcula' : 'Sin config'}
        </div>
      )}
    </>
  );
}
