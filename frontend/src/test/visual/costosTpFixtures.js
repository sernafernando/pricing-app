/**
 * "Costos TP" of Publicaciones ML: one invented catalog whose figures add up. `limpio` is what the pricing maths of the
 * backend leave of each price (its commission and shipping out); every markup is that over a cost, never typed, so the
 * list, the panel and the promotions cannot disagree. The Costo TP is below the costo SI, as it usually is.
 */
import { DETAIL_LINKED_MARGIN, MARKUP_BREAKDOWN, PRODUCT, makeItem } from './publicacionesMlFixtures';
import { PRODUCTO } from '../../components/pricing/ProductPrices.fixtures';

const DOLAR = 1520;
const PRODUCTO_ID = 4150; // not one of the other fixtures' products: their Tienda Nube prices are not of this router
const STORES = { tp: { official_store_id: 2645, store_label: 'TP-Link' }, gauss: { official_store_id: 57997, store_label: 'Gauss' } };
const enPesos = (usd) => Math.round(usd * DOLAR * 100) / 100;
const markupDe = (limpio, usd) => Math.round((limpio / enPesos(usd) - 1) * 10000) / 100;

const costoSi = (usd) => ({ costo: usd, moneda: 'USD', fuente: 'costo_si', desde: '2026-12-01', tipo_cambio: DOLAR, tipo_cambio_fecha: '2026-12-30', costo_ars: enPesos(usd) });
const costoTp = (usd, lista_gbp = false) => ({ estado: 'ok', amount: usd, currency: 'USD', tipo_cambio: DOLAR, costo_ars: enPesos(usd), es_lista_gbp: lista_gbp });

export const ROUTER = { si: 38, tp: 34.5, precio: 119999, limpio: 80380.72 };

const PUBLICACIONES = [
  { id: 'MLA1100000005', title: 'Router TP-Link Archer AX55 Wi-Fi 6', codigo: 'ARCHER-AX55', store: 'tp', marca: 'TP-LINK', units: 18, ...ROUTER },
  { id: 'MLA1100000401', title: 'Router TP-Link Archer AX55 Wi-Fi 6', codigo: 'ARCHER-AX55', store: 'gauss', marca: 'TP-LINK', units: 25, ...ROUTER },
  { id: 'MLA1100000402', title: 'Switch TP-Link 5 bocas Gigabit', codigo: 'SG105', store: 'tp', marca: 'TP-LINK', units: 31, si: 9.8, tp: 9.1, gbp: true, precio: 39999, limpio: 22936.34 },
  { id: 'MLA1100000403', title: 'Adaptador USB TP-Link Archer T3U', codigo: 'T3U', store: 'tp', marca: 'TP-LINK', units: 9, si: 7.1, tp: null, precio: 29999, limpio: 19369.02 },
  { id: 'MLA1100000404', title: 'Cartucho Epson 544 Negro Original', codigo: 'EP-544-BK', store: 'gauss', marca: 'EPSON', units: 64, si: 8.2, precio: 34999, limpio: 19346.07 },
];

const rowOf = (pub, tick) => {
  const overTp = tick && pub.store === 'tp';
  const value = overTp ? (pub.tp ? markupDe(pub.limpio, pub.tp) : null) : markupDe(pub.limpio, pub.si);
  const markup = { min: value, max: value, worst: value, any_negative: false, reason: value === null ? 'sin_costo_tp' : 'ok', partial: 0, ads: null };
  return makeItem({
    item_id: pub.id,
    title: pub.title,
    ...STORES[pub.store],
    price: { amount: pub.precio, source: 'item_price', regular_amount: null, promotion_type: null, campaign: null, pricelist_id: 4 },
    stock: { available: 40, full: 0, own: 40, as_of: '2026-12-30T12:00:00Z' },
    stock_total: 40,
    link: { state: 'auto', producto_item_id: pub.codigo === 'ARCHER-AX55' ? PRODUCTO_ID : pub.units, codigo: pub.codigo, descripcion: pub.title, marca: pub.marca },
    costo_si: costoSi(pub.si),
    markup,
    markup_siso: { min: value, max: value, worst: value, pending: 0, applies: false },
    metrics: {
      units_7d: Math.round(pub.units / 4),
      units_30d: pub.units,
      series_units_90d: Array.from({ length: 90 }, (_, d) => (d + pub.units) % 5),
      gross_30d: pub.units * pub.precio,
      last_sale_at: '2026-12-30T10:00:00Z',
      ageing_days: 0,
      total_gauss_30d: Math.round(pub.units * (pub.limpio - enPesos(pub.si))),
      markup_30d: markupDe(pub.limpio, pub.si),
      markup_sell_30d: markupDe(pub.limpio, pub.si),
      markup_delta_pp: 0,
      series_markup_90d: Array.from({ length: 90 }, () => markupDe(pub.limpio, pub.si)),
    },
    ...(overTp ? { costo_tp: pub.tp ? costoTp(pub.tp, pub.gbp) : { estado: 'sin_costo' } } : {}),
  });
};

