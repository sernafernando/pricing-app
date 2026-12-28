/**
 * Fixtures shaped like `GET /ml-publications/view/items` (router
 * `ml_publications_view.py`, `ItemsResponse`). Every field, name and type is the
 * backend's; nothing here is an invention of the screen. The response is
 * serialised with `response_model_exclude_unset`, so `last_event` exists only
 * while `events_enabled` and `facets` only when the request asked for them.
 */
import capture from '../../components/publicacionesMl/panel/fixtures/eventsHistory_MLA1402898289_20261016.json';

const ITEM_DEFAULTS = {
  title: null,
  thumbnail: null,
  permalink: null,
  status: 'active',
  sub_status: [],
  listing_type_id: 'gold_special',
  listing_kind: 'clasica',
  catalog_listing: false,
  logistic_type: 'xd_drop_off',
  is_full: false,
  official_store_id: null,
  store_label: null,
  ml_brand: null,
  family_id: null,
  family_name: null,
  user_product_id: null,
  variations_count: 0,
  gone: false,
  gone_at: null,
  price: { amount: null, source: null, regular_amount: null, promotion_type: null, campaign: null, pricelist_id: null },
  stock: { available: null, full: null, own: null, as_of: null },
  link: { state: 'no_evaluado', producto_item_id: null, codigo: null, descripcion: null, marca: null },
  last_activity_at: null,
};

export const makeItem = (overrides) => ({ ...ITEM_DEFAULTS, ...overrides });

export const ITEMS = [
  makeItem({
    item_id: 'MLA1100000001',
    title: 'Router TP-Link Archer AX55 Wi-Fi 6 Dual Band 3000 Mbps',
    thumbnail: null,
    permalink: 'https://articulo.mercadolibre.com.ar/MLA-1100000001-router-tp-link-archer-ax55-_JM',
    status: 'active',
    listing_type_id: 'gold_pro',
    listing_kind: 'cuotas_6',
    logistic_type: 'fulfillment',
    is_full: true,
    official_store_id: 471846,
    store_label: 'TP-Link',
    ml_brand: 'TP-Link',
    family_id: 7001,
    family_name: 'Archer AX55',
    price: {
      amount: 98500.5,
      source: 'sale_price',
      regular_amount: 112000,
      promotion_type: 'DEAL',
      campaign: 'Hot Sale',
      pricelist_id: 12,
    },
    stock: { available: 34, full: 20, own: 14, as_of: '2026-10-08T09:30:00Z' },
    link: {
      state: 'auto',
      producto_item_id: 4101,
      codigo: 'ARCHER-AX55',
      descripcion: 'Router Archer AX55',
      marca: 'TP-LINK',
    },
    last_activity_at: '2026-10-08T10:05:00Z',
    last_event: { event_type: 'price_changed', observed_at: '2026-10-08T10:05:00Z' },
  }),
  makeItem({
    item_id: 'MLA1100000002',
    title: 'Cartucho Epson 544 Negro Original Ecotank L3110 L3150 65 ml',
    permalink: 'https://articulo.mercadolibre.com.ar/MLA-1100000002-cartucho-epson-544-_JM',
    status: 'paused',
    sub_status: ['out_of_stock'],
    official_store_id: 57997,
    store_label: 'Gauss',
    ml_brand: 'Epson',
    price: { amount: 18900, source: 'productos_fallback', regular_amount: null, promotion_type: null, campaign: null, pricelist_id: null },
    stock: { available: 0, full: null, own: 0, as_of: null },
    link: { state: 'manual', producto_item_id: 4102, codigo: 'EP-544-BK', descripcion: 'Tinta Epson 544 negro', marca: 'EPSON' },
    last_activity_at: '2026-10-07T18:00:00Z',
    last_event: { event_type: 'stock_depleted', observed_at: '2026-10-07T18:00:00Z' },
  }),
  makeItem({
    item_id: 'MLA1100000003',
    title: null,
    permalink: null,
    status: null,
    price: { amount: null, source: null, regular_amount: null, promotion_type: null, campaign: null, pricelist_id: null },
    last_activity_at: null,
  }),
  makeItem({
    item_id: 'MLA1100000004',
    title: 'Mouse inalámbrico Logitech M170 gris',
    permalink: 'https://articulo.mercadolibre.com.ar/MLA-1100000004-mouse-logitech-m170-_JM',
    status: 'closed',
    gone: true,
    gone_at: '2026-10-01T00:00:00Z',
    variations_count: 3,
    price: { amount: 12500, source: 'item_price', regular_amount: null, promotion_type: null, campaign: null, pricelist_id: 12 },
    stock: { available: 5, full: null, own: null, as_of: null },
    link: { state: 'sin_producto', producto_item_id: null, codigo: null, descripcion: null, marca: null },
    last_activity_at: '2026-10-01T09:00:00Z',
  }),
];

