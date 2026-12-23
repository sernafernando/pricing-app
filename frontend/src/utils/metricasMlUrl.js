import { businessToday, calcularRangoPreset } from './dateRangePresets';
import { DIMENSION_OPTIONS } from './metricasMlLevels';
import { CANALES, COSTOS, DEFAULT_CANAL, DEFAULT_COSTO, canalInicial } from './metricasMlCanal';

/**
 * The Métricas ML view in the query string (metricas-ml-tablero U1, audit B3): a reload keeps it, and a filtered
 * view can be bookmarked or shared. Same convention as `usePublicacionesMLFilters`: CSV params, a param that holds
 * its default is never written. This module owns the view's defaults (`defaultView`).
 *
 * `readMetricasUrl` returns the whole view: the default where the URL says nothing or says something invalid. The
 * closed sets (period, compare, grouping, dimension, sort, the publication/alert/stock/ageing chips) and the ids
 * are checked, and an unknown value is dropped; the free text (search, brand and category names, the store chip)
 * goes as written -- the board answers for those. A preset period (`periodo=7d`) is read relative to today, so a
 * saved link keeps meaning "the last 7 days"; a custom one carries its dates (`periodo=custom&desde=&hasta=`).
 * The view modes (Publicidad, Costos TP), the page and the open rows stay out of it.
 *
 * The channel (vpf-metricas-canal-fe): `canal=fuera|todo` (ML, the default, is never written, so every existing link
 * keeps meaning what it meant), `costo=costo` (Costo D is the default) and the fuera filters `empresas` and
 * `vendedores` (free text, CSV). `canales` (the ones the viewer may use) moves a link to one it may.
 *
 * `auditoria`: the Auditoría de stock, the same view with another table. It lists the stock nobody sold too, so
 * "Solo con ventas" starts off there (`solo_ventas=1` turns it on), and what its table replaces (grouping, dimension,
 * the board's sort, Por fuera's summaries) is never read nor written. Its old `sin_stock=ocultar` is `stock=anywhere`.
 */

export const DEFAULT_PRESET = 'mesActual';
const PRESETS = new Set(['hoy', 'ayer', '3d', '7d', '14d', '30d', 'mesActual', '3m']);
const GROUP_BY = new Set(['product', 'publication', 'group']);
const COMPARE = new Set(['periodo_anterior', 'anio_anterior']);
const DIMENSIONS = new Set(DIMENSION_OPTIONS.map((option) => option.value));
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

// State key -> URL param and the values the board knows, for the chip lists.
// The board's sets (`board.PUB_STATUSES`, `PUB_TYPES`, `STOCK_BUCKETS`, `AGEING_BUCKETS`, `ALERTS`).
const PUB_STATUS = ['active', 'paused', 'closed', 'under_review'];
const PUB_TYPE = ['clasica', 'premium', 'catalogo', 'full'];
const STOCK = ['con_stock', 'sin_stock', 'sin_dato', 'anywhere'];
const AGEING = ['up_to_30', 'from_31_to_60', 'over_60'];
const LISTS = {
  pubStatus: ['estado', PUB_STATUS],
  pubType: ['tipo', PUB_TYPE],
  pubStatusExclude: ['estado_excluir', PUB_STATUS],
  pubTypeExclude: ['tipo_excluir', PUB_TYPE],
  alerts: ['alertas', ['sin_ventas_30d', 'ageing_60d', 'margen_cayendo', 'sin_producto', 'sin_costo']],
  stock: ['stock', STOCK],
  stockExclude: ['stock_excluir', STOCK],
  ageing: ['ageing', AGEING],
  ageingExclude: ['ageing_excluir', AGEING],
};
// `productFilters` key -> whether its values are ids (numbers) rather than names.
const PRODUCT_LISTS = { marcas: false, categorias: false, subcategorias: true, pms: true };

// Every param this module reads or writes: the others in the URL are not its to touch.
const OWN_PARAMS = [
  'periodo',
  'desde',
  'hasta',
  'comparar',
  'agrupar',
  'dimension',
  'q',
  'tienda',
  'solo_ventas',
  'orden',
  'dir',
  'canal',
  'costo',
  'empresas',
  'vendedores',
  'resumen',
  ...Object.keys(PRODUCT_LISTS),
  ...Object.values(LISTS).map(([param]) => param),
];

