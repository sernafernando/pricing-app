/**
 * The Auditoría's request (metricas-auditoria S1-S6), out of Métricas ML's own state: the page's search and product
 * filters (marcas, categorías, subcategorías, PMs), the channel of its sales (`canal`, S1: only the sales columns
 * change), "Ocultar sin stock" (S6), and the audit's own level, drill, sort and page. The server narrows a PM to their
 * own products whatever is asked (S3).
 */

import { figurasOcultas, margenPermitido } from '../../../utils/metricasMlCanal';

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

const SALES_SORTS = new Set(['unidades_7d', 'unidades_30d', 'facturado_30d', 'markup_30d', 'total_gauss_30d', 'ultima_venta', 'ageing', 'cobertura']);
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

/** The filters every audit request carries (the page, its groups' products and the publications of a product). */
export function auditFilterParams({ canal = 'ml', searchQuery = '', productFilters = {}, ocultarSinStock = false }) {
  const params = {};
  const q = searchQuery.trim();
  if (q) params.q = q;
  for (const key of ['marcas', 'categorias', 'subcategorias', 'pms']) {
    const value = csv(productFilters[key]);
    if (value) params[key] = value;
  }
  if (canal !== 'ml') params.canal = canal;
  if (ocultarSinStock) params.ocultar_sin_stock = true;
  return params;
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

/** What a preset keeps besides the columns: the level and the sort, as strings (the store keeps them opaquely). */
export function normalizeAuditPresetParams(params) {
  const entries = params instanceof URLSearchParams ? [...params.entries()] : Object.entries(params ?? {});
  return Object.fromEntries(
    entries.filter(
      ([key, value]) =>
        typeof value === 'string' &&
        ((key === 'nivel' && AUDIT_LEVELS.includes(value) && value !== AUDIT_LEVELS[0]) ||
          (key === 'orden' && value in AUDIT_SORTS) ||
          (key === 'dir' && (value === 'asc' || value === 'desc'))),
    ),
  );
}

/** A publication of the audit opens in Publicaciones ML, its panel, in a new tab: Métricas has no publication panel. */
export function openAuditPublication(item) {
  window.open(`/ml-publicaciones?sel=${encodeURIComponent(item.item_id)}`, '_blank', 'noopener');
}

/** The empty table's text: it speaks of stock only while "Ocultar sin stock" (S6) leaves the rows without it out. */
export function auditEmptyMessage(ocultarSinStock) {
  return ocultarSinStock ? 'Ningún producto con stock coincide con los filtros' : 'Ningún producto coincide con los filtros';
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
