import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { PROMO_TYPES } from '../constants/promoTypes';
import { COLORES_DISPONIBLES } from '../utils/productosConstants';
import { INGRESO_DIAS_DEFAULT, ingresoParams, leerIngresoDias } from '../components/exportFilterParams';

/**
 * usePublicacionesMLFilters -- URL state of the Publicaciones ML screen
 * (publicaciones-ml-vista P11a, S9.1). Every filter, the sort, the page and
 * the selection live in the query string, so a shared link or a reload shows
 * what the operator was looking at. Same convention as `useVentasMLFilters`:
 * CSV params, deleted (never written empty) when cleared.
 *
 * Two groups of params:
 *  - FILTERS (`FILTER_KEYS`): what the list is made of. Changing one goes back
 *    to page 1 and closes the selection, and asks the backend for fresh facet
 *    counts.
 *  - VIEW state (`pagina`, `sel`, `tab`, `prod`): moves inside the same result set.
 *    `prod` is the product row whose panel is open (`/view/products` `key`, `0` = "Sin producto").
 *    The sort (`orden`, `dir`) and the page size (`limite`) also go back to
 *    page 1 but need no new facets.
 *    `vista` (`precios` = the publication rows with Productos' prices, `producto` = the product rows,
 *    `agrupado` = the tree) and `familias` (family nodes in the tree)
 *    choose how the set is shown: they go back to page 1 and close the
 *    selection too, but are not filters (no new facets). So does `agrupar`,
 *    the dimension the tree is grouped by (`AGRUPAR_DIMENSIONS`, default marca).
 */
export const PAGE_SIZE = 50;
// Productos' sizes, 9999 being its "Todos": only the URL token of every row, never a cap (filas-sin-limite S1).
export const ALL_ROWS = 9999;
// "Todos" is not asked in one request: its rows come LAZY_CHUNK at a time as the list scrolls, until the list's total
// (filtros S4); it is one page, so it always starts at the first row.
export const LAZY_CHUNK = 500;
export const PAGE_SIZES = [25, 50, 100, 200, 500, ALL_ROWS];
// The tables render only the rows in view past this many (the 200, 500 and Todos pages), like Envíos Flex.
export const VIRTUALIZE_FROM = 100;
export const pageSizeLabel = (size) => (size === ALL_ROWS ? 'Todos' : String(size));
// The page's first row: "Todos" is a single page, so a page number (an old link's) never moves it.
export const pageOffset = (pagina, pageSize) => (pageSize === ALL_ROWS ? 0 : (pagina - 1) * pageSize);

const CSV_KEYS = [
  'estado',
  'estado_excluir',
  'tiendas',
  'marcas',
  'categorias',
  'subcategorias',
  'pms',
  'tipo',
  'vinculo',
  'stock',
  'evento',
  'colores',
];
// Productos' color filter (`?colores=`): its colors and `sin_color`, on the layer on show (`equipo`).
export const COLOR_FILTER_VALUES = [...COLORES_DISPONIBLES.filter((c) => c.id).map((c) => c.id), 'sin_color'];
// `markup_neg` is '1' or '' (a text key, so an inactive toggle reads as empty);
// the three markup params only exist for users with `ml_metricas.ver_ganancia`.
const TEXT_KEYS = ['q', 'familia', 'evento_desde', 'markup_neg', 'markup_min', 'markup_max'];
/**
 * Productos' "Filtros de Presencia", with Productos' URL keys and values (`useProductosFilters`): each one is a
 * single value or '' (no filter). `PRESENCE_PARAMS` is what each value asks the backend, the same params as
 * `GET /productos` (`construirFiltrosParams`).
 */
const PRESENCE_PARAMS = {
  rebate: { con_rebate: { con_rebate: true }, sin_rebate: { con_rebate: false } },
  oferta: { con_oferta: { con_oferta: true }, sin_oferta: { con_oferta: false } },
  webtransf: { con_web_transf: { con_web_transf: true }, sin_web_transf: { con_web_transf: false } },
  tiendanube: {
    con_descuento: { tn_con_descuento: true },
    sin_descuento: { tn_sin_descuento: true },
    no_publicado: { tn_no_publicado: true },
  },
  outofcards: { con_out_of_cards: { out_of_cards: true }, sin_out_of_cards: { out_of_cards: false } },
  precio: { con_precio: { con_precio: true }, sin_precio: { con_precio: false } },
  nuevos: { ultimos_7_dias: { nuevos_ultimos_7_dias: true } },
  // Productos' "Estado MLA": Activas (a product with an active publication) or Pausadas (publications, none active).
  estado_mla: { activa: { estado_mla: 'activa' }, pausada: { estado_mla: 'pausada' } },
  // Productos' "Ingresos" (D3d): first stock ever arrived, or back from 0, within `ingreso_dias` (INGRESO_DIAS_KEY).
  ingreso: { nuevos: { ingreso: 'nuevos' }, reingresos: { ingreso: 'reingresos' } },
};
export const PRESENCE_VALUES = Object.fromEntries(
  Object.entries(PRESENCE_PARAMS).map(([key, values]) => [key, Object.keys(values)]),
);
const PRESENCE_KEYS = Object.keys(PRESENCE_PARAMS);
/**
 * The Ingresos period in days, Productos' `ingreso_dias`: '' is the default 7 (never written), else an integer of
 * 1..365 as a string. Sent only with an `ingreso` type: the period alone is no filter.
 */
