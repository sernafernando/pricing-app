/** Invented sales being scanned, as `GET /sale-units/{id}` answers: capture 7, half way, and capture 9, complete. */
const ticks = (first, serials) => serials.map((serial, index) => ({ id: first + index, serial }));
const part = (item_id, name, code, needed, { serials = null, counted = 0 } = {}) => ({
  item_id, name, code, needed, needs_serial: serials !== null, serials: ticks(item_id * 10, serials ?? []), counted,
});
const line = (kind, quantity, own, parts = [own]) => ({
  item_id: own.item_id, code: own.code, name: own.name, quantity, kind, parts,
});

/** `full`: nothing is missing. */
export function units(full = false, changes = {}) {
  const more = (serials, ...rest) => (full ? [...serials, ...rest] : serials);
  const monitor = part(701, 'Monitor demo 24" IPS', 'MON-DEMO-24', 3, { serials: more(['MD24-7F3K9012', 'MD24-7F3K9047'], 'MD24-7F3K9051') });
  const mouse = part(702, 'Mouse inalámbrico demo', 'MOU-DEMO-W', 12, { counted: full ? 12 : 5 });
  const parts = [
    part(704, 'Gabinete demo', 'GAB', 1, { counted: 1 }),
    part(705, 'Motherboard demo', 'MB', 1, { serials: ['MB-55A0183'] }),
    part(706, 'Memoria demo 8 GB', 'RAM', 2, { serials: more(['RAM-0091827'], 'RAM-0091833') }),
    part(707, 'Disco demo 480 GB', 'SSD', 1, { serials: more([], 'SSD-44019A') }),
  ];
  return {
    id: 41,
    enabled: true,
    can_change: true,
    customer: 'Comercio Demo SA',
    shipment: { day: '2026-12-29', carrier: 'Logística Demo Norte' },
    needed: 20,
    done: full ? 20 : 10,
    missing: full ? '' : '1 monitor, 7 mouse, 1 memoria y 1 disco',
    lines: [
      line('serial', 3, monitor),
      line('ean', 12, mouse),
      line('parts', 1, part(703, 'PC demo B: 16 GB, disco 480 GB', 'PC-DEMO-B', 1), parts),
      line('none', 1, part(708, 'Envío a domicilio', 'ENVIO-DEMO', 1), []),
    ],
    left_over: [],
    problem: null,
    ...changes,
  };
}

const saleLine = ({ item_id, code, name, quantity }, index) => ({
  id: 900 + index, item_id, codigo: code, descripcion: name, cantidad: quantity, modo: 'con_iva', valor: '100.00', fijo: false,
  precio_neto: '82.64', precio_con_iva: '100.00', iva: '21.00', subtotal: '82.64', subtotal_con_iva: '100.00',
});
/** The lines of that sale for `GET /ventas-fuera-pedidos/41`, and their products. */
export const SALE_LINES = units().lines.map(saleLine);
export const SALE_PRODUCTS = SALE_LINES.map(({ item_id, codigo, descripcion }) => ({
  item_id, codigo, descripcion, marca: 'DEMO', iva: '21.00', motivo: null,
  precio_gremio: '82.64', precio_gremio_con_iva: '100.00', precio_sugerido: null, precio_sugerido_con_iva: null,
  markup_gremio: null, markup_sugerido: null,
}));

export const ANSWERS = {
  same: { tone: 'success', title: 'Es el correcto: Mouse inalámbrico demo', text: 'Van 5 de 12. Seguí pistoleando, o contá las que quedan:', item_id: 702, left: 7, choices: [] },
  other: { tone: 'error', title: 'No es de esta venta: es Monitor demo 27" IPS', text: 'Dejá esa caja y buscá la otra. No se sumó nada.', item_id: null, left: 0, choices: [] },
};
export const WAITING = {
  enabled: true,
  sales: [{ id: 41, customer: 'Comercio Demo SA', needed: 20, done: 10, missing: '1 monitor, 7 mouse, 1 memoria y 1 disco' }],
};