/**
 * What a Métricas ML preset saves and applies besides its columns (L60/L61): every board param of the URL -- period,
 * grouping, filters, channel, sort. The URL holds only what differs from the defaults (`writeMetricasUrl`), so a
 * param present is a choice; another page's params are never a preset's.
 */
export const METRICAS_PRESET_PARAMS = OWN_PARAMS;

/** The preset params of `params` (a URLSearchParams or a plain object), without empty values. */
export function normalizeMetricasPresetParams(params) {
  const entries = params instanceof URLSearchParams ? [...params.entries()] : Object.entries(params ?? {});
  return Object.fromEntries(
    entries.filter(([key, value]) => OWN_PARAMS.includes(key) && typeof value === 'string' && value !== ''),
  );
}

const LISTING_SORT = 'listing_kind';

/**
 * The default sort of a grouping. Publication rows go by listing type, Clásica first, then 3, 6, 9 and 12 cuotas
 * (owner, 2026-11-02: "primero ordene las clásicas, después las 3 cuotas, después las 6, etc"), the gross within
 * one type. Product rows mix every type and the grouped view's nodes have none: they go by gross.
 */
export function defaultSortFor(groupBy) {
  return groupBy === 'publication' ? { key: LISTING_SORT, desc: false } : { key: 'gross', desc: true };
}

const sameSort = (a, b) => a.key === b.key && a.desc === b.desc;

/**
 * The sort after the grouping changes from `from` to `to`: the default of `to` while the sort was the default of
 * `from`; a sort the user chose stays, except the listing type on the grouped view, which the board refuses.
 */
export function sortOnGroupChange(sort, from, to) {
  if (sameSort(sort, defaultSortFor(from))) return defaultSortFor(to);
  if (to === 'group' && sort.key === LISTING_SORT) return defaultSortFor(to);
  return sort;
}

// What the audit's own table replaces.
const TABLE_PARAMS = ['agrupar', 'dimension', 'orden', 'dir', 'resumen'];
/** The params an audit's preset keeps besides its level and sort: Métricas' filters and its own "Promo aplicada". */
export const AUDIT_FILTER_PARAMS = [...OWN_PARAMS.filter((param) => !TABLE_PARAMS.includes(param)), 'promo_aplicada'];

/** The alert of the sales with no product: the audit, a list of products, has no row for them. */
export const SIN_PRODUCTO = 'sin_producto';

/** The view with nothing chosen: the current month, by product, every filter off, by gross. */
export function defaultView(today = businessToday(), { auditoria = false } = {}) {
  return {
    range: { ...calcularRangoPreset(DEFAULT_PRESET, today), filtro: DEFAULT_PRESET },
    compararCon: 'periodo_anterior',
    groupBy: 'product',
    dimension: 'marca',
    searchQuery: '',
    productFilters: { marcas: [], categorias: [], subcategorias: [], pms: [] },
    storeFilter: '',
    ...Object.fromEntries(Object.keys(LISTS).map((key) => [key, []])),
    soloConVentas: !auditoria,
    sort: { key: 'gross', desc: true },
    canal: DEFAULT_CANAL,
    costo: DEFAULT_COSTO,
    empresas: [],
    vendedores: [],
    // Por fuera's "Resumen por vendedor" ('vendedores') or "Clientes" ('clientes') instead of the board's rows; '' = the rows.
    resumen: '',
  };
}

export const RESUMEN_VENDEDORES = 'vendedores';
export const RESUMEN_CLIENTES = 'clientes';
const RESUMENES = [RESUMEN_VENDEDORES, RESUMEN_CLIENTES];

const csv = (params, key) => (params.get(key) || '').split(',').filter(Boolean);

// A real calendar day: `2026-02-30` matches the pattern but is no date.
function isDate(value) {
  if (!ISO_DATE.test(value || '')) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(value);
}

function readRange(params, today) {
  const periodo = params.get('periodo');
  if (periodo === 'custom') {
    const desde = params.get('desde');
    const hasta = params.get('hasta');
    if (!isDate(desde) || !isDate(hasta) || desde > hasta) return undefined;
    return { desde, hasta, filtro: 'custom' };
  }
  if (!PRESETS.has(periodo)) return undefined;
  return { ...calcularRangoPreset(periodo, today), filtro: periodo };
}