const INGRESO_DIAS_KEY = 'ingreso_dias';
/**
 * Productos' markup filters (`mkclasica` ... with `positivo` / `negativo`), its stored markups of the linked product:
 * a filter of the query (every view, the KPIs and the bulk set apply it), but a margin figure, so they are read from
 * the URL only for a user with `ml_metricas.ver_ganancia` -- the backend refuses them otherwise.
 */
const MARKUP_SIGN_PARAMS = {
  mkclasica: 'markup_clasica_positivo',
  mkrebate: 'markup_rebate_positivo',
  mkoferta: 'markup_oferta_positivo',
  mkwebtransf: 'markup_web_transf_positivo',
};
const MARKUP_SIGN_KEYS = Object.keys(MARKUP_SIGN_PARAMS);
const MARKUP_SIGNS = ['positivo', 'negativo'];
/** Productos' audit filter: its URL keys (`useProductosFilters`) and the `GET /productos` param each one sends. */
const AUDIT_CSV_PARAMS = { audit_usuarios: 'audit_usuarios', audit_tipos: 'audit_tipos_accion' };
const AUDIT_TEXT_PARAMS = { audit_desde: 'audit_fecha_desde', audit_hasta: 'audit_fecha_hasta' };
const AUDIT_KEYS = [...Object.keys(AUDIT_CSV_PARAMS), ...Object.keys(AUDIT_TEXT_PARAMS)];
/**
 * Productos' promo filter and its "Precios mayoristas" (`useProductosFilters`): `promo_tipos` (csv of
 * `PROMO_TYPES`), `promo_estado` ('' = disponible) and `pxq` ('con_pxq' or ''). Sent as `GET /productos` sends them
 * (`construirFiltrosParams`): the types with their state, else the state alone as the legacy booleans.
 */
const PROMO_TYPE_VALUES = PROMO_TYPES.map(({ type }) => type);
export const PROMO_STATES = ['aplicada', 'sin_aplicar'];
// "Promo aplicada" (auditoria-stock S9): `con` = a started promotion, `sin` = none started (candidates do not count).
export const PROMO_APLICADA_VALUES = ['con', 'sin'];
const PROMO_KEYS = ['promo_tipos', 'promo_estado', 'pxq', 'hay_mejores_ofertas', 'hay_mejores_excluido', 'promo_aplicada'];
/**
 * Productos' "Sin MLA" (`?mla=sin_mla`, Productos' value): in the Producto view, the products no publication is
 * linked to (`con_mla=false`). Only the product filters apply to them; the backend refuses the others (422).
 */
const MLA_KEY = 'mla';
export const SIN_MLA = 'sin_mla';
export const FILTER_KEYS = [
  ...TEXT_KEYS,
  ...CSV_KEYS,
  ...PRESENCE_KEYS,
  ...MARKUP_SIGN_KEYS,
  ...AUDIT_KEYS,
  ...PROMO_KEYS,
  MLA_KEY,
  INGRESO_DIAS_KEY,
];
// What a product without a publication has nothing to answer: turning Sin MLA on clears them. The audit and the
// markup sign filters stay: they read the product, and the backend applies them to Sin MLA too. The markup ranges
// never reach `/products`.
const PUBLICATION_ONLY_KEYS = ['estado', 'estado_excluir', 'tiendas', 'tipo', 'vinculo', 'evento', 'evento_desde',
  'familia', 'oferta', ...PROMO_KEYS];
// The ERP stock values ask the product; the others ask its publications.
const PRODUCT_STOCK_VALUES = ['erp_sin_stock', 'erp_con_stock'];

/** The `setFilters` updates that turn Sin MLA on: the flag, and the publication filters cleared. */
export function sinMlaUpdates(filters) {
  const cleared = Object.fromEntries(PUBLICATION_ONLY_KEYS.map((key) => [key, '']));
  return { ...cleared, stock: filters.stock.filter((value) => PRODUCT_STOCK_VALUES.includes(value)), [MLA_KEY]: SIN_MLA };
}

