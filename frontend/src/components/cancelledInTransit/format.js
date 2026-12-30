const WHEN = new Intl.DateTimeFormat('es-AR', {
  timeZone: 'America/Argentina/Buenos_Aires',
  day: '2-digit',
  month: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

/** "05/02 16:40", in Argentina wherever the browser is. */
export function when(iso) {
  if (!iso) return '';
  const { day, month, hour, minute } = Object.fromEntries(WHEN.formatToParts(new Date(iso)).map((p) => [p.type, p.value]));
  return `${day.padStart(2, '0')}/${month.padStart(2, '0')} ${hour}:${minute}`;
}

export const parcels = (n) => `${n} ${n === 1 ? 'envío' : 'envíos'}`;

export const EXITS = {
  visited: 'Fue al domicilio',
  shipped: 'Salió, sin visita',
  sent: 'Envío propio, en camino',
};

export const CONDITIONS = {
  empty: 'Caja vacía',
  broken: 'Producto roto o golpeado',
  incomplete: 'Falta una parte',
  wrong_product: 'Vino otro producto',
  other_serial: 'Otra serie',
};

const METHODS = { label: 'Etiqueta', typed: 'Etiqueta', serial: 'Serie correcta', ean: 'EAN', by_hand: 'A mano', shipments: 'Marcado en Envíos' };

/** How a parcel that came back was checked: the pill and what goes under it. */
export function checked({ back, products }) {
  const notes = [];
  if (back.other_serial) {
    const sent = products.flatMap((p) => p.serials).join(', ');
    notes.push(`Vino ${back.other_serial}${sent && `, salió ${sent}`}`);
  }
  if (back.chosen_among > 1) notes.push(`Eligió la venta entre ${back.chosen_among}`);
  if (!back.condition && !back.serial_read && products.some((p) => p.needs_serial)) notes.push('Serie sin leer');
  if (back.was_lost) notes.push(`Estuvo extraviado desde el ${when(back.was_lost.at)}`);
  if (back.note) notes.push(`«${back.note}»`);
  if (back.condition) return { text: CONDITIONS[back.condition], tone: 'danger', notes };
  if (back.serial_read) return { text: 'Serie correcta', tone: 'success', notes };
  const byHand = back.method === 'by_hand' || back.method === 'shipments' || !back.method;
  return { text: METHODS[back.method] ?? METHODS.shipments, tone: byHand ? 'warning' : 'success', notes };
}

export const names = ({ products }) =>
  products.map((p) => (p.quantity > 1 ? `${p.name} × ${p.quantity}` : p.name)).join(', ') || 'Sin producto cargado';