export const costosTpItems = (tick) => PUBLICACIONES.map((pub) => rowOf(pub, tick));

/** The router's publication in the TP store, its panel. */
export const costosTpDetail = (tick) => {
  const usd = tick ? ROUTER.tp : ROUTER.si;
  return {
    ...DETAIL_LINKED_MARGIN,
    row: costosTpItems(tick)[0],
    product: { ...PRODUCT, item_id: PRODUCTO_ID, costo: ROUTER.si, moneda_costo: 'USD', iva: 10.5 },
    markup_breakdown: { ...MARKUP_BREAKDOWN, price: ROUTER.precio, price_source: 'item_price', pricelist_id: 4, installments: null, comision_pct: 15.5, comision_total: 22430.54, costo_envio: 7000, limpio: ROUTER.limpio, costo_ars: enPesos(usd), costo: usd, moneda_costo: 'USD', tipo_cambio: DOLAR, markup: markupDe(ROUTER.limpio, usd) },
  };
};

const LISTAS = [
  ['precio_lista_ml', 'markup', ROUTER.precio, ROUTER.limpio],
  ['precio_3_cuotas', 'markup_3_cuotas', 137999, 83155.36],
  ['precio_6_cuotas', 'markup_6_cuotas', 148999, 84703.59],
  ['precio_9_cuotas', 'markup_9_cuotas', 159999, 85565.86],
  ['precio_12_cuotas', 'markup_12_cuotas', 171999, 87015.61],
  ['precio_pvp', 'markup_pvp', 124999, 83970.99],
  ['precio_pvp_3_cuotas', 'markup_pvp_3_cuotas', 143999, 87022.37],
  ['precio_pvp_6_cuotas', 'markup_pvp_6_cuotas', 154999, 88347.45],
  ['precio_pvp_9_cuotas', 'markup_pvp_9_cuotas', 166999, 89562.49],
  ['precio_pvp_12_cuotas', 'markup_pvp_12_cuotas', 178999, 90792.4],
];

/** GET /productos/{item_id}: the stored markups are always over the costo SI. */
export const COSTOS_TP_PRODUCTO = {
  ...PRODUCTO,
  item_id: PRODUCTO_ID,
  costo: 40, // the ERP list cost, no markup is over it
  moneda_costo: 'USD',
  costo_ars: enPesos(40),
  costo_si: costoSi(ROUTER.si),
  iva: 10.5,
  ...Object.fromEntries(LISTAS.flatMap(([precio, markup, amount, limpio]) => [[precio, amount], [markup, markupDe(limpio, ROUTER.si)]])),
};

export const costosTpPromos = (tick) =>
  [
    ['P-MLA18100001', 'SMART', 'Oferta compartida de enero', 113999, 76072.39],
    ['P-MLA18100002', 'SELLER_CAMPAIGN', 'Campaña de routers', 109999, 73200.17],
  ].map(([promotion_id, promotion_type, name, price, limpio]) => ({
    promotion_id,
    promotion_type,
    name,
    status: 'candidate',
    price,
    original_price: ROUTER.precio,
    nuestro_markup: markupDe(limpio, tick ? ROUTER.tp : ROUTER.si),
    application_status: null,
    start_date: '2026-12-30T00:00:00Z',
    finish_date: '2027-01-15T00:00:00Z',
    payload: {},
  }));

export const COSTOS_TP_FACETS = {
  status: { active: 5, paused: 0, closed: 0, gone: 0 },
  stores: { 2645: 3, 57997: 2 },
  marcas: { 'TP-LINK': 4, EPSON: 1 },
  listing: { clasica: 5, premium: 0, catalogo: 0, full: 0 },
  link: { auto: 5, manual: 0, sin_producto: 0, conflicto: 0, no_evaluado: 0 },
  stock: { sin_stock: 0, full_sin_stock: 0, erp_sin_stock: 0 },
  promo: { con_promo: 0, sin_promo: 5 },
  totals: { status: 5, stores: 5, listing: 5, link: 5, stock: 5 },
  total: 5,
};