// `producto` = one row per product, opening into its publications (`/view/products`); `auditoria` = the stock audit,
// one row per base product with its variants (`/view/stock-audit`, `ml_publicaciones.ver_auditoria_stock`).
const VISTAS = ['publicacion', 'precios', 'producto', 'agrupado', 'auditoria'];
// The dimensions `GET /ml-publications/view/groups` takes, the default first; the picker offers exactly these.
// They are Métricas ML's five, in its order (`DIMENSION_OPTIONS`).
export const AGRUPAR_DIMENSIONS = ['marca', 'categoria', 'subcategoria', 'tienda', 'pm'];
// The Auditoría de stock's top level (auditoria-stock-niveles S1): its brands, its categories or its products, the
// brands first. `/view/stock-audit`'s `nivel`.
export const AUDIT_LEVELS = ['marca', 'categoria', 'producto'];
// A drill into a brand or a category (a group row's `grupo`): the audit's `grupo_marca` / `grupo_categoria`. It
// narrows the list like a filter, but "Limpiar filtros" is the way back to the top, not kept.
const AUDIT_DRILL_KEYS = ['grupo_marca', 'grupo_categoria'];
// How the result is shown, not what it is made of: kept by "Limpiar filtros".
const SHAPE_KEYS = ['vista', 'familias', 'agrupar', 'nivel'];
// The team whose color layer paints the rows ('' = the global layer, as in Productos): how the rows are looked at,
// so it neither resets the page nor goes away with "Limpiar filtros".
const LAYER_KEY = 'equipo';
// Which of Productos' price columns show (S11): Normal (clásica, rebate, oferta, web), Cuotas or PVP. Like the
// layer, how the rows are looked at: no request, no page reset, kept by "Limpiar filtros".
export const PRICE_MODES = ['normal', 'cuotas', 'pvp'];
const MODE_KEY = 'modo';
const KEPT_ON_RESET = [...SHAPE_KEYS, LAYER_KEY, MODE_KEY];
const DIRECTIONS = ['asc', 'desc'];
const SORT_KEYS = ['orden', 'dir', 'limite'];
// `abiertos`: the audit's opened rows (a JSON list of their keys), which a reload keeps and a new list closes.
const VIEW_KEYS = ['pagina', 'sel', 'tab', 'prod', 'abiertos'];
/**
 * What a column preset saves and applies besides its columns (pubml-columnas-presets S3, S8): the filters, the sort
 * and how the rows are looked at (`modo`, `agrupar`, `familias`, the layer `equipo`) -- never the view itself
 * (`vista`), the page size nor where the user stands (`VIEW_KEYS`).
 */
const PRESET_PARAM_KEYS = [...FILTER_KEYS, 'orden', 'dir', MODE_KEY, 'agrupar', 'familias', LAYER_KEY, 'nivel', ...AUDIT_DRILL_KEYS];
// A value equal to its default is no choice: `modo=normal`, `agrupar=marca` and `nivel=marca` read as their absence.
const PRESET_DEFAULTS = { [MODE_KEY]: 'normal', agrupar: 'marca', nivel: 'marca' };
// A link carrying any of these is a link that wins over the remembered preset (S6).
const LIST_PARAM_KEYS = [...FILTER_KEYS, 'orden', 'dir'];

/** The preset params of `params` (a URLSearchParams or a plain object), without empty or default values. */
export function normalizePresetParams(params) {
  const entries = params instanceof URLSearchParams ? [...params.entries()] : Object.entries(params ?? {});
  return Object.fromEntries(
    entries.filter(
      ([key, value]) =>
        PRESET_PARAM_KEYS.includes(key) && typeof value === 'string' && value !== '' && PRESET_DEFAULTS[key] !== value,
    ),
  );
}

/**
 * The sorts of the list. A column sort's key IS the backend's `orden`; `DEFAULT_DIRECTION` mirrors the backend's
 * default per sort. The Métricas ML sorts rank the whole filtered set by Métricas' figures and are the backend's
 * too: `ml_metricas.ver` for all of them, `ml_metricas.ver_ganancia` also for the margin ones (403 otherwise).
 */
/** The price columns (`priceColumns.jsx`) the list sorts by, by their markup like Productos: the backend's keys. */
export const PRICE_MARKUP_SORTS = new Set(['lista_clasica', 'lista_rebate', 'lista_oferta', 'lista_web']);

export const DEFAULT_DIRECTION = {
  actividad: 'desc',
  // Clásica first, then 3, 6, 9 and 12 cuotas (the backend's `listing_kind` rank).
  tipo: 'asc',
  titulo: 'asc',
  precio: 'asc',
  stock_erp: 'desc',
  stock_full: 'desc',
  stock_total: 'desc',
  // The linked product's, as Productos sorts them: A to Z, the cheapest first.
  codigo: 'asc',
  marca: 'asc',
  costo: 'asc',
  costo_si: 'asc',
  // Worst variation first: the most negative markup on top; with sell in / sell out alike.
  markup: 'asc',
  markup_siso: 'asc',
  // Productos' price headers sort by that list's markup, the worst first like the markup.
  ...Object.fromEntries([...PRICE_MARKUP_SORTS].map((key) => [key, 'asc'])),
  // Métricas' figures: highest first, as Métricas orders them.
  unidades_7d: 'desc',
  unidades_30d: 'desc',
  markup_30d: 'desc',
  markup_sell_30d: 'desc',
  facturado_30d: 'desc',
  total_gauss_30d: 'desc',
  // The stock audit's own figures (`STOCK_AUDIT_SORTS`): the biggest first; its product name A to Z.
  valor_total: 'desc',
  valor_erp: 'desc',
  valor_full: 'desc',
  unidades_total: 'desc',
  unidades_erp: 'desc',
  unidades_full: 'desc',
  promos_aplicadas: 'desc',
  descripcion: 'asc',
  // Its Rotación (rotacion S2): the worst first -- the oldest last sale, the most days of ageing and of coverage
  // (∞ on top), the lowest rotation.
  ultima_venta: 'asc',
  ageing: 'desc',
  cobertura: 'desc',
  rotacion: 'asc',
};

