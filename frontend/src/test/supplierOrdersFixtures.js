/** Invented answers of `/administracion/compras-nuevas/pedidos`, with the shape of its schemas. */
export const OPTIONS = {
  companies: [{ id: 1, name: 'Empresa Demo' }],
  suppliers: [
    { id: 900000001, name: 'Proveedor de Prueba 1' },
    { id: 900000002, name: 'Proveedor de Prueba 2' },
  ],
  warehouses: [
    { id: 1, name: 'Central' },
    { id: 2, name: 'Mostrador' },
  ],
  creators: [{ id: 7, name: 'Ana Demo' }],
};

export const PRODUCT = { item_id: 900000003, code: 'PRUEBA-TEC', name: 'Teclado de prueba', vat_rate: '21.00' };

const line = (id, code, name, quantity, unit_cost, discount, vat_rate, net) => ({
  id,
  item_id: 900000000 + id,
  code,
  name,
  warehouse_id: 1,
  warehouse_name: 'Central',
  quantity,
  unit_cost,
  discount,
  vat_rate,
  net,
});

const order = (id, status, more = {}) => ({
  id,
  number: `N-01-2026-000${id}`,
  status,
  company_id: 1,
  company_name: 'Empresa Demo',
  supplier_id: 900000001,
  supplier_name: 'Proveedor de Prueba 1',
  currency: 'USD',
  exchange_rate: '1450.000000',
  total: '763.05',
  payment_terms: '30 días',
  payment_date: '2027-01-28',
  created_by_name: 'Ana Demo',
  created_at: '2026-12-29T13:05:00Z',
  reception: null,
  process: null,
  payment_unknown: null,
  receiving: false,
  arrival_stopped: null,
  line_count: 3,
  units: 15,
  can_delete: false,
  needs_pickup: false,
  ...more,
});

const PESOS = { currency: 'ARS', exchange_rate: null, total: '640200.00', supplier_id: 900000002, supplier_name: 'Proveedor de Prueba 2' };

export const ORDERS = [
  order(14, 'borrador', { can_delete: true }),
  order(13, 'pendiente_aprobacion', PESOS),
  order(12, 'aprobado'),
  order(11, 'aprobado', { exchange_rate: null }),
  order(10, 'rechazado', PESOS),
];

const ON_ACCOUNT = 'en_cuenta_corriente';
export const PAYMENT_GONE = 'Se anuló el pago: para recibir lo que falta tiene que estar pagado o en cuenta corriente.';

/** One of each step of Depósito. */
export const RECEPTIONS = [
  order(28, ON_ACCOUNT, { process: 'por_recibir' }),
  order(27, ON_ACCOUNT, { process: 'por_recibir', receiving: true }),
  order(26, ON_ACCOUNT, { process: 'recibido', reception: 'recibido' }),
  order(25, ON_ACCOUNT, { process: 'faltantes_sin_res', reception: 'con_faltantes' }),
  order(24, ON_ACCOUNT, { process: 'faltantes_con_res', reception: 'con_faltantes' }),
  order(23, ON_ACCOUNT, { process: 'controlado', reception: 'controlado' }),
  order(22, 'aprobado', { ...PESOS, process: 'por_recibir', receiving: true, arrival_stopped: PAYMENT_GONE }),
];

/** An approved one in pesos, and how Odoo has it: `IN_ODOO` with its invoice and a payment, `NEW_IN_ODOO` with nothing. */
export const PESOS_ORDER = order(15, 'aprobado', PESOS);
export const NEW_IN_ODOO = { status: 'present', name: 'P00015', total: '640200.00', owed: '640200.00', paid: false, bills: [], payments: [] };
export const IN_ODOO = {
  ...NEW_IN_ODOO,
  owed: '440200.00',
  bills: [{ number: '00001-00000023', date: '2026-12-28', total: '640200.00', owed: '440200.00' }],
  payments: [
    { position: 1, source: 'Banco Demo', amount: '640200.00', date: '2026-12-28', undone: true },
    { position: 2, source: 'Caja Demo', amount: '200000.00', date: '2026-12-29', undone: false },
  ],
};
export const SOURCES = [
  { id: 46, name: 'Caja Demo', type: 'cash', currency: 'ARS', balance: '500000.00', ready: true },
  { id: 47, name: 'Banco Demo', type: 'bank', currency: 'ARS', balance: '1250000.50', ready: true },
  { id: 48, name: 'Banco sin cuenta', type: 'bank', currency: 'ARS', balance: '0.00', ready: false },
];

const event = (id, kind, user_name, hour, data = {}) => ({ id, kind, user_name, data, created_at: `2026-12-29T${hour}:00Z` });

