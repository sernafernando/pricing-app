/** Invented data for the "Venta por fuera" page, as the API answers it. */
import { answerChat } from './documentMessagesFixtures';
import { INVOICES, LIST_INVOICE } from './saleInvoicesFixtures';

export const COMERCIO = {
  cust_id: 501,
  nombre: 'Comercio Demo SA',
  documento_tipo: 'CUIT',
  documento: '30000000007',
  condicion_iva: 'Responsable Inscripto',
  localidad: 'Ciudad Demo',
  motivo: null,
};
export const COMERCIO_VIEJO = {
  ...COMERCIO,
  cust_id: 502,
  nombre: 'Comercio Viejo SRL',
  documento: '30000000015',
};

export const CABLE = {
  item_id: 7001,
  codigo: '7790000000017',
  descripcion: 'Cable de red demo cat. 6, 3 metros, azul',
  marca: 'DEMO',
  iva: '21.00',
  precio_gremio: '1278.00',
  precio_sugerido: '1384.50',
  precio_gremio_con_iva: '1546.38',
  precio_sugerido_con_iva: '1675.25',
  markup_gremio: '20.00',
  markup_sugerido: '30.00',
  motivo: null,
};
export const MOUSE = {
  item_id: 7002,
  codigo: '7790000000024',
  descripcion: 'Mouse inalámbrico demo',
  marca: 'DEMO',
  iva: '10.50',
  precio_gremio: null,
  precio_sugerido: null,
  precio_gremio_con_iva: null,
  precio_sugerido_con_iva: null,
  markup_gremio: null,
  markup_sugerido: null,
  motivo: null,
};
export const MONITOR_PRUEBA = {
  ...CABLE,
  item_id: 900000001,
  codigo: 'PRUEBA-SERIE',
  descripcion: 'Monitor de prueba',
  marca: null,
  precio_sugerido: null,
  precio_sugerido_con_iva: null,
  markup_sugerido: null,
  trial: true,
};
export const TECLADO = { ...CABLE, item_id: 7003, descripcion: 'Teclado demo' };
export const LIBRO = { ...CABLE, item_id: 7004, descripcion: 'Libro demo', iva: '0.00', motivo: 'Su IVA todavía no está habilitado para facturar' };
export const INACTIVO = { ...COMERCIO, cust_id: 504, nombre: 'Comercio Cerrado SA', motivo: 'Está inactivo' };

export const EN_ODOO = { cliente: null, productos: {} };
export const PASANDO = { texto: 'Pasando a Odoo…', demorado: false };
export const APAGADO = {
  texto: 'Todavía no está en Odoo: el pase a Odoo está apagado. Cuando se encienda, pasa solo.',
  demorado: true,
};

export const OPCIONES = {
  vendedores: [
    { sm_id: 11, nombre: 'Ana Demo' },
    { sm_id: 12, nombre: 'Beto Demo' },
  ],
  vendedor: null,
  vendedor_editable: true,
  ver_markup: true,
};