const SALES_SORTS = new Set([
  'unidades_7d',
  'unidades_30d',
  'facturado_30d',
  'markup_30d',
  'markup_sell_30d',
  'total_gauss_30d',
  // the audit's Rotación: the Board's figures (ml_metricas.ver)
  'ultima_venta',
  'ageing',
  'cobertura',
  'rotacion',
]);
const MARGIN_SORTS = new Set(['markup', 'markup_siso', 'markup_30d', 'markup_sell_30d', 'total_gauss_30d', 'costo', 'costo_si', ...PRICE_MARKUP_SORTS]);

/** Métricas' default (Facturado 30D) for who sees the sales; the activity otherwise. */
export const defaultSortFor = ({ canSeeSales = false } = {}) => (canSeeSales ? 'facturado_30d' : 'actividad');

/**
 * The list's default sort: the listing type first (owner, 2026-11-02: "primero ordene las clásicas, después las 3
 * cuotas, después las 6, etc"), then `defaultSortFor` within one type. A clicked column replaces both.
 */
const defaultSortKeys = (permissions) => [
  { key: 'tipo', dir: '' },
  { key: defaultSortFor(permissions), dir: '' },
];

const mayAsk = (orden, { canSeeSales = false, canSeeMargin = false }) =>
  (!SALES_SORTS.has(orden) || canSeeSales) && (!MARGIN_SORTS.has(orden) || canSeeMargin);

const resolved = ({ key, dir }) => ({ key, dir: dir || DEFAULT_DIRECTION[key] || 'desc' });

/**
 * The URL's sort (`orden` and `dir` as csv, Productos' multi-column sort) as `[{key, dir}]`, paired by position: a
 * blank key takes its direction with it, a repeated key counts once, `dir` is '' where the URL names none.
 */
// "Stock propio" (the published quantity, not a stock) left the table: an old link sorted by it opens without it.
const RETIRED_SORTS = new Set(['stock_propio']);

function askedSort(filters) {
  const dirs = (filters.dir ?? '').split(',');
  const sort = [];
  (filters.orden ?? '').split(',').forEach((raw, index) => {
    const key = raw.trim();
    if (!key || RETIRED_SORTS.has(key) || sort.some((entry) => entry.key === key)) return; // a repeated key counts once
    sort.push({ key, dir: DIRECTIONS.includes(dirs[index]) ? dirs[index] : '' });
  });
  return sort;
}

/**
 * Sorted by Código, a product's publications sit together: within it they go by listing type, Clásica first (owner,
 * 2026-11-04: "el orden también cuando estan varias publis del mismo producto juntas"), unless the sort names it.
 */
const withListingTypeWithinProduct = (sort) =>
  sort[0]?.key === 'codigo' && !sort.some(({ key }) => key === 'tipo')
    ? [sort[0], { key: 'tipo', dir: '' }, ...sort.slice(1)]
    : sort;

/** The URL's sort keys the user may ask for the publication list: any combination, figures included. The stock
 * audit's own keys (`STOCK_AUDIT_ONLY_SORTS`) mean nothing to `/items`: a link sorted by them opens the list without them. */
function listSort(filters, permissions) {
  return withListingTypeWithinProduct(
    askedSort(filters).filter(({ key }) => !STOCK_AUDIT_ONLY_SORTS.has(key) && mayAsk(key, permissions)),
  );
}

/**
 * The sort keys the list really applies, each with its direction: the URL's the user may ask for, else the default --
 * a link shared by someone with more permissions still opens the list. A key's direction is the URL's, or its own
 * default.
 */
export function effectiveSortKeys(filters, permissions = {}) {
  const asked = listSort(filters, permissions);
  return (asked.length > 0 ? asked : defaultSortKeys(permissions)).map(resolved);
}

/** The first of `effectiveSortKeys`: the column the header marks for screen readers. */
export function effectiveSort(filters, permissions = {}) {
  return effectiveSortKeys(filters, permissions)[0];
}

/**
 * What a header click asks of the sort `current` (`[{key, dir}]`): a plain click sorts by `key` alone (its default
 * direction first, the other way when it already leads alone or first); Shift+click, like Productos, adds `key` with
 * its default direction, flips it, then takes it out.
 */
export function nextSort(current, key, { shift = false } = {}) {
  const fallback = DEFAULT_DIRECTION[key] ?? 'desc';
  const flip = (dir) => (dir === 'asc' ? 'desc' : 'asc');
  if (!shift) {
    return current[0]?.key === key ? [{ key, dir: flip(current[0].dir) }] : [{ key, dir: fallback }];
  }
  const found = current.find((entry) => entry.key === key);
  if (!found) return [...current, { key, dir: fallback }];
  if (found.dir === fallback) return current.map((entry) => (entry.key === key ? { key, dir: flip(fallback) } : entry));
  return current.filter((entry) => entry.key !== key);
}

/** What the table header draws for `keys` (`[{key, dir}]`): the first key leads, `keys` numbers every column. */
export const headerSort = (keys) => ({ ...keys[0], keys });

