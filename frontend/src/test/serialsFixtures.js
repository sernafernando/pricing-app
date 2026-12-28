/** Invented purchases for "Seriar productos", as `GET /serial-units/purchases` answers. */
const line = (pod_id, item_id, code, name, arrived, serials) => ({
  oc_comp_id: 1,
  oc_bra_id: 1,
  oc_poh_id: 50,
  pod_id,
  item_id,
  pedido_id: 7,
  code,
  name,
  arrived,
  pending: arrived - serials.length,
  units: serials.map((serial, index) => ({ id: pod_id * 100 + index + 1, serial })),
});

export const monitor = (...serials) => line(1, 501, '7790000000017', 'Monitor demo 24" IPS', 6, serials);
export const memory = (...serials) => line(2, 502, '7790000000024', 'Memoria demo 8 GB', 4, serials);
export const disk = (...serials) => line(3, 503, '7790000000031', 'Disco demo 480 GB', 1, serials);

export function purchase(lines = [monitor('SN-1', 'SN-2'), memory(), disk('SSD-55210')]) {
  return {
    id: 7,
    number: 'P-1204',
    supplier: 'Proveedor Demo SRL',
    arrived_on: '2026-12-28',
    state: 'recibido',
    products: lines.length,
    missing: lines.reduce((sum, one) => sum + one.pending, 0),
    lines,
  };
}

const { lines: _lines, ...summary } = purchase([monitor('SN-1', 'SN-2'), memory()]);
export const purchases = {
  enabled: true,
  purchases: [summary, { ...summary, id: 8, number: 'P-1198', supplier: 'Otro Proveedor SA', state: 'con_faltantes', products: 1, missing: 1 }],
};

export const products = [
  { item_id: 501, code: '7790000000017', name: 'Monitor demo 24" IPS', missing: 9 },
  { item_id: 502, code: '7790000000031', name: 'Memoria demo 8 GB', missing: 4 },
];

const out = (code, reason, ...serials) => serials.map((serial) => ({ serial, code, reason, other_product: null }));
const many = (n, code, reason) => out(code, reason, ...Array.from({ length: n }, (_, index) => `SN-${code}-${index}`));

/** A column of `POST /serial-units/file`. */
export const fileColumn = (values) => ({
  column: null,
  code: '7790000000017',
  name: 'Monitor demo 24" IPS',
  purchase: 'P-1210',
  found: 0,
  enters: 0,
  waiting: 0,
  numbers: 0,
  in_gbp: 0,
  left_out: [],
  blocked: null,
  products: [],
  purchases: [],
  ...values,
});

/** The file of the approved mockup (capture 5), and a product that waits in two purchases. */
export const severalProducts = () => [
  fileColumn({ column: 'A', found: 50, enters: 47, waiting: 50, left_out: [...many(2, 'taken', 'Es de Monitor demo'), ...out('repeated', 'Está repetida en esta carga', 'SN-9')] }),
  fileColumn({ column: 'B', code: '7790000000031', name: 'Memoria demo 8 GB', found: 100, enters: 98, waiting: 100, numbers: 3, in_gbp: 1, left_out: out('digits', 'Perdió dígitos en Excel', '1,23457E+17', '1,23457E+17') }),
  fileColumn({
    column: 'C',
    code: '7790000000048',
    name: 'Disco demo 480 GB',
    found: 20,
    waiting: 15,
    left_out: many(20, 'column', 'Sobran 5'),
    blocked: 'Sobran 5: trae 20 series nuevas y hay 15 unidades sin serie. No puede haber más series que unidades. Sacá del archivo las 5 que no son.',
  }),
  fileColumn({
    column: 'D',
    code: '7790000000999',
    name: null,
    purchase: null,
    found: 10,
    left_out: many(10, 'column', 'Ese EAN no es de ningún producto'),
    blocked: 'Ese EAN no es de ningún producto. Corregilo en el Excel o cargalo en la ficha del producto.',
  }),
  fileColumn({
    column: 'E',
    code: '7790000000055',
    name: null,
    purchase: null,
    found: 12,
    left_out: many(12, 'column', 'Falta elegir el producto'),
    products: [{ item_id: 601, name: 'Teclado demo negro' }, { item_id: 602, name: 'Teclado demo blanco' }],
  }),
  fileColumn({
    column: 'F',
    code: '7790000000062',
    name: 'Notebook demo 15"',
    purchase: null,
    found: 3,
    left_out: many(3, 'column', 'Falta elegir la compra'),
    purchases: [
      { pedido_id: 7, number: 'P-1204', supplier: 'Proveedor Demo SRL', missing: 3 },
      { pedido_id: 8, number: 'P-1210', supplier: 'Otro Proveedor SA', missing: 6 },
    ],
  }),
];

const received = (pod_id, item_code, item_nombre, pod_qty, counted, serials) => ({
  pod_id,
  item_id: 500 + pod_id,
  item_code,
  item_nombre,
  deposito_nombre: 'Central',
  pod_qty: `${pod_qty}.000000`,
  cantidad_recibida_total: `${counted}.000000`,
  saldo_pendiente: `${pod_qty - counted}.000000`,
  sobrante: '0',
  oc_comp_id: 1,
  oc_bra_id: 1,
  oc_poh_id: 5120,
  serials,
});

/** A purchase in Depósito, as the listing answers. */
export const order = (changes) => ({
  id: 7,
  numero: 'P-1204',
  proveedor_id: 1,
  proveedor_nombre: 'Proveedor Demo SRL',
  estado: 'recibido',
  requiere_envio: false,
  oc_comp_id: 1,
  oc_bra_id: 1,
  oc_poh_id: 5120,
  ...changes,
});

/** `GET /recepcion/saldos` of that purchase, half counted and half serialised. */
export const balances = (changes) => ({
  pedido_id: 7,
  tiene_oc: true,
  estado: 'recibido',
  requiere_envio: false,
  serials: { on: true, loaded: 5, products: 2 },
  lineas: [
    received(1, 'MOU-DEMO-W', 'Mouse inalámbrico demo', 50, 0, null),
    received(2, 'TEC-DEMO-N', 'Teclado demo negro', 20, 18, null),
    received(3, 'MON-DEMO-24', 'Monitor demo 24" IPS', 6, 6, 2),
    received(4, 'MEM-DEMO-8', 'Memoria demo 8 GB', 4, 0, 0),
    received(5, 'DIS-DEMO-480', 'Disco demo 480 GB', 3, 3, 3),
  ],
  ...changes,
});
