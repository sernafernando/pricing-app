/**
 * The bodies of the new view's row panel tabs (`TiendaPanel`). Every price and action renders the same component the
 * tables render (`TiendaCells`, `SugeridoCell`, `AccionesCell`, ...) with the page's cell context, so an edit here
 * goes through the same `useTiendaPricing` function, endpoint and permission as in the table. The reads (history,
 * purchases) are the endpoints today's modals already use; the ML publications are that endpoint's stored (lite) read,
 * never the live Mercado Libre one.
 */
import { useEffect, useState } from 'react';
import { productosAPI } from '../../services/api';
import { Field, Fields, Section } from '../publicacionesMl/panel/PanelParts';
import ProductPurchases from '../publicacionesMl/panel/ProductPurchases';
import PublicationStatusPill from '../publicacionesMl/PublicationStatusPill';
import {
  ClasicaCell, CostoListaCell, CostoSiListaCell, CuotaCell, DescripcionCell, WebTarjetaCell,
} from './TiendaCells';
import { SugeridoCell } from './SugeridoCell';
import { GremioCell } from './GremioCell';
import { WebTransfCell } from './WebTransfCell';
import { AccionesCell } from './AccionesCell';
import ProductChangesTab from '../publicacionesMl/panel/ProductChangesTab';
import { COLORES_DISPONIBLES } from './tiendaCellUtils';
import styles from './TiendaPanel.module.css';

const CUOTAS = ['3', '6', '9', '12'];
const DOS_DECIMALES = { minimumFractionDigits: 2, maximumFractionDigits: 2 };

/** One price line: its name on the left, the table's cell (full detail, never "Filas finas") on the right. */
function Precio({ label, children }) {
  return (
    <div className={styles.precio}>
      <span className={styles.precioLabel}>{label}</span>
      <div className={styles.precioValor}>{children}</div>
    </div>
  );
}

/** The Gremio price in the currency the table is not showing, so the panel has both (ARS and USD). */
function GremioOtraMoneda({ p, ctx }) {
  const { vistaModoPrecioGremioUSD, dolarVenta } = ctx;
  if (!p.precio_gremio_sin_iva || !dolarVenta) return null;
  const texto = vistaModoPrecioGremioUSD
    ? `$ ${p.precio_gremio_sin_iva.toLocaleString('es-AR', DOS_DECIMALES)}`
    : `U$S ${(p.precio_gremio_sin_iva / dolarVenta).toLocaleString('es-AR', DOS_DECIMALES)}`;
  return <div className={styles.secundario}>{texto} sin IVA</div>;
}

/** The Sugerido price in the currency the table is not showing, so the panel has both (ARS and USD), like Gremio. */
function SugeridoOtraMoneda({ p, ctx }) {
  const { vistaModoPrecioSugeridoUSD, dolarVenta } = ctx;
  if (!p.precio_sugerido_sin_iva || !dolarVenta) return null;
  const texto = vistaModoPrecioSugeridoUSD
    ? `$ ${p.precio_sugerido_sin_iva.toLocaleString('es-AR', DOS_DECIMALES)}`
    : `U$S ${(p.precio_sugerido_sin_iva / dolarVenta).toLocaleString('es-AR', DOS_DECIMALES)}`;
  return <div className={styles.secundario}>{texto} sin IVA</div>;
}

/** Precios: every price with the detail "Filas finas" hides (c/ SO, rebate block, markups, cards), editable. */
export function PreciosTab({ p, ctx, puedeVerWebTarjeta }) {
  return (
    <div className={styles.precios}>
      <Precio label="Precio Clásica"><ClasicaCell p={p} ctx={ctx} /></Precio>
      <Precio label="Precio Sugerido">
        <SugeridoCell p={p} ctx={ctx} />
        <SugeridoOtraMoneda p={p} ctx={ctx} />
      </Precio>
      <Precio label="Precio Gremio">
        <GremioCell p={p} ctx={ctx} />
        <GremioOtraMoneda p={p} ctx={ctx} />
      </Precio>
      <Precio label="Web Transf."><WebTransfCell p={p} ctx={ctx} /></Precio>
      {/* Same gate as the table's column: without the permission it is not there. */}
      {puedeVerWebTarjeta && <Precio label="Web Tarjeta"><WebTarjetaCell p={p} ctx={ctx} /></Precio>}
      {CUOTAS.map((n) => (
        <Precio key={n} label={`${n} cuotas`}><CuotaCell p={p} ctx={ctx} cuotas={n} /></Precio>
      ))}
    </div>
  );
}