/** `orden` / `dir` for `sort` (`[{key, dir}]`): '' for both when it is empty (the default sort). */
export function sortParams(sort) {
  return { orden: sort.map(({ key }) => key).join(','), dir: sort.map(({ dir }) => dir).join(',') };
}

/**
 * The sorts of the Producto view (`/view/products` `orden`): Métricas ML's figures of a product and its name. A sort
 * of the publication list the products have no figure for (price, stock...) is not one of them.
 */
export const PRODUCT_SORTS = [
  'titulo',
  'unidades_7d',
  'unidades_30d',
  'markup_30d',
  'markup_sell_30d',
  'facturado_30d',
  'total_gauss_30d',
];

/**
 * The sort the Producto view really applies: the URL's when the products can be sorted by it and the user may ask
 * for it, else Métricas' default (Facturado 30D) for who sees the sales and the name otherwise.
 */
export function effectiveProductSortKeys(filters, permissions = {}) {
  const asked = askedSort(filters);
  // A product without MLA has no Métricas figure: its rows go by name alone (the backend falls back the same way).
  if (filters.mla === SIN_MLA) return [resolved(asked.find(({ key }) => key === 'titulo') ?? { key: 'titulo', dir: '' })];
  // Every key combines here: the products are sorted by the database, figures included.
  const allowed = asked.filter(({ key }) => PRODUCT_SORTS.includes(key) && mayAsk(key, permissions));
  const fallback = { key: permissions.canSeeSales ? 'facturado_30d' : 'titulo', dir: '' };
  return (allowed.length > 0 ? allowed : [fallback]).map(resolved);
}

/** The first of `effectiveProductSortKeys`. */
export function effectiveProductSort(filters, permissions = {}) {
  return effectiveProductSortKeys(filters, permissions)[0];
}

/**
 * The sorts of the Auditoría de stock view (`/view/stock-audit` `orden`, one key): the stock and its value, the
 * product's name, and the Publicaciones view's sales and margin figures (same permissions, 403 otherwise).
 */
export const STOCK_AUDIT_SORTS = [
  'valor_total',
  'valor_erp',
  'valor_full',
  'unidades_total',
  'unidades_erp',
  'unidades_full',
  'promos_aplicadas',
  'descripcion',
  'unidades_7d',
  'unidades_30d',
  'facturado_30d',
  'total_gauss_30d',
  'markup_30d',
  'markup',
  'markup_siso',
  'ultima_venta',
  'ageing',
  'cobertura',
  'rotacion',
];
const STOCK_AUDIT_ONLY_SORTS = new Set([
  'valor_total',
  'valor_erp',
  'valor_full',
  'unidades_total',
  'unidades_erp',
  'unidades_full',
  'promos_aplicadas',
  'descripcion',
  'ultima_venta',
  'ageing',
  'cobertura',
  'rotacion',
]);
const STOCK_AUDIT_DEFAULT_SORT = 'valor_total';

/** The one sort the audit applies: the URL's first key when the audit sorts by it and the user may ask for it, else
 * the total value, biggest first. */
export function effectiveAuditSort(filters, permissions = {}) {
  const asked = askedSort(filters).find(({ key }) => STOCK_AUDIT_SORTS.includes(key) && mayAsk(key, permissions));
  return resolved(asked ?? { key: STOCK_AUDIT_DEFAULT_SORT, dir: '' });
}

/** The `GET /ml-publications/view/stock-audit` query: the list's filters (never the markup ones nor the layer, the
 * audit has neither), the audit's sort and the page. */
export function buildStockAuditParams(filters, pageSize = filters.limite ?? PAGE_SIZE, permissions = {}) {
  const params = withLayerOnlyForColors(buildItemsParams(filters, pageSize, { canSeeMargin: false }));
  const sort = effectiveAuditSort(filters, permissions);
  const level = {};
  if (filters.nivel) level.nivel = filters.nivel;
  for (const key of AUDIT_DRILL_KEYS) if (filters[key]) level[key] = filters[key];
  return { ...params, ...level, orden: sort.key, dir: sort.dir };
}

/** The `GET /ml-publications/view/stock-audit/export` query: the audit's own, every row (no page). */
export function buildStockAuditExportParams(filters, permissions = {}) {
  const { limit, offset, ...params } = buildStockAuditParams(filters, PAGE_SIZE, permissions);
  void limit, offset;
  return params;
}

const csv = (value) => (value ? value.split(',').filter(Boolean) : []);

/** The audit's opened rows from the URL (a JSON list of row keys); anything else opens none. */
function openedKeys(value) {
  if (!value) return [];
  try {
    const keys = JSON.parse(value);
    return Array.isArray(keys) ? keys.filter((key) => typeof key === 'string') : [];
  } catch {
    return [];
  }
}

// "Sin stock ML" (`sin_stock`, ML's available, a sum) and "Sin stock propio" (`propio_sin_stock`, the published
// quantity) left the screen: a saved or shared link that still carries them opens without them, never an error.
const RETIRED_STOCK = new Set(['sin_stock', 'propio_sin_stock']);

