import { useRef, useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { CopyButton } from '../kit';
import { usePermisos } from '../../contexts/PermisosContext';
import ProductoMLAsPanel from '../promociones/ProductoMLAsPanel';
import ClasicaAutoDeleteButton from '../clasicaAutoDelete/ClasicaAutoDeleteButton';
import PanelPrices from './panel/PanelPrices';
import { canViewProductPrices, pricePermissions } from '../pricing/productPricePermissions';
import { buildColumns } from './columns';
import { PRODUCT_FIGURES, PRODUCT_HEADER_FIGURES } from './productFigures';
import { productHeaderFigures } from './panel/productHeaderFigures';
import { describeLoadError } from './loadErrors';
import MarkupCell from './MarkupCell';
import { markupSobre, useCostosTp } from './costosTp';
import { UnitsCell } from './MetricsCells';
import PublicationStatusPill from './PublicationStatusPill';
import PanelFigures from './panel/PanelFigures';
import PanelShell from './panel/PanelShell';
import PanelTabs from './panel/PanelTabs';
import ProductBanAction from './panel/ProductBanAction';
import ProductCatalogCompetition from './panel/ProductCatalogCompetition';
import ProductChangesTab from './panel/ProductChangesTab';
import FichaProducto from '../productoMaestro/FichaProducto';
import ProductCuotasConfig from './panel/ProductCuotasConfig';
import ProductEnvioChoice from './panel/ProductEnvioChoice';
import ProductIdentity from './panel/ProductIdentity';
import ProductPrearmadas from './panel/ProductPrearmadas';
import ProductPromos from './panel/ProductPromos';
import ProductPurchases from './panel/ProductPurchases';
import ProductPxq from './panel/ProductPxq';
import { Block, Card } from './panel/ResumenParts';
import { amount, units } from './panel/format';
import useProductPanel, { NO_PRODUCT_KEY } from './panel/useProductPanel';
import panelStyles from './panel/panel.module.css';
import resumenStyles from './panel/resumen.module.css';
import styles from './ProductPanel.module.css';

/** The sales trend goes inside the "Ventas 7D" tile, under its figure (S5), when both are shown. */
const TILE_SPARKLINES = { unidades_7d: 'units_trend' };

/**
 * Cifras (S5): the list's figures not already in the header, one tile each, moved up under the Ficha. The sales
 * sparkline sits in the "Ventas 7D" tile; the permissions hide exactly what the list hides.
 */
function ProductFigureTiles({ figures, metrics }) {
  const byKey = new Map(figures.map((column) => [column.key, column]));
  const merged = new Set(Object.entries(TILE_SPARKLINES).filter(([key, trend]) => byKey.has(key) && byKey.has(trend)).map(([, trend]) => trend));
  return (
    <Block title="Cifras" aside={<span className={resumenStyles.caption}>Con los filtros actuales</span>}>
      <dl className={resumenStyles.figureTiles}>
        {figures
          .filter((column) => !merged.has(column.key))
          .map((column) => {
            const trend = merged.has(TILE_SPARKLINES[column.key]) ? byKey.get(TILE_SPARKLINES[column.key]) : null;
            return (
              <div key={column.key} className={resumenStyles.figureTile}>
                <dt>{column.label ?? column.header}</dt>
                <dd>
                  {column.render({ metrics })}
                  {trend && trend.render({ metrics })}
                </dd>
              </div>
            );
          })}
      </dl>
    </Block>
  );
}

/**
 * Compras (S5): the product's last purchases, only with their permission (`productos.ver_info_compras`); without it
 * nothing is drawn. The sell-in lots and cost mode it used to hold were retired with costo SI (T5 PR B).
 */
function Compras({ productItemId }) {
  const { tienePermiso } = usePermisos();
  if (!tienePermiso('productos.ver_info_compras')) return null;
  return (
    <Block title="Compras">
      <ProductPurchases productItemId={productItemId} container={Card} />
    </Block>
  );
}

/** Banlist last (S5): a quiet danger action under a divider, without a title of its own. */
function DangerZone({ title, children }) {
  return (
    <section className={resumenStyles.dangerZone} aria-label={title}>
      {children}
    </section>
  );
}

/** What to tell the operator when the product cannot be loaded. */
const describeError = (error) =>
  describeLoadError(error, {
    notFound: 'El producto ya no existe.',
    forbidden: 'No tiene permiso para ver este producto.',
    fallback: 'No se pudo cargar el producto.',
  });

const publicationsLabel = (n) => `${n} ${n === 1 ? 'publicación' : 'publicaciones'}`;

/**
 * The page's filters the publication tree understands, as Productos hands them to it (`filtroPromoTipos`,
 * `filtroPromoEstado`, `filtroTiendaOficial`, `filtroPxq`). The stores go in the URL's vocabulary (`sin_tienda`), which
 * is the tree endpoint's too. The tree knows no other filter: it marks the publications these leave out (behind
 * "ver todos") and shows the rest, whatever the page's other filters say.
 */
const NO_PROMO_TYPES = [];
const treeFilters = (filters) => ({
  promoTipos: filters.promo_tipos ?? NO_PROMO_TYPES,
  promoEstado: filters.promo_estado || undefined,
  tiendaOficial: filters.tiendas?.length > 0 ? filters.tiendas.join(',') : undefined,
  conPxq: filters.pxq === 'con_pxq',
});

/**
 * Under a list of the product's publications: that they are loading, that the filters leave none, or "Ver más" while
 * there are more to read.
 */
function PublicationsListState({ loading, empty, hasMore, onLoadMore }) {
  return (
    <>
      {loading && <p className={panelStyles.note}>Cargando publicaciones…</p>}
      {!loading && empty && <p className={panelStyles.note}>Ninguna publicación coincide con los filtros.</p>}
      {hasMore && !loading && (
        <button type="button" className={`btn-tesla outline sm ${styles.more}`} onClick={onLoadMore}>
          Ver más
        </button>
      )}
    </>
  );
}

const RESUMEN = { key: 'resumen', label: 'Resumen' };
const PRECIOS = { key: 'precios', label: 'Precios' };
const PROMOS = { key: 'promos', label: 'Promos' };
const PXQ = { key: 'pxq', label: 'PxQ' };
const FICHA = { key: 'ficha', label: 'Ficha' };
const CAMBIOS = { key: 'cambios', label: 'Auditoría' };

/**
 * The panel of one product of the Producto view, beside the table: the product (its code, brand, prearmadas badge
 * and publication count), the sum of its publications' Métricas ML figures under the page's filters, and those
 * publications: a product's as Productos' publication tree (`ProductoMLAsPanel`: familias, catálogo and vinculadas,
 * read from the publications linked to the product, `source="links"`, the ones its row and header count; with its
 * own controls, each publication opening its own panel from its "Abrir" button), under the page's
 * promo, store and wholesale filters (`treeFilters`); the "Sin producto" row's, having no product to read a tree of,
 * as a list, each one opening its own panel (`onSelectItem`).
 * The prearmadas badge is the one Productos shows
 * (`ProductPrearmadas`, `produccion.ver_prearmadas_stats`). The "Sin producto" row (`productKey` '0') has no code
 * or brand, only its figures and publications.
 *
 * The figures are the columns of the list (`buildColumns`) a product row draws, so the permissions hide exactly
 * what ProductoTable hides: nothing without `canSeeSales`, no markup or Total Gauss without `canSeeMargin`.
 *
 * Those go under the Resumen tab, after the product's SKU and EAN (`ProductIdentity`, editable with
 * `ml_publicaciones.editar_producto`), its last purchases (`ProductPurchases`, `productos.ver_info_compras`), and after the publications comes
 * the product's ban (`ProductBanAction`, gated by itself). The tree there shows the publications alone
 * (`publicationsOnly`): what belongs to each publication's promotions and wholesale prices has its own tab.
 * Promos (`promos.ver`) lists the publications' promotions, one entry each opening the publication panel's Promos
 * tab (`ProductPromos`), then the catalog competition of those in a catalog (`ProductCatalogCompetition`); PxQ
 * (`pxq.ver`) their wholesale prices (`ProductPxq`). "Sin producto" has both, since they belong to each publication.
 * Precios mounts the product's prices (the same `PanelPrices` a publication's Precios tab mounts), under them the
 * shipping cost the product uses (`ProductEnvioChoice`, whose save reloads the list: the markups depend on it), and
 * its instalment settings (`ProductCuotasConfig`, whose save recalculates the instalments: the prices are read
 * again and the list reloaded), for whoever may see them, Ficha the product master's ficha (`FichaProducto`, the
 * same one as "ABM de productos", with `productos.ver`), and Auditoría the changes made to the
 * product in the app, with who made each one (`ProductChangesTab`); "Sin producto" has neither. The panel opens on
 * Precios when it exists, else on Resumen, and so does opening another product. A price write reloads the page's list (`onListReload`).
 *
 * @param {object} props
 * @param {object} props.filters The page's filters.
 * @param {string} props.productKey The product row's `key` (the URL's `prod`).
 * @param {() => void} props.onClose
 * @param {(itemId: string) => void} props.onSelectItem Opens a publication's panel.
 * @param {boolean} [props.canSeeSales] `ml_metricas.ver`.
 * @param {boolean} [props.canSeeMargin] `ml_metricas.ver_ganancia`.
 * @param {() => void} [props.onListReload] Asks the page to reload its list (a price write changes price and markup).
 * @param {{productKey: string, key: string | null} | null} [props.tabState] The open tab, kept by the page: the panel
 *   unmounts while one of its publications is open, and "Volver" must land on the tab it left (Resumen, where the
 *   publications are). Without it the panel keeps the tab itself.
 * @param {(tabState: {productKey: string, key: string}) => void} [props.onTabStateChange]
 */
export default function ProductPanel({
  filters,
  productKey,
  onClose,
  onSelectItem,
  canSeeSales = false,
  canSeeMargin = false,
  onListReload,
  priceGroup = null,
  tabState = null,
  onTabStateChange,
}) {
  const { summary, items, loading, error, reload, loadMore, hasMore } = useProductPanel(filters, productKey);
  const { tienePermiso } = usePermisos();
  const costosTp = useCostosTp();
  // "Costos TP" on: the cost its TP store publications bring (same product, same cost), a known one first.
  const costoTp = ['ok', 'sin_costo', 'no_leido', 'por_variacion'].reduce(
    (found, estado) => found ?? items.find((item) => item.costo_tp?.estado === estado)?.costo_tp ?? null,
    null,
  );
  // The tree's caches, as Productos keeps them: per panel, keyed by product and filters.
  const mlasCacheRef = useRef(new Map());
  const promosCacheRef = useRef(new Map());
  const catalogCompetitionCacheRef = useRef(new Map());
  const pxqCacheRef = useRef(new Map());
  // The open tab belongs to the product it was opened on: another product starts on its first tab.
  const [ownTab, setOwnTab] = useState({ productKey, key: null });
  const openTab = tabState ?? ownTab;
  const setOpenTab = onTabStateChange ?? setOwnTab;
  // Bumped when the instalment settings recalculated the instalments or a deleted Clásica price was restored:
  // `ProductPrices` reads its prices again (an open price edit stays as typed).
  const [pricesReadAgain, setPricesReadAgain] = useState(0);
  const onPricesChanged = () => {
    setPricesReadAgain((n) => n + 1);
    onListReload?.();
  };
  const withoutProduct = productKey === NO_PRODUCT_KEY;
  const productItemId = summary?.productoItemId;
  const tabs = [
    productItemId != null && canViewProductPrices(tienePermiso) && PRECIOS,
    RESUMEN,
    productItemId != null && tienePermiso('productos.ver') && FICHA,
    tienePermiso('promos.ver') && PROMOS,
    tienePermiso('pxq.ver') && PXQ,
    productItemId != null && CAMBIOS,
  ].filter(Boolean);
  // Precios first when the product has it (owner, 2026-11-02), else Resumen.
  const activeKey = (openTab.productKey === productKey && tabs.find((tab) => tab.key === openTab.key)?.key) || tabs[0].key;
  const figureColumns = buildColumns({ eventsEnabled: false, canSeeSales, canSeeMargin, producto: true }).filter((column) =>
    PRODUCT_FIGURES.has(column.key),
  );
  // Stock, sales and markup ride in the header on every tab (S1); Cifras keeps the rest, never both.
  const figures = figureColumns.filter((column) => !PRODUCT_HEADER_FIGURES.has(column.key));
  // Promos and PxQ list the publications read so far, as the "Sin producto" list does, so they share its states.
  const listState = (
    <PublicationsListState loading={loading} empty={!error && items.length === 0} hasMore={hasMore} onLoadMore={loadMore} />
  );

  return (
    <PanelShell
      title={summary?.label ?? (withoutProduct ? 'Sin producto' : 'Producto')}
      meta={
        summary && (
          <div className={panelStyles.meta}>
            {summary.codigo && (
              <>
                <span className={panelStyles.itemId}>{summary.codigo}</span>
                <CopyButton value={summary.codigo} label="Copiar código" compact />
              </>
            )}
            {summary.marca && <span className={styles.brand}>{summary.marca}</span>}
            {productItemId != null && <ProductPrearmadas key={productItemId} productItemId={productItemId} />}
            <span className={styles.count}>{publicationsLabel(summary.count)}</span>
          </div>
        )
      }
      figures={
        summary && (
          <PanelFigures
            label="Cifras del producto"
            caption={canSeeSales ? 'Con los filtros actuales' : null}
            figures={productHeaderFigures(summary, figureColumns)}
          />
        )
      }
      onClose={onClose}
      loading={loading && !summary}
      loadingLabel="Cargando producto"
      error={error ? describeError(error) : null}
      onRetry={reload}
    >
      {!loading && !error && !summary && <p className={`${panelStyles.note} ${styles.empty}`}>Los filtros actuales no incluyen este producto.</p>}

      {summary && (
        <PanelTabs tabs={tabs} activeKey={activeKey} onTabChange={(key) => setOpenTab({ productKey, key })} label="Secciones del producto">
          {activeKey === CAMBIOS.key ? (
            <ProductChangesTab key={productItemId} productItemId={productItemId} />
          ) : activeKey === FICHA.key ? (
            <FichaProducto
              key={`ficha-${productItemId}`}
              itemId={productItemId}
              verMercado={tienePermiso('nubimetrics.ver')}
            />
          ) : activeKey === PROMOS.key ? (
            <>
              <ProductPromos key={`promos-${productKey}`} publications={items} onPromoApplied={onListReload} />
              <ProductCatalogCompetition key={`catalog-${productKey}`} publications={items} />
              {listState}
            </>
          ) : activeKey === PXQ.key ? (
            <>
              <ProductPxq key={`pxq-${productKey}`} publications={items} />
              {listState}
            </>
          ) : activeKey === PRECIOS.key ? (
            <>
              {costosTp && canSeeMargin && !costoTp && !loading && (
                <p className={panelStyles.note}>
                  Ninguna de las publicaciones cargadas es de la tienda TP-Link: acá van solo los markups s/ Costo SI.
                </p>
              )}
              <PanelPrices
                productItemId={productItemId}
                priceGroup={priceGroup}
                // Read again after the instalment settings or after a list write: both counters only ever go up, so
                // their sum changes whenever either does.
                readAgain={pricesReadAgain + (priceGroup?.version ?? 0)}
                permissions={pricePermissions(tienePermiso)}
                onWritten={onListReload}
                showCost={canSeeMargin}
                // "Costos TP" on: the one its TP store publications bring (same product, same cost).
                costoTp={costoTp}
              />
              {productItemId != null && <ProductEnvioChoice key={`envio-${productItemId}`} productItemId={productItemId} onSaved={onListReload} />}
              <ProductCuotasConfig key={productItemId} productItemId={productItemId} onRecalculated={onPricesChanged} />
              <ClasicaAutoDeleteButton
                key={`clasica-${productItemId}`}
                itemId={productItemId}
                descripcion={summary.label}
                onRestored={onPricesChanged}
              />
            </>
          ) : (
            <>
              {productItemId != null && <ProductIdentity key={`identity-${productItemId}`} productItemId={productItemId} publications={items} />}
              {figures.length > 0 && <ProductFigureTiles figures={figures} metrics={summary.metrics} />}
              {productItemId != null && <Compras key={`compras-${productItemId}`} productItemId={productItemId} />}

              <Block title="Publicaciones">
                {productItemId != null ? (
                  <div className={styles.tree}>
                    <ProductoMLAsPanel
                      itemId={productItemId}
                      mlasCacheRef={mlasCacheRef}
                      promosCacheRef={promosCacheRef}
                      catalogCompetitionCacheRef={catalogCompetitionCacheRef}
                      pxqCacheRef={pxqCacheRef}
                      {...treeFilters(filters)}
                      onOpenPublication={onSelectItem}
                      publicationsOnly
                      source="links"
                    />
                  </div>
                ) : (
                  <>
                  {items.length > 0 && (
                    <ul className={styles.items}>
                      {items.map((item) => (
                        <li key={item.item_id}>
                          <button type="button" className={styles.item} onClick={() => onSelectItem(item.item_id)}>
                            <span className={styles.itemHead}>
                              <span className={panelStyles.itemId}>{item.item_id}</span>
                              <PublicationStatusPill status={item.status} gone={item.gone} subStatus={item.sub_status} />
                              <ChevronRight size={14} aria-hidden="true" className={styles.chevron} />
                            </span>
                            <span className={styles.itemTitle}>{item.title ?? 'Sin título'}</span>
                            <span className={styles.figures}>
                              <span className={styles.figure}>
                                <span className={styles.figureLabel}>Precio</span>
                                {amount(item.price?.amount) ?? '—'}
                              </span>
                              <span className={styles.figure}>
                                <span className={styles.figureLabel}>Stock</span>
                                {units(item.stock_total) ?? '—'}
                              </span>
                              {canSeeSales && (
                                <span className={styles.figure}>
                                  <span className={styles.figureLabel}>Ventas 30D</span>
                                  <UnitsCell value={item.metrics?.units_30d} />
                                </span>
                              )}
                              {canSeeMargin && (
                                <span className={styles.figure}>
                                  <span className={styles.figureLabel}>Markup</span>
                                  <MarkupCell markup={item.markup} sobre={markupSobre(costosTp, item.costo_tp)} />
                                </span>
                              )}
                            </span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                  {listState}
                  </>
                )}
              </Block>

              {productItemId != null && (
                <ProductBanAction key={`ban-${productItemId}`} productItemId={productItemId} description={summary.label} container={DangerZone} />
              )}
            </>
          )}
        </PanelTabs>
      )}
    </PanelShell>
  );
}