const withoutLastEvent = (item) => {
  const { last_event: _ignored, ...rest } = item;
  return rest;
};

export const DATA_STATE_OK = {
  available: true,
  generated_at: '2026-10-08T10:00:00Z',
  store_empty: false,
  kill_switch: false,
  degraded: false,
  degradations: [],
  sections_failed: [],
};

export const FACETS = {
  status: { active: 180, paused: 40, closed: 12, gone: 3 },
  stores: { 471846: 90, 57997: 110, none: 35 },
  marcas: { 'TP-LINK': 90, EPSON: 60 },
  listing: { clasica: 120, premium: 100, catalogo: 30, full: 55 },
  link: { auto: 150, manual: 40, sin_producto: 25, conflicto: 2, no_evaluado: 18 },
  stock: { sin_stock: 14, full_sin_stock: 6 },
  // Each chip group's "Todas": the rows without that group's own selection.
  totals: { status: 235, stores: 235, listing: 235, link: 235, stock: 235 },
  total: 235,
};

export const ITEMS_RESPONSE = {
  items: ITEMS,
  total: 235,
  limit: 50,
  offset: 0,
  can_see_margin: false,
  events_enabled: true,
  data_state: DATA_STATE_OK,
};

/** `GET /view/kpis` without `ver_ganancia`: the profit figures are absent, not null (`response_model_exclude_unset`). */
export const KPIS_RESPONSE = {
  period: { date_from: '2026-09-10', date_to: '2026-10-09', prev_from: '2026-08-11', prev_to: '2026-09-09' },
  kpis: {
    units: { value: 1240, delta_pct: 12.5, series: [30, 42, 38, 51, 47, 40, 44] },
    gross: { value: 18450320.5, delta_pct: -3.2, series: [400000, 520000, 480000, 610000, 590000, 500000, 540000] },
    rows_with_sales: { value: 88, of_total: 235 },
    ageing: { avg_days: 41.6, up_to_30: 120, from_31_to_60: 70, over_60: 45 },
  },
  mla_count: 235,
  can_see_margin: false,
};

/** The same strip with `ver_ganancia`: Total Gauss and markup ride along. */
export const KPIS_RESPONSE_MARGIN = {
  ...KPIS_RESPONSE,
  kpis: {
    ...KPIS_RESPONSE.kpis,
    total_gauss: { value: 3120450.25, delta_pct: 4.1, series: [90000, 110000, 100000, 130000, 120000, 105000, 115000] },
    markup: { value: 18.4, delta_pp: -1.2, series: [18, 19, 18.5, 18.2, 18.9, 18.1, 18.4] },
  },
  can_see_margin: true,
};

export const itemsResponse = (overrides = {}) => ({ ...ITEMS_RESPONSE, ...overrides });

/** The same page with the events flag off: no `last_event` key at all. */
export const ITEMS_RESPONSE_EVENTS_OFF = {
  ...ITEMS_RESPONSE,
  events_enabled: false,
  items: ITEMS.map(withoutLastEvent),
};

/**
 * `GET /ml-publications/view/items/{item_id}/variations` (router
 * `ml_publications_view.py`, `VariationsResponse`; P6c). `costo` and `markup`
 * exist only with `ml_metricas.ver_ganancia`; `link.inherited` says the product
 * is the item-level one because the variation has no link of its own.
 */
export const makeVariation = (overrides) => ({
  variation_id: 1,
  seller_sku: null,
  user_product_id: null,
  available_quantity: 0,
  sold_quantity: 0,
  attributes: [],
  link: { state: 'no_evaluado', inherited: false, producto_item_id: null, codigo: null, descripcion: null, marca: null },
  ...overrides,
});