/** The subcategory's name from the page's filter options (the listing row only has its id). */
function nombreSubcategoria(subcategorias, id) {
  if (id === null || id === undefined) return null;
  for (const categoria of subcategorias ?? []) {
    const sub = categoria.subcategorias?.find((s) => s.id === id);
    if (sub) return sub.nombre;
  }
  return null;
}

const leerDetalle = (itemId) => productosAPI.detalle(itemId);

/**
 * The PM of the product's brand and category, from the product detail (`producto.pm`, shown with
 * `productos.ver_info_basica`; the listing row has no PM). "Sin PM" when nobody has the pair.
 */
function CampoPm({ itemId }) {
  const lectura = useLectura(leerDetalle, itemId);
  const producto = lectura.data?.producto;
  let valor = null;
  if (lectura.status === 'loading') valor = '…';
  // Without that permission the detail hides the whole block (`codigo` too): "—", not a "Sin PM" that is not true.
  else if (producto?.codigo) valor = producto.pm ?? 'Sin PM';
  return <Field label="PM">{valor}</Field>;
}

/** Producto: the product sheet, its color (same endpoint as the table) and its costs (Ventas sees them too). */
export function ProductoTab({ p, ctx, subcategorias }) {
  const { puedeMarcarColor, cambiarColorProducto } = ctx;
  const color = COLORES_DISPONIBLES.find((c) => c.id === (p.color_marcado_tienda ?? null));
  return (
    <>
      <Section title="Producto">
        <Fields>
          <Field label="Código">{p.codigo}</Field>
          <Field label="Descripción"><DescripcionCell p={p} ctx={ctx} /></Field>
          <Field label="Marca">{p.marca}</Field>
          <Field label="Categoría">{p.categoria}</Field>
          <Field label="Subcategoría">{nombreSubcategoria(subcategorias, p.subcategoria_id)}</Field>
          <CampoPm itemId={p.item_id} />
          <Field label="Estado">
            {p.precio_lista_ml ? 'Con precio' : 'Sin precio'}
            {p.necesita_revision ? ' · Necesita revisión' : ''}
          </Field>
          <Field label="Color">
            {color?.id ? (
              <span className={styles.colorActual} style={{ background: color.color, color: color.colorTexto }}>
                {color.nombre}
              </span>
            ) : 'Sin color'}
          </Field>
        </Fields>
        {puedeMarcarColor && (
          <div className={styles.colores} role="group" aria-label="Color del producto">
            {COLORES_DISPONIBLES.map((c) => (
              <button
                key={c.id || 'sin-color'}
                type="button"
                className={styles.color}
                style={{ background: c.color ?? undefined, color: c.colorTexto ?? undefined }}
                aria-pressed={c.id === (p.color_marcado_tienda ?? null)}
                aria-label={`Marcar producto como ${c.nombre}`}
                onClick={() => cambiarColorProducto(p.item_id, c.id)}
              >
                {c.nombre}
              </button>
            ))}
          </div>
        )}
      </Section>
      <Section title="Costos">
        <Fields>
          <Field label="Costo"><CostoListaCell p={p} /></Field>
          <Field label="Costo SI"><CostoSiListaCell p={p} /></Field>
        </Fields>
      </Section>
    </>
  );
}

/** Stock y compras: the stock of the listing and the last purchases (Productos' info, `ver_info_compras`). */
export function StockTab({ p }) {
  return (
    <>
      <Section title="Stock">
        <Fields>
          <Field label="Stock">{p.stock}</Field>
        </Fields>
      </Section>
      <ProductPurchases key={p.item_id} productItemId={p.item_id} />
    </>
  );
}

