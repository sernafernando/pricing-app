/** What the form and the correction share: an order as its fields hold it, and as it is sent. */
export const URL = '/administracion/compras-nuevas/pedidos';

const TEXTS = ['payment_terms', 'payment_date', 'invoice_number', 'invoice_documents', 'order_documents', 'notes'];
const plain = (number) => (number === null || number === undefined ? '' : String(Number(number)));

export const papersOf = (order) => ({
  ...Object.fromEntries(TEXTS.map((name) => [name, order?.[name] ?? ''])),
  needs_pickup: order?.needs_pickup ?? false,
});

export const papersToSend = (form) => ({
  ...Object.fromEntries(TEXTS.map((name) => [name, form[name].trim() || null])),
  needs_pickup: form.needs_pickup,
});

export const linesOf = (order) =>
  (order?.lines ?? []).map((l) => ({
    key: `saved-${l.id}`,
    item_id: l.item_id,
    code: l.code,
    name: l.name,
    vat_rate: l.vat_rate,
    warehouse_id: l.warehouse_id,
    warehouse_name: l.warehouse_name,
    quantity: String(l.quantity),
    unit_cost: plain(l.unit_cost),
    discount: Number(l.discount) ? plain(l.discount) : '',
  }));

export const linesToSend = (lines) =>
  lines.map((l) => ({
    item_id: l.item_id,
    warehouse_id: Number(l.warehouse_id),
    quantity: Number(l.quantity),
    unit_cost: l.unit_cost,
    discount: l.discount || '0',
  }));

export const rateOf = (order) => plain(order?.exchange_rate);

/** The options, plus the one the order has if it is not offered any more. */
export const withCurrent = (options, id, name) =>
  !id || options.some((o) => o.id === Number(id)) ? options : [...options, { id: Number(id), name: name || `#${id}` }];

/** Why an order that was just approved did not get to Odoo, or null. Its history comes with the newest first. */
export const notInOdoo = (order) => {
  const last = order?.events?.[0];
  if (last?.kind === 'no_enviado_a_odoo') return last.data.reason;
  if (last?.kind === 'sin_respuesta_de_odoo' && last.data.tried === 'enviado_a_odoo') return 'Odoo no contestó y no se sabe si llegó.';
  return null;
};

/** "2027-01-28" as it is read here. By its parts: as a date it would be the day before. */
export const day = (iso) => (iso ? iso.split('-').reverse().join('/') : '—');

/** Today in Argentina, as a date field holds it: in UTC it is already tomorrow at night. */
export const today = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Argentina/Buenos_Aires' }).format(new Date());