export const VARIATIONS = [
  makeVariation({
    variation_id: 9001,
    seller_sku: 'ARCH-AX55-N',
    user_product_id: 'MLAU100001',
    attributes: [{ name: 'Color', value: 'Negro' }],
    link: { state: 'auto', inherited: false, producto_item_id: 4101, codigo: 'ARCHER-AX55', descripcion: 'Router Archer AX55 negro', marca: 'TP-LINK' },
    available_quantity: 14,
    sold_quantity: 120,
    costo: { amount: 41000.5, currency: 'ARS' },
    markup: { value: 12.5, reason: 'ok' },
  }),
  makeVariation({
    variation_id: 9002,
    seller_sku: 'ARCH-AX55-B',
    user_product_id: 'MLAU100002',
    attributes: [{ name: 'Color', value: 'Blanco' }],
    link: { state: 'manual', inherited: true, producto_item_id: 4102, codigo: 'ARCHER-AX55-B', descripcion: 'Router Archer AX55 blanco', marca: 'TP-LINK' },
    available_quantity: 0,
    sold_quantity: 40,
    costo: { amount: 520, currency: 'USD' },
    markup: { value: -4.2, reason: 'ok' },
  }),
  makeVariation({
    variation_id: 9003,
    seller_sku: null,
    attributes: [{ name: 'Color', value: 'Gris' }],
    link: { state: 'sin_producto', inherited: false, producto_item_id: null, codigo: null, descripcion: null, marca: null },
    available_quantity: 3,
    sold_quantity: 0,
    costo: null,
    markup: { value: null, reason: 'sin_vinculo' },
  }),
];

export const VARIATIONS_RESPONSE = {
  item_id: 'MLA1100000005',
  can_see_margin: true,
  variations: VARIATIONS,
  ads: { available: false, reason: 'no_data', requested: false, applied: false, date_from: null, date_to: null },
};

/** A publication with variations and a markup range, for the expandable row. */
export const VARIATION_ITEM = makeItem({
  item_id: 'MLA1100000005',
  title: 'Router TP-Link Archer AX55 por color',
  permalink: 'https://articulo.mercadolibre.com.ar/MLA-1100000005-router-archer-_JM',
  variations_count: 3,
  price: { amount: 98500.5, source: 'sale_price', regular_amount: null, promotion_type: null, campaign: null, pricelist_id: 12 },
  stock: { available: 17, full: null, own: 17, as_of: null },
  markup: { min: -4.2, max: 12.5, worst: -4.2, any_negative: true, reason: 'ok', partial: 1, ads: null },
});

/**
 * `GET /ml-publications/view/groups` (router `ml_publications_view.py`,
 * `GroupsResponse` / `GroupNodeOut`; P7a). A brand or category key arrives
 * percent-escaped (`%`, `,`); `params` are the node's `/items` filters,
 * ancestors included. `negative_count`, `markup_min` and `markup_max` are the
 * node aggregates of P7b (only with `ver_ganancia`; not built yet when this was
 * written, shaped after the design).
 */
/** A parent row's Tipo/Estado/Precio summary over its `count` publications (S6), as the backend sends it: two kinds,
 * one paused publication, and a price range (one price when it holds a single publication). */
export const summaryOf = (count) => {
  const clasica = Math.ceil((count * 2) / 3);
  const pick = (entries) => Object.fromEntries(entries.filter(([, n]) => n > 0));
  return {
    kind_counts: pick([['clasica', clasica], ['cuotas_6', count - clasica]]),
    status_counts: pick([['active', count > 1 ? count - 1 : count], ['paused', count > 1 ? 1 : 0]]),
    price_min: count > 0 ? 45999 : null,
    price_max: count > 1 ? 189999.5 : count > 0 ? 45999 : null,
  };
};

export const makeNode = (overrides) => ({
  kind: 'marca',
  key: 'TP-LINK',
  label: 'TP-LINK',
  count: 90,
  leaf: false,
  params: { marcas: 'TP-LINK' },
  ...summaryOf(overrides?.count ?? 90),
  ...overrides,
});

