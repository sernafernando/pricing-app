/**
 * "Costos TP" of Publicaciones ML: one invented catalog whose figures add up. `limpio` is what the pricing maths of the
 * backend leave of each price (its commission and shipping out); every markup is that over a cost, never typed (with sell out, that plus its pesos per unit), so the
 * list, the panel and the promotions cannot disagree. The Costo TP is below the costo SI, as it usually is.
 */
import { DETAIL_LINKED_MARGIN, MARKUP_BREAKDOWN, PRODUCT, makeItem } from './publicacionesMlFixtures';
import { PRODUCTO } from '../../components/pricing/ProductPrices.fixtures';

const DOLAR = 1520;
const PRODUCTO_ID = 4150; // not one of the other fixtures' products: their Tienda Nube prices are not of this router
const STORES = { tp: { official_store_id: 471846, store_label: 'TP-Link' }, gauss: { official_store_id: 57997, store_label: 'Gauss' } };
const enPesos = (usd) => Math.round(usd * DOLAR * 100) / 100;
const markupDe = (limpio, usd) => Math.round((limpio / enPesos(usd) - 1) * 10000) / 100;

const costoSi = (usd) => ({ costo: usd, moneda: 'USD', fuente: 'costo_si', desde: '2026-12-01', tipo_cambio: DOLAR, tipo_cambio_fecha: '2026-12-30', costo_ars: enPesos(usd) });
const costoTp = (usd, lista_gbp = false) => ({ estado: 'ok', amount: usd, currency: 'USD', tipo_cambio: DOLAR, costo_ars: enPesos(usd), es_lista_gbp: lista_gbp });

export const ROUTER = { si: 38, tp: 34.5, precio: 119999, limpio: 80380.72, so: 6000 };

const PUBLICACIONES = [
  { id: 'MLA1100000005', title: 'Router TP-Link Archer AX55 Wi-Fi 6', codigo: 'ARCHER-AX55', store: 'tp', marca: 'TP-LINK', units: 18, ...ROUTER },
  { id: 'MLA1100000401', title: 'Router TP-Link Archer AX55 Wi-Fi 6', codigo: 'ARCHER-AX55', store: 'gauss', marca: 'TP-LINK', units: 25, ...ROUTER },
  { id: 'MLA1100000402', title: 'Switch TP-Link 5 bocas Gigabit', codigo: 'SG105', store: 'tp', marca: 'TP-LINK', units: 31, si: 9.8, tp: 9.1, gbp: true, precio: 39999, limpio: 22936.34 },
  { id: 'MLA1100000403', title: 'Adaptador USB TP-Link Archer T3U', codigo: 'T3U', store: 'tp', marca: 'TP-LINK', units: 9, si: 7.1, tp: null, precio: 29999, limpio: 19369.02 },
  { id: 'MLA1100000404', title: 'Cartucho Epson 544 Negro Original', codigo: 'EP-544-BK', store: 'gauss', marca: 'EPSON', units: 64, si: 8.2, precio: 34999, limpio: 19346.07 },
];

const productoDe = (pub) => (pub.codigo === 'ARCHER-AX55' ? PRODUCTO_ID : pub.units);

