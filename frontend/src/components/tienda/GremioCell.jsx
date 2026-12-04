import SellInOutLine from '../SellInOutLine';
import { sellOutResumen } from '../sellInOutResumen';
import { tiendaSellInOutDe } from '../../utils/tiendaSellInOut';
import { DollarSign, BarChart3, Check, X, RotateCcw, Pencil } from 'lucide-react';
import { CeldaFina } from './CeldaFina';

/** "Filas finas": price without IVA (ARS or USD), markup and c/ SO; c/IVA and caps in the tooltip. */
function GremioFina({ p, ctx }) {
  const { puedeEditarPrecioGremioManual, iniciarEdicionPrecioGremio, vistaModoPrecioGremioUSD, dolarVenta } = ctx;
  const enUsd = vistaModoPrecioGremioUSD && dolarVenta;
  const monto = (valor) => (enUsd
    ? `U$S ${(valor / dolarVenta).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
    : `$ ${valor?.toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
  const onClick = (e) => puedeEditarPrecioGremioManual && iniciarEdicionPrecioGremio(p, e);
  if (!p.precio_gremio_sin_iva) {
    return (
      <CeldaFina
        editable={puedeEditarPrecioGremioManual}
        onClick={onClick}
        detalle={[p.markup_gremio != null ? 'Sin costo en pesos: no se calcula' : 'Sin markup']}
      >
        <span className="text-muted">—</span>
      </CeldaFina>
    );
  }
  return (
    <CeldaFina
      markup={p.markup_gremio}
      decimales={1}
      sellOut={sellOutResumen(tiendaSellInOutDe(p.sell_in_out, 'gremio'), 'gremio')}
      editable={puedeEditarPrecioGremioManual}
      onClick={onClick}
      detalle={[
        `${monto(p.precio_gremio_con_iva)} c/IVA`,
        p.tiene_override_gremio && 'Precio manual',
      ]}
    >
      {monto(p.precio_gremio_sin_iva)}
      {p.tiene_override_gremio && <span className="manual-badge" aria-label="Precio manual" title="Precio manual"><Pencil size={12} aria-hidden="true" /></span>}
    </CeldaFina>
  );
}

/** Precio Gremio (ARS/USD): override mark, markup, c/ SO, and the edit by price or, with Ctrl+click, by markup. */
export function GremioCell({ p, ctx }) {
  const {
    puedeEditarPrecioGremioManual, editandoPrecioGremio, setEditandoPrecioGremio, modoEdicionGremio, precioGremioTemp, setPrecioGremioTemp, guardarPrecioGremio, eliminarPrecioGremioManual, calcularPrecioDesdeMarkup, variosPorcentaje, iniciarEdicionPrecioGremio, vistaModoPrecioGremioUSD, dolarVenta, densa,
  } = ctx;
  if (densa && !(editandoPrecioGremio === p.item_id && puedeEditarPrecioGremioManual)) return <GremioFina p={p} ctx={ctx} />;
  return (
    <>
      {editandoPrecioGremio === p.item_id  && puedeEditarPrecioGremioManual ? (
        <div className={`inline-edit ${modoEdicionGremio === 'precio' ? 'gremio-edit-precio' : 'gremio-edit-markup'}`}>
          {/* Indicador de modo */}
          <div className="info-text-sm font-semibold mb-6">
            {modoEdicionGremio === 'precio'
              ? <><DollarSign size={12} style={{ display: 'inline', verticalAlign: 'middle' }} /> Modo Precio</>
              : <><BarChart3 size={12} style={{ display: 'inline', verticalAlign: 'middle' }} /> Modo Markup</>
            }
          </div>

          {modoEdicionGremio === 'precio' ? (
            // MODO PRECIO
            <div className="flex-form-col">
              <div className="flex-form-row">
                <input
                  type="text"
                  inputMode="decimal"
                  placeholder="Sin IVA"
                  value={precioGremioTemp.sin_iva}
                  onChange={(e) => {
                    const valor = e.target.value;
                    const valorNum = parseFloat(valor.replace(',', '.'));
                    setPrecioGremioTemp({
                      ...precioGremioTemp,
                      sin_iva: valor,
                      con_iva: !isNaN(valorNum) 
                        ? (valorNum * (1 + (p.iva || 21) / 100)).toFixed(2) 
                        : ''
                    });
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') guardarPrecioGremio(p.item_id);
                    if (e.key === 'Escape') setEditandoPrecioGremio(null);
                  }}
                  className="w-95 input-sm"
                  autoFocus
                />
                <span className="text-secondary text-14">↔</span>
                <input
                  type="text"
                  inputMode="decimal"
                  placeholder="Con IVA"
                  value={precioGremioTemp.con_iva}
                  onChange={(e) => {
                    const valor = e.target.value;
                    const valorNum = parseFloat(valor.replace(',', '.'));
                    setPrecioGremioTemp({
                      ...precioGremioTemp,
                      con_iva: valor,
                      sin_iva: !isNaN(valorNum) 
                        ? (valorNum / (1 + (p.iva || 21) / 100)).toFixed(2) 
                        : ''
                    });
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') guardarPrecioGremio(p.item_id);
                    if (e.key === 'Escape') setEditandoPrecioGremio(null);
                  }}
                  className="w-95 input-sm"
                />
              </div>
              <small className="helper-text-xs">
                Editá uno, el otro se calcula automáticamente
              </small>

              {/* Botones */}
              <div className="flex gap-4 mt-4">
                <button 
                  onClick={() => guardarPrecioGremio(p.item_id)} 
                  className="btn-tesla outline-subtle-success icon-only sm"
                  title="Guardar (Enter)"
                  aria-label="Guardar precio gremio"
                >
                  <Check size={14} />
                </button>
                <button 
                  onClick={() => setEditandoPrecioGremio(null)} 
                  className="btn-tesla outline-subtle-danger icon-only sm"
                  title="Cancelar (Esc)"
                  aria-label="Cancelar edición"
                >
                  <X size={14} />
                </button>
                {p.tiene_override_gremio && (
                  <button 
                    onClick={() => eliminarPrecioGremioManual(p.item_id)} 
                    className="btn-tesla outline-subtle-warning icon-only sm"
                    title="Volver al cálculo automático"
                    aria-label="Volver al cálculo automático"
                  >
                    <RotateCcw size={14} />
                  </button>
                )}
              </div>
            </div>
          ) : (
            // MODO MARKUP
            <div className="flex-form-col">
              <div className="flex-form-row">
                <label className="label-form-sm">
                  Markup %:
                </label>
                <input
                  type="text"
                  inputMode="decimal"
                  placeholder="Ej: 15 o -5"
                  value={precioGremioTemp.markup}
                  onChange={(e) => setPrecioGremioTemp({ ...precioGremioTemp, markup: e.target.value })}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') guardarPrecioGremio(p.item_id);
                    if (e.key === 'Escape') setEditandoPrecioGremio(null);
                  }}
                  className="w-80 input-sm"
                  autoFocus
                />
              </div>

              {/* Preview de precio calculado */}
              {precioGremioTemp.markup !== '' && !isNaN(parseFloat(precioGremioTemp.markup.replace(',', '.'))) && (
                <div className={calcularPrecioDesdeMarkup(p, precioGremioTemp.markup) ? 'success-badge' : 'warning-badge'}>
                  {calcularPrecioDesdeMarkup(p, precioGremioTemp.markup)
                    ? `Preview: $${calcularPrecioDesdeMarkup(p, precioGremioTemp.markup).sin_iva.toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} s/IVA`
                    : variosPorcentaje == null
                      ? 'Sin constantes de pricing: no se calcula'
                      : 'Sin costo SI en pesos: no se calcula'}
                </div>
              )}

              {/* Botones */}
              <div className="flex gap-4 mt-4">
                <button 
                  onClick={() => guardarPrecioGremio(p.item_id)} 
                  className="btn-tesla outline-subtle-success icon-only sm"
                  title="Guardar (Enter)"
                  aria-label="Guardar precio gremio"
                >
                  <Check size={14} />
                </button>
                <button 
                  onClick={() => setEditandoPrecioGremio(null)} 
                  className="btn-tesla outline-subtle-danger icon-only sm"
                  title="Cancelar (Esc)"
                  aria-label="Cancelar edición"
                >
                  <X size={14} />
                </button>
                {p.tiene_override_gremio && (
                  <button 
                    onClick={() => eliminarPrecioGremioManual(p.item_id)} 
                    className="btn-tesla outline-subtle-warning icon-only sm"
                    title="Volver al cálculo automático"
                    aria-label="Volver al cálculo automático"
                  >
                    <RotateCcw size={14} />
                  </button>
                )}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div 
          className="gremio-container"
          onClick={(e) => puedeEditarPrecioGremioManual && iniciarEdicionPrecioGremio(p, e)}
          style={{ cursor: puedeEditarPrecioGremioManual ? 'pointer' : 'default' }}
        >
          {p.precio_gremio_sin_iva ? (
            <div className="gremio-info">
              <div className="gremio-price">
                {vistaModoPrecioGremioUSD && dolarVenta ? (
                  <>U$S {(p.precio_gremio_sin_iva / dolarVenta).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</>
                ) : (
                  <>$ {p.precio_gremio_sin_iva.toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</>
                )}
                {p.tiene_override_gremio && <span className="manual-badge" aria-label="Precio manual" title="Precio manual"><Pencil size={12} aria-hidden="true" /></span>}
              </div>
              <div className="gremio-price-iva">
                {vistaModoPrecioGremioUSD && dolarVenta ? (
                  <>U$S {(p.precio_gremio_con_iva / dolarVenta).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</>
                ) : (
                  <>$ {p.precio_gremio_con_iva?.toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</>
                )}
                <span className="iva-label"> c/IVA</span>
              </div>
              {p.markup_gremio !== null && p.markup_gremio !== undefined && (
                <div className="gremio-markup">
                  Markup: {p.markup_gremio.toFixed(1)}%
                </div>
              )}
              <SellInOutLine sellInOut={tiendaSellInOutDe(p.sell_in_out, 'gremio')} markupKey="gremio" />
            </div>
          ) : (
            <div className="text-muted">
              {/* A markup with no price: the costo SI has no pesos (interfaz §7), never a price over 0. */}
              {p.markup_gremio != null ? 'Sin costo en pesos: no se calcula' : 'Sin markup'}
            </div>
          )}
        </div>
      )}
    </>
  );
}