export const groupsResponse = (level, nodes, overrides = {}) => ({
  level,
  path: [],
  nodes,
  total: nodes.length,
  limit: 100,
  offset: 0,
  familias: false,
  ...overrides,
});

export const BRAND_NODES = [
  makeNode({ negative_count: 4, markup_min: -6.5, markup_max: 38.2, markup_siso_min: -2.5, markup_siso_max: 41.7 }),
  makeNode({ key: 'EPSON', label: 'EPSON', count: 60, params: { marcas: 'EPSON' }, negative_count: 0, markup_min: 8.1, markup_max: 22 }),
  makeNode({ key: 'TP%2CLINK', label: 'TP,LINK', count: 7, params: { marcas: 'TP%2CLINK' }, negative_count: 0, markup_min: null, markup_max: null }),
  makeNode({ key: '__none__', label: 'Sin marca', count: 25, params: { marcas: '__none__' }, negative_count: 0, markup_min: null, markup_max: null }),
];

export const PRODUCT_NODES = [
  makeNode({
    kind: 'producto',
    key: '4101',
    label: 'Router Archer AX55',
    count: 3,
    leaf: true,
    params: { marcas: 'TP-LINK', categorias: 'ROUTERS', subcategorias: '55', producto: '4101' },
    producto_item_id: 4101,
    codigo: 'ARCHER-AX55',
    negative_count: 1,
    markup_min: -6.5,
    markup_max: 30,
  }),
  makeNode({
    kind: 'producto',
    key: '__none__',
    label: 'Sin producto',
    count: 2,
    leaf: true,
    params: { marcas: 'TP-LINK', categorias: 'ROUTERS', subcategorias: '55', sin_producto: 'true' },
    negative_count: 0,
    markup_min: null,
    markup_max: null,
  }),
];

/**
 * `GET /ml-publications/view/items/{item_id}` (router `ml_publications_view.py`,
 * `ItemDetailResponse`; P8a). `item` is every `ml_items` column but the body and
 * its hash; `extra` is the whitelisted part of the body (`view/detail.py`, every
 * key present, `null` when the body lacks it). `replenishment` is `null` when
 * the publication is not Full. `markup_breakdown` exists only with
 * `ml_metricas.ver_ganancia` and may be `null`.
 */
export const REPLENISHMENT_OK = {
  status: 'ok',
  content_missing: null,
  period: '30d',
  units_30d: 42,
  gmv_30d: 4137021.5,
  currency: 'ARS',
  units_7d: 9,
  units_14d: 20,
  units_21d: 31,
  days_out_of_stock_21d: 2,
  shipping_urgency: 'normal',
  total_stock: 20,
  minimum_distributable_stock: 4,
  history_through: '2026-10-05',
  fetched_at: '2026-10-08T08:00:00Z',
};

/** What a Full publication shows before its first replenishment answer: every figure null. */
export const REPLENISHMENT_EMPTY = {
  status: 'never_fetched',
  content_missing: null,
  period: null,
  units_30d: null,
  gmv_30d: null,
  currency: null,
  units_7d: null,
  units_14d: null,
  units_21d: null,
  days_out_of_stock_21d: null,
  shipping_urgency: null,
  total_stock: null,
  minimum_distributable_stock: null,
  history_through: null,
  fetched_at: null,
};

export const FRESHNESS = [
  { resource: 'items', state: 'ok', fetched_at: '2026-10-08T09:30:00Z', last_checked_at: '2026-10-08T09:45:00Z', http_status: 200 },
  { resource: 'stock', state: 'ok', fetched_at: '2026-10-08T09:30:00Z', last_checked_at: '2026-10-08T09:45:00Z', http_status: 200 },
  { resource: 'replenishment', state: 'ok', fetched_at: '2026-10-08T08:00:00Z', last_checked_at: '2026-10-08T09:00:00Z', http_status: 200 },
];

export const MARKUP_BREAKDOWN = {
  variation_id: null,
  price: 98500.5,
  price_source: 'sale_price',
  pricelist_id: 12,
  installments: 6,
  comision_pct: 13.5,
  comision_total: 13297.57,
  costo_envio: 4200,
  envio_source: 'erp',
  limpio: 81002.93,
  costo_ars: 64000,
  markup: 26.5,
};

