import { buildItemsParams } from '../../hooks/usePublicacionesMLFilters';

/**
 * The one place that reads `GET /ml-publications/view/groups` (router
 * `GroupNodeOut`, P7a) and builds the requests of the Agrupado tree, so the
 * tree depends only on what this returns.
 *
 * Node: `{kind, key, label, count, leaf, params, producto_item_id?, codigo?,
 * family_id?, item_id?}`. `key` travels back to the backend EXACTLY as it came
 * (brands and categories arrive percent-escaped: `%`, `,`); the label is what
 * is shown. `params` are the node's `/items` filters, ancestors included, to
 * put over the user's own; a `leaf`'s children are publications.
 *
 * Node aggregates (P7b): `negative_count`, `markup_min`, `markup_max`, sent
 * only with `ml_metricas.ver_ganancia`. A field the backend did not send is
 * `null` ("—" on screen), never a made-up 0. This is the only function that
 * names them, so a change of P7b's contract is a change here.
 */
export const GROUPS_PAGE = 100;
export const NO_GROUP = '__none__';

const KEY_ESCAPES = /%(25|2C)/g;
/** Inverse of the backend's `encode_key`: one pass, `%252C` is the text `%2C`. */
export const decodeKey = (key) => key.replace(KEY_ESCAPES, (_, hex) => String.fromCharCode(Number.parseInt(hex, 16)));
/** The backend's `encode_key`: a brand or category with `%` or `,` stays ONE value of a csv param. */
export const encodeKey = (text) => text.replace(/[%,]/g, (char) => (char === '%' ? '%25' : '%2C'));

const numberOrNull = (value) => (typeof value === 'number' ? value : null);

function readAggregates(raw, canSeeMargin) {
  if (!canSeeMargin) return { negativeCount: null, markup: null, markupSiso: null };
  const hasRange = 'markup_min' in raw || 'markup_max' in raw;
  const hasSiso = 'markup_siso_min' in raw || 'markup_siso_max' in raw;
  return {
    negativeCount: numberOrNull(raw.negative_count),
    markup: hasRange ? { min: numberOrNull(raw.markup_min), max: numberOrNull(raw.markup_max) } : null,
    // Markup actual c/ SO: the range of the node's publications, with the plain markup's rule.
    // `applies` (whether any has a sell out) comes only with "Costos TP" on.
    markupSiso: hasSiso
      ? {
          min: numberOrNull(raw.markup_siso_min),
          max: numberOrNull(raw.markup_siso_max),
          ...('markup_siso_applies' in raw ? { applies: raw.markup_siso_applies } : {}),
        }
      : null,
  };
}

/** A parent row's Tipo/Estado/Precio summary over ALL its publications (S6), as `/view/groups` and `/view/products`
 * send it: every reader gets it; empty when the backend sent none. */
export function readSummary(raw) {
  return {
    kindCounts: raw.kind_counts ?? {},
    statusCounts: raw.status_counts ?? {},
    priceMin: numberOrNull(raw.price_min),
    priceMax: numberOrNull(raw.price_max),
  };
}

export function readNode(raw, { canSeeMargin }) {
  return {
    kind: raw.kind,
    key: raw.key ?? '',
    label: raw.label || decodeKey(raw.key ?? ''),
    count: raw.count ?? 0,
    leaf: raw.leaf === true,
    params: raw.params ?? {},
    withoutProduct: raw.kind === 'producto' && raw.key === NO_GROUP,
    productoItemId: raw.producto_item_id ?? null,
    codigo: raw.codigo ?? null,
    familyId: raw.family_id ?? null,
    itemId: raw.item_id ?? null,
    colorMarcado: raw.color_marcado ?? null,
    colorHintGlobal: raw.color_hint_global ?? null,
    ...readAggregates(raw, canSeeMargin),
    ...readSummary(raw),
  };
}

export function readGroupsPage(data, { canSeeMargin }) {
  return {
    level: data?.level ?? null,
    nodes: (data?.nodes ?? []).map((raw) => readNode(raw, { canSeeMargin })),
    total: data?.total ?? 0,
  };
}

/**
 * The user's filters as `/groups` and the leaves' `/items` take them. The sort,
 * the page and the markup filters are the list's: the tree has no sort, pages
 * by its own offset, and `/groups` does not apply the markup filters (its
 * counts would disagree with the list under them), so they are not sent.
 */
function filterParams(filters) {
  const params = buildItemsParams(filters, 0, { canSeeMargin: false });
  for (const key of ['orden', 'dir', 'limit', 'offset']) delete params[key];
  // "Costos TP" is no filter: the nodes' and the leaves' markups follow it (empty without ml_metricas.ver_ganancia).
  if (filters.costos_tp) params.costos_tp = true;
  return params;
}

/** The children of the node `path` names (the roots for an empty path), in the tree grouped by `dimension`. */
export function buildGroupsParams(filters, { path, familias, dimension, offset }) {
  const params = { ...filterParams(filters), dimension, familias, limit: GROUPS_PAGE, offset };
  if (path.length > 0) params.path = path.join(',');
  return params;
}

/** The publications of a leaf node: its params over the user's, one page of 100. */
export function buildLeafParams(filters, node, offset) {
  // A product's (or a node's) publications by listing type, Clásica first, then 3, 6, 9 and 12 cuotas (owner,
  // 2026-11-02), and the most recent activity within one type.
  return { ...filterParams(filters), ...node.params, orden: 'tipo,actividad', dir: 'asc,desc', limit: GROUPS_PAGE, offset };
}