const rowOf = (pub, tick) => {
  const overTp = tick && pub.store === 'tp';
  const usd = overTp ? pub.tp : pub.si;
  const value = usd ? markupDe(pub.limpio, usd) : null;
  const conSo = usd ? markupDe(pub.limpio + (pub.so ?? 0), usd) : null;
  const markup = { min: value, max: value, worst: value, any_negative: false, reason: value === null ? 'sin_costo_tp' : 'ok', partial: 0, ads: null };
  return makeItem({
    item_id: pub.id,
    title: pub.title,
    ...STORES[pub.store],
    price: { amount: pub.precio, source: 'item_price', regular_amount: null, promotion_type: null, campaign: null, pricelist_id: 4 },
    stock: { available: 40, full: 0, own: 40, as_of: '2026-12-30T12:00:00Z' },
    stock_total: 40,
    link: { state: 'auto', producto_item_id: productoDe(pub), codigo: pub.codigo, descripcion: pub.title, marca: pub.marca },
    costo_si: costoSi(pub.si),
    markup,
    markup_siso: { min: conSo, max: conSo, worst: conSo, pending: 0, applies: Boolean(pub.so) },
    metrics: {
      units_7d: Math.round(pub.units / 4),
      units_30d: pub.units,
      series_units_90d: Array.from({ length: 90 }, (_, d) => (d + pub.units) % 5),
      gross_30d: pub.units * pub.precio,
      last_sale_at: '2026-12-30T10:00:00Z',
      ageing_days: 0,
      total_gauss_30d: Math.round(pub.units * (pub.limpio - enPesos(pub.si))),
      markup_30d: markupDe(pub.limpio, pub.si),
      markup_sell_30d: markupDe(pub.limpio + (pub.so ?? 0), pub.si),
      markup_delta_pp: 0,
      series_markup_90d: Array.from({ length: 90 }, () => markupDe(pub.limpio, pub.si)),
    },
    ...(overTp ? { costo_tp: pub.tp ? costoTp(pub.tp, pub.gbp) : { estado: 'sin_costo' } } : {}),
  });
};

export const costosTpItems = (tick) => PUBLICACIONES.map((pub) => rowOf(pub, tick));

const PANEL = { [PUBLICACIONES[0].id]: PUBLICACIONES[0], [PUBLICACIONES[2].id]: PUBLICACIONES[2], [PUBLICACIONES[3].id]: PUBLICACIONES[3] };
export const [CON_SO, SIN_SO, SIN_TP] = Object.keys(PANEL);

/** The router's Clásica at a markup of 60 over the Costo TP: that price, what it leaves over each cost and who shares it. */
export const NUEVA_CLASICA = { precio: 124906, limpio: 83904 };
export const nuevoMarkup = (sobreTp) => markupDe(NUEVA_CLASICA.limpio, sobreTp ? ROUTER.tp : ROUTER.si);
export const ALCANCE_ROUTER = {
  listas: [4, 17, 14, 13, 23],
  tiendas: [
    { store_id: 471846, nombre: 'TP-Link', es_tp: true, avisos: 1 },
    { store_id: 57997, nombre: 'Gauss', es_tp: false, avisos: 2 },
  ],
  otras_tiendas: 2,
  web_transferencia: true,
};
/** 40 products of a bulk: 18 only in the TP store, 9 that share their price, 3 without Costo TP, 10 of other stores. */
export const ALCANCE_MASIVO = [['solo_tp', 18, 0], ['compartido', 9, 2], ['sin_costo_tp', 3, 0], ['otras_tiendas', 10, 1]]
  .flatMap(([grupo, n, otras_tiendas]) => Array.from({ length: n }, () => ({ grupo, otras_tiendas })))
  .map((producto, i) => ({ item_id: 5000 + i, ...producto }));

const sellInOut = (pub, markups) => (pub.so ? { sell_out: { monto_unit: pub.so, campana_ids: [3], topes: [] }, markups_sell_in: {}, markups_sell_in_out: markups } : null);

/** The panel of the TP store's router (with sell out) or switch (without). */
export const costosTpDetail = (tick, id = CON_SO) => {
  const pub = PANEL[id];
  const usd = tick ? pub.tp : pub.si;
  return {
    ...DETAIL_LINKED_MARGIN,
    row: costosTpItems(tick).find((row) => row.item_id === id),
    product: { ...PRODUCT, item_id: productoDe(pub), codigo: pub.codigo, descripcion: pub.title, costo: pub.si, moneda_costo: 'USD', iva: 10.5 },
    markup_breakdown: { ...MARKUP_BREAKDOWN, price: pub.precio, price_source: 'item_price', pricelist_id: 4, installments: null, limpio: pub.limpio, costo_ars: usd && enPesos(usd), costo: usd, moneda_costo: 'USD', tipo_cambio: DOLAR, markup: usd && markupDe(pub.limpio, usd) },
    sell_in_out: sellInOut(pub, { publicacion: markupDe(pub.limpio + pub.so, usd) }),
  };
};