function currentStockValues(values) {
  return [...new Set(values.filter((value) => !RETIRED_STOCK.has(value)))];
}

function readFilters(params, { canSeeMargin = false } = {}) {
  const filters = {};
  for (const key of TEXT_KEYS) filters[key] = params.get(key) ?? '';
  for (const key of CSV_KEYS) filters[key] = csv(params.get(key));
  filters.stock = currentStockValues(filters.stock);
  filters.colores = filters.colores.filter((value) => COLOR_FILTER_VALUES.includes(value));
  for (const key of PRESENCE_KEYS) {
    const value = params.get(key);
    filters[key] = PRESENCE_VALUES[key].includes(value) ? value : '';
  }
  for (const key of MARKUP_SIGN_KEYS) {
    const value = params.get(key);
    filters[key] = canSeeMargin && MARKUP_SIGNS.includes(value) ? value : '';
  }
  const ingresoDias = leerIngresoDias(params.get(INGRESO_DIAS_KEY));
  filters[INGRESO_DIAS_KEY] = ingresoDias === INGRESO_DIAS_DEFAULT ? '' : String(ingresoDias);
  for (const key of Object.keys(AUDIT_CSV_PARAMS)) filters[key] = csv(params.get(key));
  for (const key of Object.keys(AUDIT_TEXT_PARAMS)) filters[key] = params.get(key) ?? '';
  filters.promo_tipos = csv(params.get('promo_tipos')).filter((type) => PROMO_TYPE_VALUES.includes(type));
  filters.promo_estado = PROMO_STATES.includes(params.get('promo_estado')) ? params.get('promo_estado') : '';
  filters.pxq = params.get('pxq') === 'con_pxq' ? 'con_pxq' : '';
  filters.hay_mejores_ofertas = ['1', 'true'].includes(params.get('hay_mejores_ofertas')) ? '1' : '';
  filters.hay_mejores_excluido = ['1', 'true'].includes(params.get('hay_mejores_excluido')) ? '1' : '';
  filters.promo_aplicada = PROMO_APLICADA_VALUES.includes(params.get('promo_aplicada')) ? params.get('promo_aplicada') : '';
  // One reading for the switch and the request: only `1` / `true` mean on.
  filters.markup_neg = ['1', 'true'].includes(params.get('markup_neg')) ? '1' : '';
  const vista = params.get('vista');
  filters.vista = VISTAS.includes(vista) ? vista : 'publicacion';
  filters.mla = filters.vista === 'producto' && params.get(MLA_KEY) === SIN_MLA ? SIN_MLA : '';
  // The tree's family nodes: '1' or '' (a toggle, off by default).
  filters.familias = ['1', 'true'].includes(params.get('familias')) ? '1' : '';
  const agrupar = params.get('agrupar');
  filters.agrupar = AGRUPAR_DIMENSIONS.includes(agrupar) ? agrupar : AGRUPAR_DIMENSIONS[0];
  const nivel = params.get('nivel');
  filters.nivel = AUDIT_LEVELS.includes(nivel) ? nivel : AUDIT_LEVELS[0];
  for (const key of AUDIT_DRILL_KEYS) filters[key] = params.get(key) ?? '';
  filters.abiertos = openedKeys(params.get('abiertos'));
  filters.orden = params.get('orden') ?? '';
  // One direction per `orden` key (csv); one that is not asc / desc is that key's default ('').
  const dirs = (params.get('dir') ?? '').split(',').map((dir) => (DIRECTIONS.includes(dir) ? dir : ''));
  filters.dir = dirs.some(Boolean) ? dirs.join(',') : '';
  const pagina = Number.parseInt(params.get('pagina'), 10);
  filters.pagina = Number.isInteger(pagina) && pagina >= 1 ? pagina : 1;
  const limite = Number.parseInt(params.get('limite'), 10);
  filters.limite = PAGE_SIZES.includes(limite) ? limite : PAGE_SIZE;
  filters.sel = params.get('sel') ?? '';
  filters.tab = params.get('tab') ?? '';
  filters.prod = params.get('prod') ?? '';
  filters.equipo = params.get(LAYER_KEY) ?? '';
  const modo = params.get(MODE_KEY);
  filters.modo = PRICE_MODES.includes(modo) ? modo : PRICE_MODES[0];
  return filters;
}

const isEmpty = (value) => value === null || value === undefined || value === '' || (Array.isArray(value) && value.length === 0);

/**
 * The `GET /ml-publications/view/items` query for these filters. The URL keeps
 * the store chips' vocabulary (`sin_tienda`); the backend's is `none`.
 * `vista`, `sel`, `tab`, `prod` and `pagina` never reach the backend as such.
 *
 * The markup filters and the margin sorts are sent only with `canSeeMargin`
 * (`ml_metricas.ver_ganancia`), the Métricas sorts only with `canSeeSales`
 * (`ml_metricas.ver`): the backend refuses them with a 403 otherwise, and a
 * link shared by someone who has the permission must still open the list for
 * someone who has not (with the default sort, see `effectiveSort`).
 */