/** Every `ml_items` column the detail returns (the body and its hash are not among them). */
export const ITEM_COLUMNS = {
  item_id: 'MLA1100000001',
  site_id: 'MLA',
  seller_id: 123456789,
  title: 'Router TP-Link Archer AX55 Wi-Fi 6 Dual Band 3000 Mbps',
  brand: 'TP-Link',
  family_name: 'Archer AX55',
  family_id: 7001,
  category_id: 'MLA1648',
  domain_id: 'MLA-ROUTERS',
  user_product_id: null,
  catalog_product_id: 'MLA19000001',
  catalog_listing: false,
  official_store_id: 471846,
  status: 'active',
  sub_status: [],
  tags: ['good_quality_picture', 'immediate_payment'],
  listing_type_id: 'gold_pro',
  buying_mode: 'buy_it_now',
  condition: 'new',
  currency_id: 'ARS',
  seller_custom_field: 'ARCHER-AX55',
  seller_sku: 'AX55-SKU',
  price: 98500.5,
  base_price: 112000,
  original_price: null,
  available_quantity: 34,
  sold_quantity: 120,
  initial_quantity: 200,
  permalink: 'https://articulo.mercadolibre.com.ar/MLA-1100000001-router-tp-link-archer-ax55-_JM',
  thumbnail: null,
  health: 0.87,
  inventory_id: 'ABCD1234',
  parent_item_id: null,
  shipping_mode: 'me2',
  logistic_type: 'fulfillment',
  free_shipping: true,
  start_time: '2026-03-02T13:00:00Z',
  stop_time: '2046-03-02T13:00:00Z',
  end_time: null,
  expiration_time: null,
  date_created: '2026-03-02T13:00:00Z',
  ml_last_updated: '2026-10-08T09:00:00Z',
  http_status: 200,
  last_error: null,
};

/** The whitelisted body: warranty, shipping, sale terms, attributes, pictures, ... */
export const EXTRA_FIELDS = {
  warranty: 'Garantía del vendedor: 6 meses',
  listing_source: '',
  automatic_relist: false,
  accepts_mercadopago: true,
  international_delivery_mode: 'none',
  video_id: null,
  thumbnail_id: '987654-MLA',
  differential_pricing: null,
  channels: ['marketplace', 'mshops'],
  deal_ids: ['MLA12345'],
  shipping: { mode: 'me2', local_pick_up: false, store_pick_up: false, tags: ['self_service_in'] },
  sale_terms: [
    { id: 'WARRANTY_TIME', name: 'Tiempo de garantía', value_name: '6 meses' },
    { id: 'INSTALLMENTS_CAMPAIGN', name: 'Cuotas', value_name: '6x_campaign' },
  ],
  attributes: [
    { id: 'BRAND', name: 'Marca', value_name: 'TP-Link' },
    { id: 'MODEL', name: 'Modelo', value_name: 'Archer AX55' },
  ],
  item_relations: [{ id: 'MLA1100000009', variation_id: null, stock_relation: 1 }],
  pictures: [
    { id: '111-MLA', secure_url: 'https://http2.mlstatic.com/D_111-O.jpg', size: '500x500', max_size: '1200x1200' },
    { id: '222-MLA', secure_url: 'https://http2.mlstatic.com/D_222-O.jpg', size: '500x500', max_size: '1200x1200' },
  ],
};

/** The link of one unit (`variation_id` 0 is the item level). */
export const ITEM_LINK = {
  variation_id: 0,
  state: 'auto',
  source: 'sku',
  match_status: 'linked',
  producto_item_id: 4101,
  codigo: 'ARCHER-AX55',
  descripcion: 'Router Archer AX55',
  marca: 'TP-LINK',
  matched_sku: 'AX55-SKU',
  sku_field: 'seller_sku',
  suggested_producto_item_id: null,
  suggestion_status: null,
  linked_at: '2026-09-01T10:00:00Z',
  note: null,
};

