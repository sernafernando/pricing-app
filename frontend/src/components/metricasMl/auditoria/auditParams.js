/**
 * The Auditoría's request (metricas-auditoria S1-S6), out of Métricas ML's own state: the page's search and product
 * filters (marcas, categorías, subcategorías, PMs), the channel of its sales (`canal`, S1: only the sales columns
 * change), Métricas' row filters (`auditRowParams`), and the audit's own level, drill, sort and page. The server narrows
 * a PM to their own products whatever is asked (S3).
 */

import { figurasOcultas, margenPermitido } from '../../../utils/metricasMlCanal';
import { AUDIT_FILTER_PARAMS } from '../../../utils/metricasMlUrl';

// The level the table starts at (auditoria-stock-niveles S1): brands, categories or products, brands first.
export const AUDIT_LEVELS = ['marca', 'categoria', 'producto'];

/** The sorts the audit takes (`/view/stock-audit` `orden`, one key), each with its first direction. Rotación (veces)
 * is not here: Métricas' audit has only Última venta, Ageing and Cobertura of it (S5). */
export const AUDIT_SORTS = {
  valor_total: 'desc',
  valor_erp: 'desc',
  valor_full: 'desc',
  unidades_total: 'desc',
  unidades_erp: 'desc',
  unidades_full: 'desc',
  promos_aplicadas: 'desc',
  descripcion: 'asc',
  unidades_periodo: 'desc',
  unidades_7d: 'desc',
  unidades_30d: 'desc',
  facturado_30d: 'desc',
  total_gauss_30d: 'desc',
  markup_30d: 'desc',
  markup: 'asc',
  markup_siso: 'asc',
  // The worst first: the oldest last sale, the most days of ageing and of coverage.
  ultima_venta: 'asc',
  ageing: 'desc',
  cobertura: 'desc',
};
export const DEFAULT_AUDIT_SORT = { key: 'valor_total', dir: 'desc' };

const SALES_SORTS = new Set(['unidades_periodo', 'unidades_7d', 'unidades_30d', 'facturado_30d', 'markup_30d', 'total_gauss_30d', 'ultima_venta', 'ageing', 'cobertura']);
const MARGIN_SORTS = new Set(['markup', 'markup_siso', 'markup_30d', 'total_gauss_30d']);

/** Whether the user may sort by `key` (the server answers 403 otherwise). */
export const mayAuditSort = (key, { canSeeSales = false, canSeeMargin = false } = {}) =>
  key in AUDIT_SORTS && (!SALES_SORTS.has(key) || canSeeSales) && (!MARGIN_SORTS.has(key) || canSeeMargin);

/** The sort the audit applies: the asked one when the user may ask for it, else the total value, biggest first. */
export function effectiveAuditSort(sort, permissions) {
  if (sort?.key && mayAuditSort(sort.key, permissions)) return { key: sort.key, dir: sort.dir || AUDIT_SORTS[sort.key] };
  return DEFAULT_AUDIT_SORT;
}

/** The next sort of a header click: the same column flips its direction, another one starts at its own. */
export const nextAuditSort = (current, key) =>
  current.key === key ? { key, dir: current.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: AUDIT_SORTS[key] ?? 'desc' };

const csv = (values) => (values?.length > 0 ? values.join(',') : null);

// The board's store chips say `sin_tienda` for "no official store"; the audit's `tiendas` says `none`.
const storesParam = (stores) =>
  stores
    .split(',')
    .filter(Boolean)
    .map((store) => (store === 'sin_tienda' ? 'none' : store))
    .join(',');

/**
 * The filters on the PUBLICATIONS (a product's publications are asked under these alone), in the
 * audit's own vocabulary. Métricas' state names map one to one: its store chips (`storeFilter`, `sin_tienda` -> `none`)
 * to `tiendas`, `pubStatus` / `pubType` and their exclusions to `estado` / `tipo` / `estado_excluir` / `tipo_excluir`
 * (the same values: Métricas' sets are within the audit's), and "Promo aplicada" (`con` | `sin`) as is.
 */