export function buildItemsParams(
  filters,
  pageSize = filters.limite ?? PAGE_SIZE,
  { canSeeMargin = false, canSeeSales = false } = {},
) {
  const params = {};
  const q = filters.q.trim();
  if (q) params.q = q;
  for (const key of ['familia', 'evento_desde']) {
    if (filters[key]) params[key] = filters[key];
  }
  const asked = listSort(filters, { canSeeMargin, canSeeSales });
  if (asked.length > 0) {
    params.orden = asked.map(({ key }) => key).join(',');
    if (filters.dir) params.dir = asked.map((entry) => resolved(entry).dir).join(',');
  } else {
    // The default sort has to be asked for: the backend's own default is the activity alone. The directions too,
    // so the request says what the header shows instead of leaning on the backend's default.
    const keys = defaultSortKeys({ canSeeSales }).map(resolved);
    params.orden = keys.map(({ key }) => key).join(',');
    params.dir = keys.map(({ dir }) => dir).join(',');
  }
  if (canSeeMargin) {
    if (filters.markup_neg) params.markup_neg = true;
    for (const key of ['markup_min', 'markup_max']) {
      // The operator may type a decimal comma; the backend reads a point.
      const bound = filters[key].trim().replace(',', '.');
      if (bound) params[key] = bound;
    }
  }
  for (const key of CSV_KEYS) {
    // A filter set built before `colores` existed (a caller's own object) has no such key: nothing to send.
    const raw = filters[key] ?? [];
    const values = key === 'tiendas' ? raw.map((v) => (v === 'sin_tienda' ? 'none' : v)) : raw;
    if (values.length > 0) params[key] = values.join(',');
  }
  for (const key of PRESENCE_KEYS) {
    if (filters[key]) Object.assign(params, PRESENCE_PARAMS[key][filters[key]]);
  }
  if (params.ingreso) Object.assign(params, ingresoParams(params.ingreso, filters[INGRESO_DIAS_KEY]));
  for (const key of MARKUP_SIGN_KEYS) {
    if (filters[key]) params[MARKUP_SIGN_PARAMS[key]] = filters[key] === 'positivo';
  }
  for (const [key, param] of Object.entries(AUDIT_CSV_PARAMS)) {
    if (filters[key]?.length > 0) params[param] = filters[key].join(',');
  }
  for (const [key, param] of Object.entries(AUDIT_TEXT_PARAMS)) {
    if (filters[key]) params[param] = filters[key];
  }
  if (filters.promo_tipos?.length > 0) {
    params.promo_tipos = filters.promo_tipos.join(',');
    params.promo_estado = filters.promo_estado || 'disponible';
  } else if (filters.promo_estado === 'aplicada') {
    params.con_promo_aplicada = true;
  } else if (filters.promo_estado === 'sin_aplicar') {
    params.con_promo_sin_aplicar = true;
  }
  if (filters.pxq === 'con_pxq') params.con_pxq = true;
  if (filters.hay_mejores_ofertas === '1') params.hay_mejores_ofertas = true;
  if (filters.hay_mejores_excluido === '1') params.hay_mejores_excluido = true;
  if (filters.promo_aplicada) params.promo_aplicada = filters.promo_aplicada;
  if (filters.equipo) params.equipo_id = filters.equipo;
  params.limit = pageSize;
  params.offset = pageOffset(filters.pagina, pageSize);
  return params;
}

/**
 * The `GET /ml-publications/view/products` query: the list's filters, the Producto view's own sort and the page.
 * Never the markup filters: `/products` does not apply them (its figures are Métricas', over the whole selection).
 */
export function buildProductsParams(filters, pageSize = filters.limite ?? PAGE_SIZE, permissions = {}) {
  const { orden, dir, ...params } = buildItemsParams(filters, pageSize, { canSeeMargin: false });
  void orden, dir;
  return { ...params, ...sinMlaParam(filters), ...sortParams(effectiveProductSortKeys(filters, permissions)) };
}

/**
 * The CSV export's query for the current view: exactly what its list asks (`/items` for Publicación, `/products` for
 * Producto, with the same permissions), without the page -- the file holds every row of the list, in its order.
 */
export function buildExportParams(filters, permissions = {}) {
  const build = filters.vista === 'producto' ? buildProductsParams : buildItemsParams;
  const { limit, offset, ...params } = build(filters, undefined, permissions);
  void limit, offset;
  return withLayerOnlyForColors(params);
}

const MARKUP_KEYS = ['markup_neg', 'markup_min', 'markup_max'];

// Only the product reads (`/products`, its export, the bulk set) take it: the publication views have no such rows.
const sinMlaParam = (filters) => (filters.mla === SIN_MLA ? { con_mla: false } : {});

/**
 * The strip, the bulk set and the export show no row color, so they never ask the layer -- unless the color filter
 * is on: then the layer says which products it keeps, and they must count the very products the list shows.
 */
function withLayerOnlyForColors(params) {
  if (params.colores) return params;
  const { equipo_id, ...rest } = params;
  void equipo_id;
  return rest;
}

/** True when a markup filter narrows the list. The list applies it after the query, so the KPIs cannot. */
export const hasMarkupFilter = (filters) => MARKUP_KEYS.some((key) => filters[key] !== '');

