import PrecioTransfHint from '../PrecioTransfHint';
import SellInOutLine from '../SellInOutLine';
import { sellOutResumen } from '../sellInOutResumen';
import { tiendaSellInOutDe } from '../../utils/tiendaSellInOut';
import { Pin } from 'lucide-react';
import { getMarkupColor } from './tiendaCellUtils';
import { CeldaFina } from './CeldaFina';

/** The Tienda Nube prices of a row as tooltip lines ("Filas finas"). */
function tiendaNubeDetalle(p) {
  if (p.tn_has_promotion && p.tn_promotional_price) {
    return [
      `Tienda Nube: $${p.tn_promotional_price.toLocaleString('es-AR')} (promo)`,
      p.tn_price && `Tienda Nube sin promo: $${p.tn_price.toLocaleString('es-AR')}`,
    ];
  }
  return [p.tn_price && `Tienda Nube: $${p.tn_price.toLocaleString('es-AR')}`];
}

/** "Filas finas": Web Transf. price, live markup and c/ SO; "(+x%)", 🔒, 📌, Tienda Nube and caps in the tooltip. */
function WebTransfFina({ p, ctx }) {
  const { iniciarEdicionWebTransf, puedeEditarWebTransf } = ctx;
  // Same gate as the normal cell: without the save's permission the dense value is read only.
  const onClick = puedeEditarWebTransf ? () => iniciarEdicionWebTransf(p) : undefined;
  const editable = Boolean(puedeEditarWebTransf);
  if (!p.participa_web_transferencia) {
    return (
      <CeldaFina editable={editable} onClick={onClick} detalle={['No participa', ...tiendaNubeDetalle(p)]}>
        <span className="text-muted">-</span>
      </CeldaFina>
    );
  }
  return (
    <CeldaFina
      markup={p.markup_web_real || null}
      sellOut={sellOutResumen(tiendaSellInOutDe(p.sell_in_out, 'web_transf'), 'web_transf')}
      editable={editable}
      onClick={onClick}
      detalle={[
        `(+${p.porcentaje_markup_web}%)`,
        p.preservar_porcentaje_web && '🔒 Porcentaje preservado en cambios masivos',
        p.web_transf_sigue_clasica === false && 'Precio fijo: no sigue a la clásica',
        ...tiendaNubeDetalle(p),
      ]}
    >
      {p.precio_web_transferencia ? `$${p.precio_web_transferencia.toLocaleString('es-AR')}` : '-'}
    </CeldaFina>
  );
}

/** Web Transf.: the Tienda Nube price, live markup, 🔒, 📌, c/ SO and its editor (participa / % / 🔒 / Auto). */
export function WebTransfCell({ p, ctx }) {
  const {
    porcentajeTarjetaTn, editandoWebTransf, setEditandoWebTransf, webTransfTemp, setWebTransfTemp, guardarWebTransf, iniciarEdicionWebTransf, densa,
    // Without `productos.toggle_web_transferencia` the price is read only (same gate as the W shortcut): exactly
    // what the save (PATCH /productos/{id}/web-transferencia) checks.
    puedeEditarWebTransf,
  } = ctx;
  if (densa && editandoWebTransf !== p.item_id) return <WebTransfFina p={p} ctx={ctx} />;
  return (
    <>
      <div>
        {/* Mostrar precios de Tienda Nube si existen */}
        {(p.tn_price || p.tn_promotional_price) && (
          <div className="web-transf-info divider-section">
            {p.tn_has_promotion && p.tn_promotional_price ? (
              <div>
                <div className="promo-price-display">
                  <span>${p.tn_promotional_price.toLocaleString('es-AR')}</span>
                  <PrecioTransfHint
                    precioTarjeta={p.tn_promotional_price}
                    porcentaje={porcentajeTarjetaTn}
                    className="info-text-11"
                  />
                </div>
                {p.tn_price && (
                  <div className="strikethrough-price">
                    ${p.tn_price.toLocaleString('es-AR')}
                  </div>
                )}
              </div>
            ) : p.tn_price ? (
              <div className="price-display-12">
                <span>${p.tn_price.toLocaleString('es-AR')}</span>
                <PrecioTransfHint
                  precioTarjeta={p.tn_price}
                  porcentaje={porcentajeTarjetaTn}
                  className="info-text-11"
                />
              </div>
            ) : null}
          </div>
        )}

        {/* Lógica manual de Web Transf */}
        {editandoWebTransf === p.item_id ? (
        <div className="web-transf-edit">
          <label className="web-transf-checkbox">
            <input
              type="checkbox"
              checked={webTransfTemp.participa}
              onChange={(e) => setWebTransfTemp({...webTransfTemp, participa: e.target.checked})}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  guardarWebTransf(p.item_id);
                }
              }}
              autoFocus
            />
            Participa
          </label>
         <input
            type="text"
            inputMode="decimal"
            value={webTransfTemp.porcentaje}
            onChange={(e) => {
              // Permitir escribir libremente
              setWebTransfTemp({...webTransfTemp, porcentaje: e.target.value});
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                guardarWebTransf(p.item_id);
              }
            }}
            onFocus={(e) => e.target.select()}
            placeholder="%"
            className="small-input-60"
          />
          <label className="web-transf-checkbox text-11 ml-8">
            <input
              type="checkbox"
              checked={webTransfTemp.preservar}
              onChange={(e) => setWebTransfTemp({...webTransfTemp, preservar: e.target.checked})}
              title="Preservar porcentaje en cambios masivos"
            />
            🔒
          </label>
          <label className="web-transf-checkbox text-11 ml-8" title="Seguir a la clásica: se recalcula solo cuando cambian la clásica, el costo o el dólar">
            <input
              type="checkbox"
              checked={webTransfTemp.sigue}
              onChange={(e) => setWebTransfTemp({...webTransfTemp, sigue: e.target.checked})}
              aria-label="Seguir a la clásica"
            />
            Auto
          </label>
          <div className="inline-edit">
            <button onClick={() => guardarWebTransf(p.item_id)} onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                guardarWebTransf(p.item_id);
              }
            }}>✓</button>
            <button onClick={() => setEditandoWebTransf(null)} onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                setEditandoWebTransf(null);
              }
            }}>✗</button>
          </div>
        </div>
      ) : (
        <div className="web-transf-info" onClick={puedeEditarWebTransf ? () => iniciarEdicionWebTransf(p) : undefined}>
          {p.participa_web_transferencia ? (
            <div>
              <div className="web-transf-markup" style={{ color: getMarkupColor(p.markup_web_real) }}>
                ✓ {p.markup_web_real ? `${p.markup_web_real.toFixed(2)}%` : '-'}
                {p.preservar_porcentaje_web && <span className="ml-4 text-sm">🔒</span>}
                {p.web_transf_sigue_clasica === false && (
                  <Pin
                    size={12}
                    className="ml-4"
                    aria-label="Precio fijo: no sigue a la clásica"
                    title="Precio fijo: no sigue a la clásica"
                  />
                )}
              </div>
              <div className="web-transf-porcentaje">
                (+{p.porcentaje_markup_web}%)
              </div>
              {p.precio_web_transferencia && (
                <div className="web-transf-precio">
                  ${p.precio_web_transferencia.toLocaleString('es-AR')}
                </div>
              )}
              <SellInOutLine sellInOut={tiendaSellInOutDe(p.sell_in_out, 'web_transf')} markupKey="web_transf" />
            </div>
          ) : (
            <span className="text-muted">-</span>
          )}
        </div>
        )}
      </div>
    </>
  );
}
