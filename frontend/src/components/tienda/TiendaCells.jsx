/**
 * The content of Tienda's product cells, shared by today's table (`pages/Tienda.jsx`, which keeps its own `<td>`)
 * and the new one (`TiendaTabla`). Each cell takes the row (`p`) and, when it edits or reads page state, the
 * page's cell context (`ctx`, built once in `Tienda.jsx`): both tables render the same content and every write goes
 * through the same `useTiendaPricing` functions.
 */
import CostoCell from '../CostoCell';
import CostoSiCell from '../CostoSiCell';
import SellInOutLine from '../SellInOutLine';
import { sellOutResumen } from '../sellInOutResumen';
import { tiendaSellInOutDe } from '../../utils/tiendaSellInOut';
import { formatCostoLista, getMarkupColor } from './tiendaCellUtils';
import { CeldaFina } from './CeldaFina';
import { usePermisos } from '../../contexts/PermisosContext';
import { offerDetails } from '../pricing/offerDetails';

const pesos = (monto) => `$${monto.toLocaleString('es-AR')}`;
const soResumenDe = (p, key) => sellOutResumen(tiendaSellInOutDe(p.sell_in_out, key), key);

/** Description with the ML catalog badge (winner / price to win in its tooltip); one line with "Filas finas". */
export function DescripcionCell({ p, ctx }) {
  if (ctx?.densa) {
    return (
      <span className="tienda-celda-fina tienda-celda-fina--texto" title={p.descripcion}>
        {p.descripcion}
        <CatalogBadge p={p} />
      </span>
    );
  }
  return (
    <>
      {p.descripcion}
      <CatalogBadge p={p} />
    </>
  );
}

function CatalogBadge({ p }) {
  return (
    <>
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

/**
 * The list cost in its own currency, "-" without one. It is not costo SI: without `productos.ver_costos` the endpoint
 * blanks it and the cell shows it hidden (***), not as "no cost" (owner 09/12: sellers see costo SI, its own column).
 */
export function CostoListaCell({ p }) {
  const { tienePermiso } = usePermisos();
  if (!tienePermiso('productos.ver_costos')) return <span className="text-muted">***</span>;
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

/**
 * The best ML promo of the row (`mejor_oferta_*`, the same fields as Productos' Mejor Oferta), shown in Precio Clásica
 * in place of the Rebate block (owner 17/12: "Agregar las promos y sacar rebate a la columna clásica de tienda").
 * Null without a promo. Its markup comes as a fraction, like in Productos. The promo's own "Rebate $" detail is left
 * out so the column carries no rebate figure at all.
 */
export function promoClasicaDe(p) {
  if (!p.mejor_oferta_precio) return null;
  const markup = p.mejor_oferta_markup !== null && p.mejor_oferta_markup !== undefined ? p.mejor_oferta_markup * 100 : null;
  const resumen = `${pesos(p.mejor_oferta_precio)}${markup !== null ? ` · ${markup.toFixed(2)}%` : ''}`;
  return {
    precio: pesos(p.mejor_oferta_precio),
    markup,
    resumen,
    texto: `Promo ${resumen}`,
    detalle: offerDetails(p).filter((linea) => !linea.startsWith('Rebate')),
  };
}

/** Precio Clásica (read only): price, markup, c/ SO and the best promo. */
export function ClasicaCell({ p, ctx }) {
  const promo = promoClasicaDe(p);
  if (ctx?.densa) {
    const sinMarkup = (p.markup === null || p.markup === undefined) && p.precio_lista_ml;
    return (
      <CeldaFina
        markup={p.markup}
        sellOut={soResumenDe(p, 'clasica')}
        detalle={[
          sinMarkup && 'Sin costo en pesos: no se calcula el markup',
          promo && `Promo: ${promo.resumen}`,
          ...(promo?.detalle ?? []),
        ]}
      >
        {p.precio_lista_ml ? pesos(p.precio_lista_ml) : 'Sin precio'}
        {sinMarkup ? <span className="tienda-celda-fina__markup text-muted">—</span> : null}
      </CeldaFina>
    );
  }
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
        {/* The best ML promo (read only) */}
        {promo ? (
          <div className="clasica-promo-resumen">
            <span className="clasica-promo-label">Promo</span>
            <div className="clasica-promo-precio">{promo.precio}</div>
            {promo.markup !== null && (
              <div className="markup-display" style={{ color: getMarkupColor(promo.markup) }}>
                {promo.markup.toFixed(2)}%
              </div>
            )}
            {promo.detalle.map((linea) => (
              <div key={linea} className="clasica-promo-detalle">{linea}</div>
            ))}
          </div>
        ) : null}
      </div>
    </>
  );
}

/** Web Tarjeta: Web Transf. plus the card markup. */
export function WebTarjetaCell({ p, ctx }) {
  const {
    markupWebTarjeta, densa,
  } = ctx;
  if (densa) {
    if (!p.precio_web_transferencia) return <span className="text-muted">-</span>;
    const conMarkup = markupWebTarjeta > 0;
    const precio = conMarkup ? p.precio_web_transferencia * (1 + markupWebTarjeta / 100) : p.precio_web_transferencia;
    return (
      <CeldaFina detalle={[conMarkup ? `+${markupWebTarjeta}%` : 'Sin markup']}>
        ${precio.toLocaleString('es-AR', { minimumFractionDigits: 0, maximumFractionDigits: 0 })}
      </CeldaFina>
    );
  }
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
    puedeEditar, editandoCuota, setEditandoCuota, cuotaTemp, setCuotaTemp, guardarCuota, iniciarEdicionCuota, densa,
  } = ctx;
  const precio = p[`precio_${cuotas}_cuotas`];
  const markup = p[`markup_${cuotas}_cuotas`];
  const sellOutKey = `cuota_clasica_${cuotas}`;
  const editando = editandoCuota?.item_id === p.item_id && editandoCuota?.tipo === cuotas;
  if (densa && !editando) {
    return (
      <CeldaFina
        markup={markup}
        sellOut={soResumenDe(p, sellOutKey)}
        editable={puedeEditar}
        onClick={() => puedeEditar && iniciarEdicionCuota(p, cuotas)}
      >
        {precio ? pesos(precio) : '-'}
      </CeldaFina>
    );
  }
  return editando ? (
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