export function auditPublicationParams({
  searchQuery = '',
  productFilters = {},
  storeFilter = '',
  pubStatus = [],
  pubType = [],
  pubStatusExclude = [],
  pubTypeExclude = [],
  promoAplicada = '',
}) {
  const params = {};
  const q = searchQuery.trim();
  if (q) params.q = q;
  for (const key of ['marcas', 'categorias', 'subcategorias', 'pms']) {
    const value = csv(productFilters[key]);
    if (value) params[key] = value;
  }
  if (storeFilter) params.tiendas = storesParam(storeFilter);
  for (const [param, values] of [
    ['estado', pubStatus],
    ['estado_excluir', pubStatusExclude],
    ['tipo', pubType],
    ['tipo_excluir', pubTypeExclude],
  ]) {
    const value = csv(values);
    if (value) params[param] = value;
  }
  if (promoAplicada) params.promo_aplicada = promoAplicada;
  return params;
}

/** The filters every audit request carries (the page, its groups' products, the export, the find): the publication
 * ones, the sales channel, Métricas' row filters (`rowParams`, `auditRowParams`' own) and the Período (`dateFrom` /
 * `dateTo`, YYYY-MM-DD). */
export function auditFilterParams({ canal = 'ml', dateFrom = '', dateTo = '', rowParams = {}, ...filters }) {
  const params = { ...auditPublicationParams(filters), ...rowParams };
  if (canal !== 'ml') params.canal = canal;
  if (dateFrom) params.date_from = dateFrom;
  if (dateTo) params.date_to = dateTo;
  return params;
}

const ROW_FILTERS = ['solo_con_ventas', 'ageing', 'ageing_exclude', 'alerts'];

/**
 * Métricas' filters on the audit's rows, out of the very params its KPIs are asked with (`board`,
 * `buildMetricasMLParams`), so the table and the KPIs can never read different ones. Stock is `product_stock` there
 * (the audit's `stock` is Publicaciones ML's). What only the KPIs show (Comparar con, Publicidad, Costos TP) goes along
 * just with an alert that reads it. `sinIva`: Por fuera's Facturado without VAT.
 */
export function auditRowParams(board, { canSeeRowFilters = true, sinIva = false } = {}) {
  const params = {};
  if (board.stock) params.product_stock = board.stock;
  if (board.stock_exclude) params.product_stock_exclude = board.stock_exclude;
  if (sinIva) params.con_iva = false;
  for (const key of ['costo', 'empresas', 'vendedores']) if (board[key]) params[key] = board[key];
  // They need Métricas' permission: the server answers 403 without it.
  if (!canSeeRowFilters) return params;
  for (const key of ROW_FILTERS) if (board[key]) params[key] = board[key];
  const alerts = (board.alerts ?? '').split(',');
  if (alerts.includes('margen_cayendo')) {
    params.comparar_con = board.comparar_con;
    if (board.publicidad) params.publicidad = board.publicidad;
  }
  if (board.costos_tp && (alerts.includes('margen_cayendo') || alerts.includes('sin_costo'))) params.costos_tp = true;
  return params;
}

/** The grouping the audit's KPIs are asked with, whatever a link says: they count products. */
export const AUDIT_BOARD_GROUP = 'product';

/**
 * What the audit adds to Métricas' own board params (`buildMetricasMLParams`) so its KPIs follow every filter on
 * screen: "Promo aplicada", the Stock read on the table's rows and, on Por fuera, the store, status and type of publication, which
 * that channel's board has no use for: there they keep the sales of the products with such a publication.
 */
export function auditBoardParams({
  canal = 'ml',
  storeFilter = '',
  pubStatus = [],
  pubType = [],
  pubStatusExclude = [],
  pubTypeExclude = [],
  promoAplicada = '',
  stock = [],
  stockExclude = [],
}) {
  const params = {};
  if (promoAplicada) params.promo_aplicada = promoAplicada;
  if (stock.length || stockExclude.length) params.stock_by_row = true;
  if (canal !== 'fuera') return params;
  for (const [param, value] of [
    ['stores', storeFilter || null],
    ['pub_status', csv(pubStatus)],
    ['pub_type', csv(pubType)],
    ['pub_status_exclude', csv(pubStatusExclude)],
    ['pub_type_exclude', csv(pubTypeExclude)],
  ]) {
    if (value) Object.assign(params, { [param]: value, fuera_by_publication: true });
  }
  return params;
}