/**
 * The `GET /ml-publications/view/kpis` query: the list's filters plus the strip's own `periodo`. No paging, no
 * sort, and never the markup filters (the backend computes the strip before them): the strip says so instead.
 */
export function buildKpiParams(filters, periodo) {
  const { orden, dir, limit, offset, ...params } = withLayerOnlyForColors(
    buildItemsParams(filters, 1, { canSeeMargin: false }),
  );
  void orden, dir, limit, offset;
  // The Producto view's rows ask mejor oferta of the product (any of its publications) and the color of the product
  // (never a publication's own); its strip asks them the same way, so the strip counts the publications the rows hold.
  if (filters.vista === 'producto' && filters.oferta) params.oferta_por_producto = true;
  if (filters.vista === 'producto' && params.colores) params.color_por_producto = true;
  return { ...params, periodo };
}

/**
 * The `GET /ml-publications/view/product-ids` query: the products a bulk pricing action acts on are the linked
 * products of the publications these filters select, asked exactly as the KPI strip asks its publications (the
 * list's filters, mejor oferta and color of the product in the Producto view), with no sort nor paging. The markup filters are
 * left to the caller: `BulkActions` adds them exactly as `/items` gets them, only where the list applies them.
 */
export function buildProductIdsParams(filters) {
  const { periodo, ...params } = buildKpiParams(filters);
  void periodo;
  return { ...params, ...sinMlaParam(filters) };
}

/**
 * The `GET /ml-publications/view/stats` query (Productos' stat cards, S12d4): they count the linked products of the
 * very set a bulk action takes, so they ask as `/product-ids` does. In the Producto view the "Oferta sin Rebate" card
 * counts the offer of the product, as the list it opens does, even before the offer filter is set.
 */
export function buildStatsParams(filters) {
  const params = buildProductIdsParams(filters);
  // The Producto view also asks Productos' Sin MLA card (S12d4c).
  if (filters.vista === 'producto') Object.assign(params, { oferta_por_producto: true, tarjetas_sin_mla: true });
  return params;
}

export function usePublicacionesMLFilters({ canSeeMargin = false } = {}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const filters = useMemo(() => readFilters(searchParams, { canSeeMargin }), [searchParams, canSeeMargin]);

  // Stable while only the page / sort / selection change: the page compares
  // it to know when the facet counts must be asked for again.
  // With a color filter on, the layer chooses the colored products, so it is part of the set.
  const filterKey = useMemo(
    () => JSON.stringify([...FILTER_KEYS.map((key) => filters[key]), filters.colores?.length ? filters.equipo : '']),
    [filters],
  );

  // `options` are the router's navigate options (`{ replace: true }`: a change the user did not make, like the default
  // layer on entry, leaves no history entry to go back to).
  const setFilters = useCallback(
    (updates, options) => {
      setSearchParams((prev) => {
        const next = new URLSearchParams(prev);
        for (const [key, value] of Object.entries(updates)) {
          if (isEmpty(value)) next.delete(key);
          else next.set(key, Array.isArray(value) ? value.join(',') : String(value));
        }
        const changed = Object.keys(updates);
        const touchesList = changed.some(
          (key) => FILTER_KEYS.includes(key) || SORT_KEYS.includes(key) || SHAPE_KEYS.includes(key) || AUDIT_DRILL_KEYS.includes(key),
        );
        if (touchesList) {
          for (const key of VIEW_KEYS) if (!changed.includes(key)) next.delete(key);
        }
        return next;
      }, options);
    },
    [setSearchParams],
  );

  // Clears the filters, the sort and the page; the view (`vista`, `familias`, `agrupar`) and the color layer are how
  // the operator looks at the result, not filters, so they stay.
  const resetFilters = useCallback(
    () =>
      setSearchParams((prev) => {
        const next = new URLSearchParams();
        for (const key of KEPT_ON_RESET) if (prev.has(key)) next.set(key, prev.get(key));
        return next;
      }),
    [setSearchParams],
  );

  const presetParams = useMemo(() => normalizePresetParams(searchParams), [searchParams]);
  const hasListParams = LIST_PARAM_KEYS.some((key) => searchParams.get(key));

  // A preset's params replace every preset param of the URL at once (one history entry); the view and the page size
  // stay, and like any filter change it goes back to page 1 and closes the selection. `options.vista` also switches
  // the view in that same entry (a preset made in another view, owner 2026-12-14).
  const applyPresetParams = useCallback(
    (params, { vista, ...options } = {}) =>
      setSearchParams((prev) => {
        const next = new URLSearchParams();
        for (const [key, value] of prev) {
          if (!PRESET_PARAM_KEYS.includes(key) && !VIEW_KEYS.includes(key)) next.append(key, value);
        }
        if (vista === 'publicacion') next.delete('vista');
        else if (vista) next.set('vista', vista);
        for (const [key, value] of Object.entries(normalizePresetParams(params))) next.set(key, value);
        return next;
      }, options),
    [setSearchParams],
  );

  return { filters, filterKey, setFilters, resetFilters, presetParams, hasListParams, applyPresetParams };
}

export default usePublicacionesMLFilters;