export const PEDIDO = {
  id: 41,
  estado: 'borrador',
  editable: true,
  cliente: COMERCIO,
  vendedor: { sm_id: 11, nombre: 'Ana Demo' },
  lineas: [
    {
      id: 901,
      item_id: 7001,
      codigo: CABLE.codigo,
      descripcion: CABLE.descripcion,
      cantidad: 3,
      modo: 'sin_iva',
      valor: '100.50',
      fijo: false,
      precio_neto: '100.50',
      precio_con_iva: '121.61',
      iva: '21.00',
      subtotal: '301.50',
      subtotal_con_iva: '364.82',
    },
    {
      id: 902,
      item_id: 7002,
      codigo: MOUSE.codigo,
      descripcion: MOUSE.descripcion,
      cantidad: 1,
      modo: 'con_iva',
      valor: '1105.00',
      fijo: false,
      precio_neto: '1000.00',
      precio_con_iva: '1105.00',
      iva: '10.50',
      subtotal: '1000.00',
      subtotal_con_iva: '1105.00',
    },
  ],
  neto: '1301.50',
  iva: [
    { tasa: '10.50', importe: '105.00' },
    { tasa: '21.00', importe: '63.32' },
  ],
  total: '1469.82',
  creado_por: 'Operador Demo',
  creado_el: '2026-12-23T15:10:00-03:00',
  actualizado_el: '2026-12-23T18:10:00.123456Z',
};
/** The draft with its shipping's line, as `charge` says (`saleShipmentsFixtures`). */
export function withShipping(charge) {
  const conIva = charge.waived ? 0 : Number(charge.price);
  const sum = (n, more) => (Number(n) + more).toFixed(2);
  const net = conIva / 1.21;
  return {
    ...PEDIDO,
    lineas: [
      ...PEDIDO.lineas,
      {
        id: 903,
        item_id: 460,
        codigo: '460',
        descripcion: 'Gastos de envío',
        cantidad: 1,
        modo: 'con_iva',
        valor: conIva.toFixed(2),
        fijo: true,
        precio_neto: net.toFixed(2),
        precio_con_iva: conIva.toFixed(2),
        iva: '21.00',
        subtotal: net.toFixed(2),
        subtotal_con_iva: conIva.toFixed(2),
        shipping: charge,
      },
    ],
    neto: sum(PEDIDO.neto, net),
    iva: [PEDIDO.iva[0], { tasa: '21.00', importe: sum(PEDIDO.iva[1].importe, conIva - net) }],
    total: sum(PEDIDO.total, conIva),
  };
}
export const PEDIDO_CONFIRMADO = {
  ...PEDIDO,
  id: 40,
  estado: 'confirmado',
  editable: false,
  cliente: { ...COMERCIO, cust_id: 503, nombre: 'Distribuidora Ejemplo de Nombre Bastante Largo SRL' },
  factura: LIST_INVOICE,
};

/** A row of the list: a sale with its state and the summary of its shipment. */
export const row = (sale, state, shipment = null) => ({ ...sale, state, shipment });

/** A page of the list with those rows, counted as the API does; `changes` replaces any of its fields. */
export function salesPage(rows, changes = {}) {
  const counts = {};
  for (const { state } of rows) counts[state] = (counts[state] ?? 0) + 1;
  return { total: rows.length, counts, sellers: OPCIONES.vendedores, with_shipments: true, pedidos: rows, ...changes };
}

export const LISTA = salesPage([row(PEDIDO, 'draft'), row(PEDIDO_CONFIRMADO, 'invoiced')]);

/** The units of a sale while scanning them is off (`GET /sale-units/{id}`). */
export const UNITS_OFF = { enabled: false, can_change: false, needed: 0, done: 0, missing: '', lines: [], left_over: [], problem: null };

/** `api.get` over the data above; `cambios` replaces an answer by its path. */
export function responder(cambios = {}) {
  const respuestas = {
    '': LISTA,
    '/opciones': OPCIONES,
    '/clientes': [COMERCIO, COMERCIO_VIEJO, INACTIVO],
    '/clientes/501': COMERCIO,
    '/clientes/502': COMERCIO_VIEJO,
    '/clientes/504': INACTIVO,
    '/odoo': EN_ODOO,
    '/productos': [CABLE, MOUSE, TECLADO, LIBRO],
    '/productos/elegidos': [CABLE, MOUSE],
    '/40': PEDIDO_CONFIRMADO,
    '/41': PEDIDO,
    '/40/documentos': INVOICES.issued,
    ...cambios,
  };
  const chat = answerChat();
  return (url) => {
    if (url.startsWith('/document-messages/')) return chat(url);
    if (url.startsWith('/sale-units/')) return Promise.resolve({ data: cambios.units ?? UNITS_OFF });
    const data = respuestas[url.replace('/ventas-fuera-pedidos', '')] ?? (url.endsWith('/documentos') ? INVOICES.ready : undefined);
    return data instanceof Error ? Promise.reject(data) : Promise.resolve({ data });
  };
}

const COSTOS = { 7001: 1065, 7003: 1065 }; // the mouse has none
const TABLE_PRICE = '8500.00'; // of the shipping
const IVAS = { 7001: 21, 7003: 21, 7002: 10.5 };
const cent = (n) => (Math.round(n * 100 + 1e-6) / 100).toFixed(2);