export const makeDetail = (overrides = {}) => ({
  row: ITEMS[0],
  item: ITEM_COLUMNS,
  extra: EXTRA_FIELDS,
  sub_status: [],
  tags: ['good_quality_picture', 'immediate_payment'],
  health: 0.87,
  condition: 'new',
  date_created: '2026-03-02T13:00:00Z',
  ml_last_updated: '2026-10-08T09:00:00Z',
  fetched_at: '2026-10-08T09:30:00Z',
  stock_locations: [
    { type: 'meli_facility', quantity: 20 },
    { type: 'selling_address', quantity: 14 },
  ],
  stock_as_of: '2026-10-08T09:30:00Z',
  replenishment: REPLENISHMENT_OK,
  links: [ITEM_LINK],
  product: null,
  freshness: FRESHNESS,
  can_resync: false,
  ...overrides,
});

export const DETAIL_RESPONSE = makeDetail();

/** The same detail for a caller with `ml_metricas.ver_ganancia`: markup breakdown and product cost. */
export const DETAIL_RESPONSE_MARGIN = makeDetail({
  markup_breakdown: MARKUP_BREAKDOWN,
  can_resync: true,
});

/**
 * `GET /ml-publications/view/items/{id}/events` and `/history` (router `EventsResponse`/`EventOut`,
 * `HistoryResponse`/`HistoryEntryOut`): real bodies, the production rows of MLA1402898289 run through the
 * backend (see the capture's `_source`). Every event carries `origin`, `informational`, `payload`, `promotion_name` and
 * `status_label`; every history entry its readable `rows` and `hidden_technical_count`.
 */
export const EVENTS_RESPONSE = capture.events;

/** The events flag off: nothing is written, so the list is empty (never invented). */
export const EVENTS_DISABLED_RESPONSE = { enabled: false, events: [], next_cursor: null };

/** The history page without technical lines (the default) and with them (`tecnicos=true`). */
export const HISTORY_RESPONSE = capture.history;
export const HISTORY_TECNICOS_RESPONSE = capture.history_tecnicos;

/**
 * The item-level product of the detail (`product`, `_product_out` in
 * `view/detail.py`): list prices by pricelist id, rounded for display, and the
 * cost columns only for a caller with `ml_metricas.ver_ganancia`.
 */
export const PRODUCT = {
  item_id: 4101,
  codigo: 'ARCHER-AX55',
  descripcion: 'Router Archer AX55',
  marca: 'TP-LINK',
  categoria: 'ROUTERS',
  subcategoria_id: 55,
  subcategoria: 'Wi-Fi 6',
  precios_lista: { 4: 98500.5, 17: 101200, 14: 104800.25, 13: null, 23: 110900 },
};

export const PRODUCT_COST = { costo: 64000, moneda_costo: 'ARS', iva: 21 };

/** A variation-level link (`variation_id` is the ML variation, 0 the item). */
export const VARIATION_LINK = {
  ...ITEM_LINK,
  variation_id: 9002,
  state: 'manual',
  source: 'manual',
  producto_item_id: 4102,
  codigo: 'ARCHER-AX55-B',
  descripcion: 'Router Archer AX55 blanco',
  matched_sku: null,
  sku_field: null,
  linked_at: '2026-09-15T12:00:00Z',
  note: 'Corregido a mano',
};

/** A linked publication for the Producto vinculado tab: item-level product, one variation link. */
export const DETAIL_LINKED = makeDetail({ product: PRODUCT, links: [ITEM_LINK, VARIATION_LINK] });

/** The same, for a caller with `ml_metricas.ver_ganancia`: the product carries its cost. */
export const DETAIL_LINKED_MARGIN = makeDetail({
  product: { ...PRODUCT, ...PRODUCT_COST },
  links: [ITEM_LINK, VARIATION_LINK],
  markup_breakdown: MARKUP_BREAKDOWN,
  can_resync: true,
});

/**
 * Rows of `GET /ml-publications/view/products` (router `ProductsResponse`): one row per linked product over the
 * selected MLAs, its figures the sum of its publications'. `metrics` has the publications' shape (`MetricsOut`),
 * comes only with `ml_metricas.ver`, and is null when none of the product's publications has figures. The
 * "Sin producto" row (no link) has no `product_item_id` and its `params` open the publications without a product.
 */