export const detailOf = (summary, more = {}) => ({
  ...summary,
  net: '687.50',
  vat: '75.55',
  vat_by_rate: [
    { rate: '10.50', amount: '68.83' },
    { rate: '21.00', amount: '6.72' },
  ],
  company_legal_name: 'Demo SA',
  company_tax_id: '30-00000000-7',
  company_address: 'Calle Demo 123, Ciudad Demo',
  invoice_number: null,
  invoice_documents: null,
  order_documents: null,
  notes: 'Pasa a buscarlo Ana',
  approved_by_name: null,
  corrects_id: null,
  corrects_number: null,
  corrected_by_id: null,
  corrected_by_number: null,
  lines: [
    line(1, 'PRUEBA-MON-24', 'Monitor de prueba 24"', 6, '95.0000', '0.00', '10.50', '570.00'),
    line(2, 'PRUEBA-MEM-8', 'Memoria de prueba 8 GB', 4, '22.5000', '5.00', '10.50', '85.50'),
    line(3, 'PRUEBA-MOUSE', 'Mouse de prueba', 5, '6.4000', '0.00', '21.00', '32.00'),
  ],
  events: [
    event(3, 'aprobado', 'Carla Demo', '14:30'),
    event(2, 'enviado_aprobacion', 'Ana Demo', '13:12'),
    event(1, 'creado', 'Ana Demo', '13:05', { total: '763.05', currency: 'USD' }),
  ],
  ...more,
});

/** What arrived and what was counted of the 6, 4 and 5 units of each one. */
const UNITS = {
  28: [[0, 0, 0], [0, 0, 0]],
  27: [[4, 4, 5], [0, 0, 0]],
  26: [[6, 4, 5], [4, 0, 0]],
  25: [[6, 4, 5], [4, 4, 5]],
  24: [[6, 4, 5], [4, 4, 5]],
  23: [[6, 4, 5], [6, 4, 5]],
  22: [[4, 0, 0], [0, 0, 0]],
};
const PRODUCTS = [
  ['PRUEBA-MON-24', 'Monitor de prueba 24"', '2900900000001', 6],
  ['PRUEBA-MEM-8', 'Memoria de prueba 8 GB', '2900900000002', 4],
  ['PRUEBA-MOUSE', 'Mouse de prueba', '2900900000003', 5],
];

export const receptionOf = (id, more = {}) => {
  const { number, status, reception, process, arrival_stopped, needs_pickup } = RECEPTIONS.find((o) => o.id === id);
  const missing = reception === 'con_faltantes';
  return {
    order_id: id,
    number,
    status,
    reception,
    process,
    arrival_stopped,
    needs_pickup,
    responsible_id: 7,
    missing_text: missing ? 'Faltan 2 monitores' : null,
    resolution: process === 'faltantes_con_res' ? 'Los manda el jueves' : null,
    lines: PRODUCTS.map(([code, name, ean, ordered], i) => ({
      line_id: i + 1, code, name, ean, warehouse_name: 'Central', ordered, arrived: UNITS[id][0][i], counted: UNITS[id][1][i],
    })),
    ...more,
  };
};

/** The order 26 with "Seriar productos" on: the units counted of each product and its serials, null if it needs none. */
export const withSerials = (counted, serials, more = {}) => {
  const now = receptionOf(26, more);
  const loaded = serials.filter((n) => n > 0);
  return {
    ...now,
    serials: { on: true, loaded: loaded.reduce((sum, n) => sum + n, 0), products: loaded.length },
    lines: now.lines.map((line, i) => ({ ...line, arrived: line.ordered, counted: counted[i], serials: serials[i] })),
  };
};

const RESPONSIBLES = [{ id: 7, name: 'Ana Demo' }, { id: 8, name: 'Bruno Demo' }];
const DELETED = {
  id: 3, number: 'N-01-2026-00009', status: 'borrador', reason: 'Cargado dos veces', supplier_name: 'Proveedor de Prueba 1',
  company_name: 'Empresa Demo', currency: 'USD', total: '763.05', deleted_by_name: 'Ana Demo', created_at: '2026-12-29T15:00:00Z',
};

const FILES = [
  { id: 1, nombre_archivo: 'Presupuesto demo.pdf', mime_type: 'application/pdf', tamano_bytes: 184320, tipo: null, subido_por_nombre: 'Ana Demo', created_at: '2026-12-29T13:10:00Z' },
];

/** What a GET answers. */
export function answer(url, orders = ORDERS, params = {}) {
  if (url.endsWith('/papelera')) return { items: [DELETED], total: 1 };
  if (url.endsWith('/papelera/3')) return { ...DELETED, snapshot: { number: DELETED.number, notes: 'Una nota' } };
  if (url.endsWith('/responsables')) return RESPONSIBLES;
  const received = Number(url.match(/\/pedidos\/(\d+)\/recepcion$/)?.[1]);
  if (received) return receptionOf(received);
  if (url.endsWith('/opciones')) return OPTIONS;
  if (url.endsWith('/productos')) return [PRODUCT];
  if (url.endsWith('/fuentes-de-fondos')) return SOURCES;
  if (url.endsWith('/odoo')) return url.includes(`/${PESOS_ORDER.id}/`) ? IN_ODOO : { status: 'dollars', bills: [], payments: [] };
  if (url.endsWith('/adjuntos')) return FILES;
  const id = Number(url.match(/\/pedidos\/(\d+)$/)?.[1]);
  if (id) return detailOf([...orders, ...RECEPTIONS, PESOS_ORDER].find((o) => o.id === id));
  if (params.process) {
    const items = RECEPTIONS.filter((o) => o.process === params.process);
    return { items, total: items.length, notice: null };
  }
  return { items: orders, total: orders.length, notice: null };
}