/** `POST .../calcular`, near enough for a screen: the exact arithmetic is the server's and has its own tests. */
export function calcular({ lineas, pedido }) {
  const cuentas = lineas.map((l) => {
    if (l.shipping) {
      const { price, waived } = l.shipping;
      const valor = waived ? '0' : (price ?? TABLE_PRICE);
      const shipping = { zone: 'Cordón 1', size: 'mediano', price: price ?? TABLE_PRICE, price_by_hand: price !== null, waived };
      return { ...l, modo: 'con_iva', valor, fijo: true, iva: 1.21, shipping: { ...shipping, table_price: TABLE_PRICE } };
    }
    const { modo = null, valor = null } = l.linea_id ? PEDIDO.lineas.find((g) => g.id === l.linea_id) : l;
    return { ...l, linea_id: l.linea_id ?? null, modo, valor, iva: 1 + IVAS[l.item_id] / 100, costo: COSTOS[l.item_id] };
  });
  const netoDe = (l) =>
    l.valor === null
      ? null
      : {
          con_iva: () => l.valor / l.iva,
          sin_iva: () => Number(l.valor),
          markup: () => l.costo * (1 + l.valor / 100),
          importe_con_iva: () => l.valor / l.iva / l.cantidad,
        }[l.modo]();
  if (pedido?.modo === 'markup') {
    for (const l of cuentas.filter((c) => c.costo && !c.fijo)) Object.assign(l, pedido, { linea_id: null });
  } else if (pedido) {
    const bruto = (l) => netoDe(l) * l.iva * l.cantidad;
    const libres = cuentas.filter((c) => !c.fijo);
    const queda = pedido.valor - cuentas.filter((c) => c.fijo).reduce((s, l) => s + bruto(l), 0);
    const suma = libres.reduce((s, l) => s + bruto(l), 0);
    const partes = libres.map((l) => cent((queda * bruto(l)) / suma));
    libres.forEach((l, i) => Object.assign(l, { modo: 'importe_con_iva', valor: partes[i], linea_id: null }));
  }
  const salida = cuentas.map((l) => {
    const neto = netoDe(l);
    const comun = { linea_id: l.linea_id, modo: l.modo, valor: l.valor, fijo: l.fijo, shipping: l.shipping ?? null };
    const motivo = l.costo ? null : 'Sin costo: no se puede usar el markup';
    if (neto === null) return { ...comun, precio_neto: null, markup: null, bajo_costo: false, motivo_markup: motivo };
    return {
      ...comun,
      precio_neto: cent(neto),
      precio_con_iva: cent(neto * l.iva),
      subtotal: cent(neto * l.cantidad),
      subtotal_con_iva: cent(neto * l.cantidad * l.iva),
      markup: l.costo ? cent((neto / l.costo - 1) * 100) : null,
      bajo_costo: Boolean(l.costo) && neto < l.costo,
      motivo_markup: motivo,
    };
  });
  const con = cuentas.map((l) => ({ ...l, neto: (netoDe(l) ?? 0) * l.cantidad })).filter((l) => l.neto);
  const suma = (filas, de) => filas.reduce((s, l) => s + de(l), 0);
  const neto = cent(suma(con, (l) => l.neto));
  const iva = [...new Set(con.map((l) => l.iva))]
    .sort()
    .map((tasa) => ({
      tasa: cent((tasa - 1) * 100),
      importe: cent(suma(con.filter((l) => l.iva === tasa), (l) => l.neto * (tasa - 1))),
    }));
  const costeadas = con.filter((l) => l.costo);
  const costo = suma(costeadas, (l) => l.costo * l.cantidad);
  return {
    lineas: salida,
    neto,
    iva,
    total: cent(suma([{ importe: neto }, ...iva], (i) => Number(i.importe))),
    markup: costo ? cent((suma(costeadas, (l) => l.neto) / costo - 1) * 100) : null,
    sin_costo: [...new Set(cuentas.filter((l) => !l.costo && !l.shipping).map((l) => NOMBRES[l.item_id]))],
  };
}
const NOMBRES = { 7001: CABLE.descripcion, 7002: MOUSE.descripcion };

/** `api.post`: the figures by `calcular`, `odoo` for what was chosen, and `guardada` for a sale that is saved. */
export const responderPost =
  (guardada = PEDIDO, odoo = EN_ODOO) =>
  (url, cuerpo) => {
    if (url.endsWith('/odoo')) return odoo instanceof Error ? Promise.reject(odoo) : Promise.resolve({ data: odoo });
    return Promise.resolve({ data: url.endsWith('/calcular') ? calcular(cuerpo) : guardada });
  };