// Each plan's price and what it leaves, for the router; the switch's are the same plans at its own price.
const LISTAS = [
  ['precio_lista_ml', 'markup', 'clasica', 119999, 80380.72],
  ['precio_3_cuotas', 'markup_3_cuotas', 'cuota_clasica_3', 137999, 83155.36],
  ['precio_6_cuotas', 'markup_6_cuotas', 'cuota_clasica_6', 148999, 84703.59],
  ['precio_9_cuotas', 'markup_9_cuotas', 'cuota_clasica_9', 159999, 85565.86],
  ['precio_12_cuotas', 'markup_12_cuotas', 'cuota_clasica_12', 171999, 87015.61],
  ['precio_pvp', 'markup_pvp', 'pvp_clasica', 124999, 83970.99],
  ['precio_pvp_3_cuotas', 'markup_pvp_3_cuotas', 'pvp_cuota_3', 143999, 87022.37],
  ['precio_pvp_6_cuotas', 'markup_pvp_6_cuotas', 'pvp_cuota_6', 154999, 88347.45],
  ['precio_pvp_9_cuotas', 'markup_pvp_9_cuotas', 'pvp_cuota_9', 166999, 89562.49],
  ['precio_pvp_12_cuotas', 'markup_pvp_12_cuotas', 'pvp_cuota_12', 178999, 90792.4],
];

/** GET /productos/{item_id}: the stored markups, and the ones with sell out, are always over the costo SI. */
export const costosTpProducto = (id = CON_SO) => {
  const pub = PANEL[id];
  const listas = LISTAS.map(([precio, markup, key, amount, limpio]) => [precio, markup, key, Math.round((amount * pub.precio) / ROUTER.precio), (limpio * pub.limpio) / ROUTER.limpio]);
  return {
    ...PRODUCTO,
    item_id: productoDe(pub),
    codigo: pub.codigo,
    descripcion: pub.title,
    costo: pub.si + 2, // the ERP list cost, no markup is over it
    moneda_costo: 'USD',
    costo_ars: enPesos(pub.si + 2),
    costo_si: costoSi(pub.si),
    iva: 10.5,
    ...Object.fromEntries(listas.flatMap(([precio, markup, , amount, limpio]) => [[precio, amount], [markup, markupDe(limpio, pub.si)]])),
    sell_in_out: sellInOut(pub, Object.fromEntries(listas.map(([, , key, , limpio]) => [key, markupDe(limpio + pub.so, pub.si)]))),
  };
};

export const costosTpPromos = (tick, id = CON_SO) => {
  const pub = PANEL[id];
  return [
    ['P-MLA18100001', 'SMART', 'Oferta compartida de enero', 113999, 76072.39],
    ['P-MLA18100002', 'SELLER_CAMPAIGN', 'Campaña de routers', 109999, 73200.17],
  ].map(([promotion_id, promotion_type, name, amount, neto]) => {
    const limpio = (neto * pub.limpio) / ROUTER.limpio;
    const usd = tick ? pub.tp : pub.si;
    return {
      promotion_id,
      promotion_type,
      name: id === CON_SO ? name : name.replace('routers', 'switches'),
      status: 'candidate',
      price: Math.round((amount * pub.precio) / ROUTER.precio),
      original_price: pub.precio,
      nuestro_markup: markupDe(limpio, usd),
      markup_sell_in_out: pub.so ? markupDe(limpio + pub.so, usd) : null,
      ...(tick ? { sell_out_estado: pub.so ? 'ok' : 'sin_sell_out' } : {}),
      application_status: null,
      start_date: '2026-12-30T00:00:00Z',
      finish_date: '2027-01-15T00:00:00Z',
      payload: {},
    };
  });
};

export const COSTOS_TP_FACETS = {
  status: { active: 5, paused: 0, closed: 0, gone: 0 },
  stores: { 471846: 3, 57997: 2 },
  marcas: { 'TP-LINK': 4, EPSON: 1 },
  listing: { clasica: 5, premium: 0, catalogo: 0, full: 0 },
  link: { auto: 5, manual: 0, sin_producto: 0, conflicto: 0, no_evaluado: 0 },
  stock: { sin_stock: 0, full_sin_stock: 0, erp_sin_stock: 0 },
  promo: { con_promo: 0, sin_promo: 5 },
  totals: { status: 5, stores: 5, listing: 5, link: 5, stock: 5 },
  total: 5,
};