const productMetrics = (overrides = {}) => ({
  units_7d: 1234,
  units_30d: 12345,
  series_units_90d: Array.from({ length: 90 }, (_, d) => 100 + (d % 9) * 20),
  gross_30d: 123456789.5,
  last_sale_at: '2026-10-14T13:05:00Z',
  ageing_days: 0,
  total_gauss_30d: 9876543.2,
  markup_30d: 18.4,
  markup_sell_30d: 23.9,
  markup_delta_pp: -1.2,
  series_markup_90d: Array.from({ length: 90 }, (_, d) => (d % 7 === 0 ? null : 15 + (d % 5))),
  ...overrides,
});

export const makeProductRow = (overrides = {}) => ({
  key: '4101',
  product_item_id: 4101,
  codigo: 'ARCHER-AX55',
  descripcion: 'Router Archer AX55',
  marca: 'TP-LINK',
  publications_count: 3,
  stock: 12,
  costo: { amount: 45.5, currency: 'USD' },
  params: { producto: '4101' },
  metrics: productMetrics(),
  ...summaryOf(overrides.publications_count ?? 3),
  ...overrides,
});

/** The lines under a product's cost (`ppp`, `sell_in_out`), as `/view/products` sends them with ver_ganancia. */
export const COST_LINES = {
  ppp: { costo: 41.2, moneda: 'USD', fecha: '2026-09-30', markups: {} },
  // No sell out: the backend sends no block (costo SI T5 PR B: there is no sell in part any more).
  sell_in_out: null,
};

export const PRODUCT_ROWS = [
  makeProductRow(),
  makeProductRow({
    key: '4102',
    product_item_id: 4102,
    codigo: 'DECO-X20-3PACK-CON-UN-CODIGO-LARGO',
    descripcion: 'Sistema Mesh Deco X20 pack x3 con una descripción bastante larga para ver cómo corta',
    publications_count: 12,
    // Productos' wholesale quick view beside the long name: the badge wraps with it, never out of the cell.
    pxq_tramos: 3,
    pxq_precio_desde: 37800,
    metrics: productMetrics({ units_7d: 0, units_30d: 3, gross_30d: 45000, total_gauss_30d: -1500, markup_30d: -6.5, ageing_days: 24 }),
  }),
  makeProductRow({
    key: '0',
    product_item_id: null,
    codigo: null,
    descripcion: 'Sin producto',
    marca: null,
    publications_count: 2,
    stock: null,
    costo: null,
    params: { sin_producto: 'true' },
    metrics: productMetrics({ units_7d: 0, units_30d: 1, gross_30d: 1000, total_gauss_30d: 0, markup_30d: null }),
  }),
];

const withoutMla = (key, descripcion, overrides = {}) =>
  makeProductRow({
    key: String(key), product_item_id: key, codigo: `COD-${key}`, descripcion, publications_count: 0, metrics: null, params: { producto: String(key) }, ...overrides,
  });

/** The Sin MLA list: two products whose publications were all deleted among the never published ones. */
export const SIN_MLA_ROWS = [
  withoutMla(4101, 'Router Archer AX55', { codigo: 'ARCHER-AX55', all_deleted: true }),
  withoutMla(4104, 'Sistema Mesh Deco X20 pack x3 con una descripción bastante larga para ver cómo corta', { stock: 7, all_deleted: true }),
  withoutMla(4105, 'Switch de 8 puertos sin publicar', { marca: 'MERCUSYS', stock: 3 }),
  withoutMla(4106, 'Antena sectorial sin publicar', { marca: 'UBIQUITI', stock: 0 }),
];

/** The Producto view with nothing filtered: the products without publications after the ones that sell. */
export const MIXED_ROWS = [
  ...PRODUCT_ROWS,
  withoutMla(4105, 'Switch de 8 puertos sin publicar', { marca: 'MERCUSYS', stock: 3 }),
  withoutMla(4107, 'Kit de montaje con una descripción bastante larga para ver cómo corta junto a la marca', { stock: 7, all_deleted: true }),
  withoutMla(4106, 'Antena sectorial sin publicar', { marca: 'UBIQUITI', stock: 0 }),
];

export const productsResponse = (rows = PRODUCT_ROWS, overrides = {}) => ({
  rows,
  total: rows.length,
  mla_count: 17,
  limit: 50,
  offset: 0,
  orden: 'facturado_30d',
  dir: 'desc',
  can_see_margin: true,
  ...overrides,
});