/** One read for the open product: `{status: 'loading'|'ready'|'error', data}`; `reintentar` asks again. */
function useLectura(leer, itemId) {
  const [lectura, setLectura] = useState({ status: 'loading', data: null });
  const [intento, setIntento] = useState(0);
  useEffect(() => {
    let vigente = true;
    setLectura({ status: 'loading', data: null });
    leer(itemId)
      .then(({ data }) => vigente && setLectura({ status: 'ready', data }))
      .catch(() => vigente && setLectura({ status: 'error', data: null }));
    return () => {
      vigente = false;
    };
    // `leer` is a module-level reader: the product and the retry are what ask again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [itemId, intento]);
  return { ...lectura, reintentar: () => setIntento((n) => n + 1) };
}

function Estado({ lectura, cargando, error, children }) {
  if (lectura.status === 'loading') return <p className={styles.nota} role="status">{cargando}</p>;
  if (lectura.status === 'error') {
    return (
      <div className={styles.error} role="alert">
        <span>{error}</span>
        <button type="button" className="btn-tesla outline sm" onClick={lectura.reintentar}>Reintentar</button>
      </div>
    );
  }
  return children;
}

/**
 * Auditoría (auditoria-pestana S2): the product's audit, the same log the Acciones history button and the old Productos
 * "Historial de Cambios" show, paged, loaded when the tab opens. The Publicaciones ML panels show it too.
 */
export function HistorialTab({ p }) {
  return <ProductChangesTab key={p.item_id} productItemId={p.item_id} />;
}

/** Acciones: today's Acciones column buttons, same handlers and permissions, with their names. */
export function AccionesTab({ p, ctx }) {
  return <AccionesCell p={p} ctx={ctx} etiquetas />;
}

// Stored data only (`lite`): the live read asks Mercado Libre (ml-webhook) on every open, which is slow, rate limited
// and impossible on a read-only database. Lite reads only the stored tables (publications, the `ml_items` store's
// price and catalog id, catalog and publication status); the backend pins that it never calls ml-webhook
// (test_productos_mercadolibre_lite.py).
const leerPublicaciones = (itemId) => productosAPI.getProductoMercadolibreLite(itemId);

/** The publication's price as the store last synced it (lite `precio_ml`), else the persisted price of its list. */
function precioGuardado(pub) {
  if (pub.precio_ml) return pub.precio_ml;
  const precios = pub.precios ?? [];
  const propio = precios.find((pr) => pr.pricelist_id === pub.pricelist_id) ?? precios[0];
  return propio?.precio ?? null;
}

const PESOS = (valor) => `$${valor.toLocaleString('es-AR', { minimumFractionDigits: 2 })}`;
const CATALOGO = {
  winning: 'Ganando',
  sharing_first_place: 'Empatando',
  competing: 'Perdiendo',
};

/** One stored publication: its link, status, list, persisted price and catalog status. */
function Publicacion({ pub }) {
  const precio = precioGuardado(pub);
  return (
    <li className={styles.publicacion}>
      <div className={styles.publicacionCabeza}>
        <a
          href={`https://articulo.mercadolibre.com.ar/${pub.mla?.replace(/^(MLA)(\d+)$/, '$1-$2')}`}
          target="_blank"
          rel="noopener noreferrer"
        >
          {pub.mla}
        </a>
        <PublicationStatusPill status={pub.publication_status} subStatus={pub.publication_sub_status} />
      </div>
      <div className={styles.secundario}>
        {pub.lista_nombre || 'Sin lista'} · {precio ? PESOS(precio) : 'Sin precio'} ·{' '}
        {/* The stored catalog id (`ml_items`) or catalog status (`v_ml_catalog_status_latest`): a catalog listing. */}
        {pub.catalog_product_id || pub.catalog_status ?`Catálogo${CATALOGO[pub.catalog_status] ? ` (${CATALOGO[pub.catalog_status]})` : ''}` : 'Tradicional'}
      </div>
    </li>
  );
}

/** Publicaciones ML: the product's stored publications, from the DB (lite). Read only: links, no actions. */
export function PublicacionesTab({ p }) {
  const lectura = useLectura(leerPublicaciones, p.item_id);
  const publicaciones = lectura.data?.publicaciones_ml ?? [];
  return (
    <Estado
      lectura={lectura}
      cargando="Cargando publicaciones…"
      error="No se pudieron cargar las publicaciones de Mercado Libre."
    >
      {publicaciones.length === 0 ? (
        <p className={styles.nota}>No hay publicaciones en Mercado Libre.</p>
      ) : (
        <ul className={styles.publicaciones}>
          {publicaciones.map((pub, index) => <Publicacion key={pub.mla ?? index} pub={pub} />)}
        </ul>
      )}
    </Estado>
  );
}