/** What `/stock-audit/facets` is asked under: every filter that changes which products are listed. The channel, the
 * Período and what the ventas por fuera are read with only matter while a row filter reads the sales. */
export function auditFacetParams(options) {
  const { con_iva, ...params } = auditFilterParams(options);
  void con_iva;
  if (ROW_FILTERS.some((key) => key in params)) return params;
  const { canal, date_from, date_to, costo, empresas, vendedores, ...filters } = params;
  void canal, date_from, date_to, costo, empresas, vendedores;
  return filters;
}

/** `GET /ml-publications/view/stock-audit`: the filters, the level and its drill, the sort and the page. */
export function buildAuditoriaParams(options, { nivel = AUDIT_LEVELS[0], drill = {}, sort, permissions, limit, offset = 0 }) {
  const applied = effectiveAuditSort(sort, permissions);
  const params = { ...auditFilterParams(options), nivel, orden: applied.key, dir: applied.dir, limit, offset };
  if (drill.grupo_marca) params.grupo_marca = drill.grupo_marca;
  if (drill.grupo_categoria) params.grupo_categoria = drill.grupo_categoria;
  return params;
}

// The layout and presets view (backend `PresetVista` 'auditoria', gated by `ml_publicaciones.ver_auditoria_stock`).
export const AUDITORIA_LAYOUT_VISTA = 'auditoria';

/** What a preset keeps besides the columns: the level, the sort (`orden` / `dir` are the audit's here) and the filters
 * of the URL, as strings (the store keeps them opaquely). */
export function normalizeAuditPresetParams(params) {
  const entries = params instanceof URLSearchParams ? [...params.entries()] : Object.entries(params ?? {});
  const { orden, dir } = Object.fromEntries(entries);
  // The sort the audit opens with is no choice: kept, "Predeterminado" would read as modified on entry.
  const entrySort = orden === DEFAULT_AUDIT_SORT.key && (dir ?? DEFAULT_AUDIT_SORT.dir) === DEFAULT_AUDIT_SORT.dir;
  return Object.fromEntries(
    entries.filter(
      ([key, value]) =>
        typeof value === 'string' &&
        ((AUDIT_FILTER_PARAMS.includes(key) && value !== '') ||
          (key === 'nivel' && AUDIT_LEVELS.includes(value) && value !== AUDIT_LEVELS[0]) ||
          (key === 'orden' && !entrySort && value in AUDIT_SORTS) ||
          (key === 'dir' && !entrySort && (value === 'asc' || value === 'desc'))),
    ),
  );
}

/** A publication of the audit opens in Publicaciones ML, its panel, in a new tab: Métricas has no publication panel. */
export function openAuditPublication(item) {
  window.open(`/ml-publicaciones?sel=${encodeURIComponent(item.item_id)}`, '_blank', 'noopener');
}

/** The empty table's text: it speaks of stock only while the Stock filter asks for the products with it. */
export function auditEmptyMessage(params) {
  return params?.product_stock === 'anywhere' || params?.product_stock === 'con_stock'
    ? 'Ningún producto con stock coincide con los filtros'
    : 'Ningún producto coincide con los filtros';
}

/**
 * What the audit may show on a channel, as the backend gates it (`_fuera_view`, metricas-auditoria S1). ML: the sales
 * with `ml_metricas.ver`, the margin with `ml_metricas.ver_ganancia` too. Por fuera and Todo: the sales whenever the
 * channel is open (the backend 403s it otherwise); the margin needs `ml_metricas.ver_ganancia` (the current markup
 * columns are ML's), the channel's profit view and every Por fuera figure: the audit blanks none one by one.
 */
export function auditPermissions(canal, tienePermiso) {
  const ganancia = tienePermiso('ml_metricas.ver_ganancia');
  if (canal === 'ml') {
    const canSeeSales = tienePermiso('ml_metricas.ver');
    return { canSeeSales, canSeeMargin: canSeeSales && ganancia };
  }
  return {
    canSeeSales: true,
    canSeeMargin: ganancia && margenPermitido(canal, tienePermiso) && figurasOcultas(canal, tienePermiso).size === 0,
  };
}
