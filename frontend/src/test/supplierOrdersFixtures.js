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
  ...more,
});

const PESOS = { currency: 'ARS', exchange_rate: null, total: '640200.00', supplier_id: 900000002, supplier_name: 'Proveedor de Prueba 2' };

export const ORDERS = [
  order(14, 'borrador'),
  order(13, 'pendiente_aprobacion', PESOS),
  order(12, 'aprobado'),
  order(11, 'aprobado', { exchange_rate: null }),
  order(10, 'rechazado', PESOS),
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
  needs_pickup: false,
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

const FILES = [
  { id: 1, nombre_archivo: 'Presupuesto demo.pdf', mime_type: 'application/pdf', tamano_bytes: 184320, tipo: null, subido_por_nombre: 'Ana Demo', created_at: '2026-12-29T13:10:00Z' },
];

/** What a GET answers. */
export function answer(url, orders = ORDERS) {
  if (url.endsWith('/opciones')) return OPTIONS;
  if (url.endsWith('/productos')) return [PRODUCT];
  if (url.endsWith('/adjuntos')) return FILES;
  const id = Number(url.match(/\/pedidos\/(\d+)$/)?.[1]);
  if (id) return detailOf(orders.find((o) => o.id === id));
  return { items: orders, total: orders.length };
}
