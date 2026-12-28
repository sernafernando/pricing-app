/**
 * The new Tienda view on a phone (tienda-a-pubml S13): one simple card per product instead of the wide table, the
 * way Publicaciones ML shows its rows on a phone. Código, marca, stock, the description and the main prices: each
 * one value in the app's money format (`formatMoney`) with its markup on the line below, the same for all four. A tap
 * opens the row's panel (full screen on a phone), where every price shows its detail and is edited.
 */
import { Pencil } from 'lucide-react';
import { formatMoney } from '../../utils/formatMoney';
import { tiendaSellInOutDe } from '../../utils/tiendaSellInOut';
import { getMarkupColor, promosClasicaDe, sellOutTexto, tonoDeFila } from './tiendaCellUtils';
import { promoActivaLineas } from '../promociones/promoRowFormat';
import styles from './TiendaTarjetas.module.css';
import AllDeletedBadge from '../publicacionesMl/AllDeletedBadge';
import StockOcChip from '../StockOcChip';
import ClasicaOriginBadge from '../clasicaAutoDelete/ClasicaOriginBadge';
import EnvioClasicaBadge from '../envioClasica/EnvioClasicaBadge';
import { enDolares, monto } from '../../utils/tiendaMoneda';

/** A price as the card shows it: the main value, its markup (`decimales` digits), its c/ SO, the manual mark and (Clásica) its promo. */
const precio = (monto, markup, decimales, extra = {}) => ({ monto, markup, decimales, ...extra });
const soDe = (p, key) => sellOutTexto(tiendaSellInOutDe(p.sell_in_out, key), key);

// The card's prices, by the table's column keys: a column the picker hides is not on the card either. Each reads
// the same row fields as its "Filas finas" cell; a missing price shows its cell's placeholder.
const PRECIOS = [
  {
    key: 'precio_clasica',
    label: 'Clásica',
    leer: (p) => {
      if (!p.precio_lista_ml) return precio('Sin precio', null, 2);
      return precio(formatMoney(p.precio_lista_ml), p.markup, 2, {
        sellOut: soDe(p, 'clasica'),
        promo: promosClasicaDe(p).map((promo) => promoActivaLineas(promo).join(' · ')).join(' | ') || null,
        origen: p.clasica_origin ?? null,
        rangoEnvio: p.envio_clasica_rango ?? null,
      });
    },
  },
  {
    key: 'precio_sugerido',
    label: 'Sugerido',
    leer: (p, { vistaModoPrecioSugeridoUSD, dolarVenta }) => {
      if (!p.precio_sugerido_sin_iva) return precio('—', null, 1);
      const usd = enDolares(vistaModoPrecioSugeridoUSD, dolarVenta);
      return precio(monto(p.precio_sugerido_sin_iva, usd, dolarVenta), p.markup_sugerido_total, 2, { sellOut: soDe(p, 'sugerido') });
    },
  },
  {
    key: 'precio_gremio',
    label: 'Gremio',
    leer: (p, { vistaModoPrecioGremioUSD, dolarVenta }) => {
      if (!p.precio_gremio_sin_iva) return precio('—', null, 1);
      const usd = enDolares(vistaModoPrecioGremioUSD, dolarVenta);
      return precio(monto(p.precio_gremio_sin_iva, usd, dolarVenta), p.markup_gremio, 2, {
        manual: Boolean(p.tiene_override_gremio),
        sellOut: soDe(p, 'gremio'),
      });
    },
  },
  {
    key: 'web_transf',
    label: 'Web Transf.',
    leer: (p) => (p.participa_web_transferencia && p.precio_web_transferencia
      ? precio(formatMoney(p.precio_web_transferencia), p.markup_web_real || null, 2, { sellOut: soDe(p, 'web_transf') })
      : precio('—', null, 2)),
  },
];

/**
 * @param {object} props
 * @param {Array<object>} props.productos
 * @param {object} props.ctx The table's cell context (see `buildTiendaColumns`): its Gremio ARS/USD switch.
 * @param {Set<string>} props.visibles The column keys the picker shows.
 * @param {string|number} [props.filaPanel] The open row's `item_id`.
 * @param {(producto: object) => void} props.onAbrirFila
 */
export default function TiendaTarjetas({ productos, ctx, visibles, filaPanel, onAbrirFila }) {
  if (!productos.length) return <p className={styles.vacio}>No hay productos para mostrar</p>;
  const precios = PRECIOS.filter(({ key }) => visibles.has(key));
  return (
    <ul className={styles.lista} aria-label="Productos de Tienda">
      {productos.map((p) => {
        const tono = tonoDeFila(p);
        return (
          <li key={p.item_id} className={styles.item}>
            <button
              type="button"
              className={styles.tarjeta}
              data-tono={tono?.label}
              style={tono ? { '--tono-fondo': tono.background, '--tono-texto': tono.text } : undefined}
              aria-current={filaPanel === p.item_id || undefined}
              onClick={() => onAbrirFila(p)}
            >
              <span className={styles.meta}>
                <span className={styles.codigo}>{p.codigo}</span>
                {p.marca && <span>{p.marca}</span>}
                <span>Stock {p.stock ?? '—'}</span>
                <StockOcChip ocPendiente={p.oc_pendiente} />
                <AllDeletedBadge allDeleted={p.all_deleted} />
              </span>
              <span className={styles.descripcion}>{p.descripcion}</span>
              {precios.length > 0 && (
                <span className={styles.precios}>
                  {precios.map(({ key, label, leer }) => {
                    const { monto, markup, decimales, manual, sellOut, promo, origen, rangoEnvio } = leer(p, ctx);
                    const conMarkup = markup !== null && markup !== undefined;
                    return (
                      <span key={key} className={styles.precio} data-precio={label}>
                        <span className={styles.etiqueta}>
                          {key === 'precio_gremio' && ctx.vistaModoPrecioGremioUSD
                            ? 'Gremio USD'
                            : key === 'precio_sugerido' && enDolares(ctx.vistaModoPrecioSugeridoUSD, ctx.dolarVenta)
                              ? 'Sugerido USD'
                              : label}
                        </span>
                        <span className={styles.valor}>
                          <span data-rol="valor">{monto}</span>
                          <ClasicaOriginBadge origin={origen} />
                          <EnvioClasicaBadge rango={rangoEnvio} />
                          {manual && (
                            <span className={styles.manual} aria-label="Precio manual" title="Precio manual">
                              <Pencil size={12} aria-hidden="true" />
                            </span>
                          )}
                        </span>
                        <span
                          className={styles.markup}
                          data-rol="markup"
                          style={conMarkup ? { color: getMarkupColor(markup) } : undefined}
                        >
                          {conMarkup ? `${markup.toFixed(decimales)}%` : ' '}
                        </span>
                        {sellOut && (
                          <span className={styles.sellOut} data-rol="sell-out">
                            {sellOut}
                          </span>
                        )}
                        {promo && (
                          <span className={styles.sellOut} data-rol="promo">
                            {promo}
                          </span>
                        )}
                      </span>
                    );
                  })}
                </span>
              )}
            </button>
          </li>
        );
      })}
    </ul>
  );
}
