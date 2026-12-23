/** Invented data for the "Venta por fuera" page, as the API answers it. */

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
  motivo: 'Falta pasarlo a Odoo',
};

export const CABLE = {
  item_id: 7001,
  codigo: '7790000000017',
  descripcion: 'Cable de red demo cat. 6, 3 metros, azul',
  marca: 'DEMO',
  iva: '21.00',
  precio_gremio: '1278.00',
  precio_sugerido: '1384.50',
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
  motivo: null,
};
export const TECLADO = { ...CABLE, item_id: 7003, descripcion: 'Teclado demo', motivo: 'Falta pasarlo a Odoo' };

export const OPCIONES = {
  vendedores: [
    { sm_id: 11, nombre: 'Ana Demo' },
    { sm_id: 12, nombre: 'Beto Demo' },
  ],
  vendedor: null,
  vendedor_editable: true,
};

export const PEDIDO = {
  id: 41,
  estado: 'borrador',
  editable: true,
  cliente: COMERCIO,
  vendedor: { sm_id: 11, nombre: 'Ana Demo' },
  lineas: [
    {
      item_id: 7001,
      codigo: CABLE.codigo,
      descripcion: CABLE.descripcion,
      cantidad: 3,
      precio_neto: '100.50',
      iva: '21.00',
      subtotal: '301.50',
    },
    {
      item_id: 7002,
      codigo: MOUSE.codigo,
      descripcion: MOUSE.descripcion,
      cantidad: 1,
      precio_neto: '1000.00',
      iva: '10.50',
      subtotal: '1000.00',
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
export const PEDIDO_CONFIRMADO = {
  ...PEDIDO,
  id: 40,
  estado: 'confirmado',
  editable: false,
  cliente: { ...COMERCIO, cust_id: 503, nombre: 'Distribuidora Ejemplo de Nombre Bastante Largo SRL' },
};

export const LISTA = { total: 2, pedidos: [PEDIDO, PEDIDO_CONFIRMADO] };

/** `api.get` over the data above; `cambios` replaces an answer by its path. */
export function responder(cambios = {}) {
  const respuestas = {
    '': LISTA,
    '/opciones': OPCIONES,
    '/clientes': [COMERCIO, COMERCIO_VIEJO],
    '/clientes/501': COMERCIO,
    '/clientes/502': COMERCIO_VIEJO,
    '/productos': [CABLE, MOUSE, TECLADO],
    '/productos/elegidos': [CABLE, MOUSE],
    ...cambios,
  };
  return (url) => {
    const data = respuestas[url.replace('/ventas-fuera-pedidos', '')];
    return data instanceof Error ? Promise.reject(data) : Promise.resolve({ data });
  };
}