export function readMetricasUrl(params, { sortKeys, today = businessToday(), canales = CANALES, auditoria = false }) {
  const view = defaultView(today, { auditoria });
  view.canal = canalInicial(CANALES.includes(params.get('canal')) ? params.get('canal') : DEFAULT_CANAL, canales);
  if (COSTOS.includes(params.get('costo'))) view.costo = params.get('costo');
  view.empresas = csv(params, 'empresas');
  view.vendedores = csv(params, 'vendedores');
  if (!auditoria && RESUMENES.includes(params.get('resumen'))) view.resumen = params.get('resumen');
  const range = readRange(params, today);
  if (range) view.range = range;
  if (COMPARE.has(params.get('comparar'))) view.compararCon = params.get('comparar');
  // Por fuera has no publication view (the board answers 422): such a link opens by product.
  if (!auditoria && GROUP_BY.has(params.get('agrupar')) && !(view.canal === 'fuera' && params.get('agrupar') === 'publication')) {
    view.groupBy = params.get('agrupar');
  }
  if (!auditoria && DIMENSIONS.has(params.get('dimension'))) view.dimension = params.get('dimension');
  if (params.get('q')) view.searchQuery = params.get('q');
  if (params.get('tienda')) view.storeFilter = params.get('tienda');
  if (['0', '1'].includes(params.get('solo_ventas'))) view.soloConVentas = params.get('solo_ventas') === '1';

  for (const [key, ids] of Object.entries(PRODUCT_LISTS)) {
    const values = csv(params, key);
    view.productFilters[key] = ids ? values.map(Number).filter(Number.isInteger) : values;
  }
  for (const [key, [param, known]] of Object.entries(LISTS)) {
    view[key] = csv(params, param).filter((value) => known.includes(value));
  }

  if (auditoria) {
    view.alerts = view.alerts.filter((alert) => alert !== SIN_PRODUCTO);
    const old = params.get('sin_stock') === 'ocultar' && !view.stock.length && !view.stockExclude.length;
    if (old) view.stock = ['anywhere'];
    return view;
  }

  view.sort = defaultSortFor(view.groupBy);
  const orden = params.get('orden');
  const dir = params.get('dir');
  // The listing type is no column: a link may name it wherever rows have a type (never on the grouped view).
  const known = sortKeys.has(orden) || (orden === LISTING_SORT && view.groupBy !== 'group');
  if (known && (dir === 'asc' || dir === 'desc')) view.sort = { key: orden, desc: dir === 'desc' };
  return view;
}

/** `current` with the view's params rewritten: what is at its default goes, a param of someone else stays. */
export function writeMetricasUrl(view, current = new URLSearchParams(), { auditoria = false } = {}) {
  const params = new URLSearchParams(current);
  OWN_PARAMS.forEach((param) => params.delete(param));
  if (auditoria) params.delete('sin_stock');
  const defaults = defaultView(undefined, { auditoria });
  const { range } = view;
  if (range.filtro === 'custom') {
    params.set('periodo', 'custom');
    params.set('desde', range.desde);
    params.set('hasta', range.hasta);
  } else if (range.filtro !== DEFAULT_PRESET) {
    params.set('periodo', range.filtro);
  }
  if (view.compararCon !== defaults.compararCon) params.set('comparar', view.compararCon);
  if (view.groupBy !== defaults.groupBy) params.set('agrupar', view.groupBy);
  if (view.dimension !== defaults.dimension) params.set('dimension', view.dimension);
  if (view.searchQuery) params.set('q', view.searchQuery);
  for (const key of Object.keys(PRODUCT_LISTS)) {
    if (view.productFilters[key]?.length) params.set(key, view.productFilters[key].join(','));
  }
  if (view.storeFilter) params.set('tienda', view.storeFilter);
  for (const [key, [param]] of Object.entries(LISTS)) {
    if (view[key].length) params.set(param, view[key].join(','));
  }
  if (view.soloConVentas !== defaults.soloConVentas) params.set('solo_ventas', view.soloConVentas ? '1' : '0');
  if (view.canal && view.canal !== DEFAULT_CANAL) params.set('canal', view.canal);
  if (view.costo && view.costo !== DEFAULT_COSTO) params.set('costo', view.costo);
  if (view.empresas?.length) params.set('empresas', view.empresas.join(','));
  if (view.vendedores?.length) params.set('vendedores', view.vendedores.join(','));
  if (view.resumen) params.set('resumen', view.resumen);
  if (!sameSort(view.sort, defaultSortFor(view.groupBy))) {
    params.set('orden', view.sort.key);
    params.set('dir', view.sort.desc ? 'desc' : 'asc');
  }
  return params;
}
