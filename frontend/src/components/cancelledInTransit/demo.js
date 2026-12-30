/** Invented parcels, as the server gives them, for the tests of this screen. "Today" is 05/02. */
const NORTE = { id: 1, name: 'Mensajería Norte', color: '#2563eb' };
const SUR = { id: 2, name: 'Mensajería Sur', color: '#16a34a' };
const OESTE = { id: 3, name: 'Mensajería Oeste', color: '#d97706' };
export const CARRIERS = [NORTE, OESTE, SUR];
const day = (text) => {
  const [date, hour] = text.split(' ');
  const [d, m] = date.split('/');
  return `2027-${m}-${d}T${hour}:00-03:00`;
};
export const mark = (at, by, note = null) => ({ at: day(at), by, note });
const parcel = (n, carrier, left, by, cancelled, days, exit, name, serials, more) => ({
  shipping_id: `49000000${n}`,
  sale: `200000000000${n}`,
  products: [{ name, ean: `7790000000${n}`, quantity: Math.max(1, serials.length), needs_serial: serials.length > 0, serials }],
  units_read: 0,
  units: Math.max(1, serials.length),
  carrier,
  now_with: null,
  left_at: left && day(left),
  scanned_by: by,
  cancelled_at: day(cancelled),
  days,
  exit,
  old: false,
  suggest_lost: days >= 30,
  delivered: null,
  back: null,
  lost: null,
  invoiced: null,
  covered: null,
  ...more,
});
const ONE = 'Operador Demo 1';
const TWO = 'Operador Demo 2';
const USER_1 = 'Usuario Demo 1';
const USER_2 = 'Usuario Demo 2';
export const WAITING = [
  parcel(101, NORTE, '05/01 16:40', ONE, '05/01 19:12', 31, 'shipped', 'Router Demo AX1500 doble banda', ['DEMO-RT-000101']),
  parcel(102, SUR, '20/01 15:05', TWO, '21/01 10:31', 15, 'visited', 'Notebook Demo 15" 16 GB', ['DEMO-NB-000102']),
  parcel(103, NORTE, '28/01 16:12', ONE, '28/01 17:58', 8, 'shipped', 'Cámara Demo WiFi interior', ['DEMO-CM-000103', 'DEMO-CM-000104'], { now_with: OESTE }),
  parcel(104, OESTE, '03/02 15:47', TWO, '03/02 20:20', 2, 'visited', 'Router Demo AX1500 doble banda', ['DEMO-RT-000120']),
  parcel(105, SUR, '04/02 14:30', ONE, '04/02 14:52', 1, 'scan', 'Cable Demo HDMI 2 m', []),
  parcel(106, NORTE, '04/02 16:02', TWO, '04/02 18:44', 1, 'sent', 'Auricular Demo Bluetooth', [], { shipping_id: 'MAN_DEMO_106', sale: 'por fuera N° 1106' }),
];
const as = (n, from, more) => ({ ...from, shipping_id: `490000000${n}`, suggest_lost: false, ...more });
export const back = (at, by, method, more) => ({
  ...mark(at, by), method, condition: null, serial_read: false, other_serial: null, chosen_among: null, was_lost: null, ...more,
});
export const BACK = [
  as(91, WAITING[0], { back: back('05/02 09:41', USER_1, 'label', { serial_read: true }) }),
  as(92, WAITING[4], { back: back('05/02 09:38', USER_1, 'ean') }),
  as(93, WAITING[1], { back: back('05/02 09:30', USER_2, 'serial', { condition: 'other_serial', other_serial: 'DEMO-NB-000777' }) }),
  as(95, WAITING[1], { back: back('05/02 09:12', USER_1, 'label', { condition: 'empty', note: 'Llegó cerrada y sin el equipo' }) }),
  as(94, WAITING[2], { back: back('04/02 17:15', USER_2, 'label') }),
  as(96, WAITING[3], { back: back('04/02 16:50', USER_2, 'ean', { chosen_among: 2 }) }),
  as(97, WAITING[0], {
    back: back('04/02 16:31', USER_2, 'by_hand', { note: 'Sin etiqueta', was_lost: mark('01/02 10:00', USER_1) }),
    invoiced: mark('03/02 12:10', USER_1),
  }),
];
const invoiced = mark('04/02 12:10', USER_1);
const covered = mark('05/02 10:02', USER_2);
export const LOST = [
  as(87, WAITING[4], { lost: mark('01/02 09:10', USER_1), invoiced, delivered: 'ml' }),
  as(81, WAITING[3], { lost: mark('04/02 11:02', USER_1, 'Avisaron que no aparece') }),
  as(82, WAITING[0], { lost: mark('03/02 09:20', USER_2), invoiced }),
  as(83, WAITING[2], { lost: mark('03/02 09:18', USER_2) }),
  as(84, WAITING[0], { lost: mark('03/02 09:15', USER_2) }),
  as(85, WAITING[1], { lost: mark('02/02 16:40', USER_1), invoiced, covered }),
  as(86, WAITING[5], { lost: mark('02/02 16:38', USER_1, 'Lo pagaron sin factura'), covered }),
];
export const OLD = [
  as(71, WAITING[1], { old: true, left_at: '2026-12-22T15:05:00-03:00', cancelled_at: '2026-12-23T10:31:00-03:00' }),
  as(73, WAITING[4], { old: true, left_at: null, scanned_by: null, carrier: null, cancelled_at: '2026-10-14T09:15:00-03:00', exit: 'visited' }),
];
export const LOOSE = [{ id: 7, ...mark('05/02 09:20', USER_1, 'Vino sin etiqueta'), code_read: 'DEMO-MS-000555', product: 'Mouse Demo inalámbrico' }];

const LISTS = { waiting: WAITING, back: BACK, lost: LOST, old: OLD, open: [...WAITING, ...LOST.filter((p) => !p.delivered), ...OLD] };
export function board({ view = 'waiting', search = '', unsure, invoiced: withInvoice, covered: withCover, to_settle: settle, carrier_id: carrier } = {}) {
  const parcels = (LISTS[view] ?? []).filter(
    (p) =>
      JSON.stringify([p.shipping_id, p.sale, p.products]).toLowerCase().includes(search.toLowerCase()) &&
      (unsure === undefined || (p.exit === 'scan') === unsure) &&
      (withInvoice === undefined || Boolean(p.invoiced) === withInvoice) &&
      (withCover === undefined || Boolean(p.covered) === withCover) &&
      (!settle || p.invoiced || p.covered) &&
      (!carrier || String(p.carrier?.id ?? 0) === String(carrier)),
  );
  return {
    start: '2026-12-28T00:00:00-03:00',
    counts: { waiting: 6, late: 3, suggest_lost: 1, back_today: 4, back: 7, to_settle: 1, lost: 7, loose: 1 },
    carriers: CARRIERS,
    parcels,
    total: view === 'loose' ? 1 : parcels.length,
    loose: view === 'loose' ? LOOSE.filter((x) => JSON.stringify(x).toLowerCase().includes(search.toLowerCase())) : [],
    to_invoice: view === 'lost' ? [{ carrier: NORTE, parcels: 2, units: 3 }, { carrier: OESTE, parcels: 1, units: 1 }] : [],
    to_cover: view === 'lost' ? [{ carrier: NORTE, parcels: 1, units: 1 }] : [],
  };
}

const answer = (kind, tone, title, text, more) => ({ kind, tone, title, text, settle: null, parcel: null, choices: [], method: null, can_mark: false, maybe_another_box: false, unit_id: null, shipping_id: null, ...more });
const came = (parcel, more) => ({ ...parcel, back: back('05/02 10:05', USER_1, 'label', more) });
/** What the server answers to each code. */
export const ANSWERS = {
  49000000102: answer('back', 'success', 'Volvió el envío 49000000102', 'Notebook Demo 15" 16 GB. Ya quedó anotado. Si querés confirmar que es la misma unidad, pistoleá la serie.', { parcel: came(WAITING[1]) }),
  '0102': answer('choose', 'warning', 'Un envío termina en 0102: ¿es éste?', 'Fijate la mensajería y el producto.', { choices: [WAITING[1]], method: 'typed' }),
  'DEMO-RT-000101': answer('back', 'success', 'Volvió el envío 49000000101', 'Router Demo AX1500 doble banda. Ya quedó anotado.', { parcel: came(WAITING[0], { serial_read: true }) }),
  'DEMO-NB-000777': answer('other_serial', 'error', 'Es otra unidad: la serie no es la que salió', 'Notebook Demo 15" 16 GB. En el envío 49000000102 salió DEMO-NB-000102 y leíste DEMO-NB-000777.', { parcel: WAITING[1], choices: [WAITING[1]], method: 'serial' }),
  7790000000105: answer('choose', 'warning', 'Hay un solo envío cancelado con ese producto: ¿es éste?', 'Cable Demo HDMI 2 m. El EAN dice qué producto es, no de qué envío vino.', { choices: [WAITING[4]], method: 'ean' }),
  7790000000101: answer('choose', 'warning', 'Ese producto está en 2 envíos cancelados: ¿cuál es?', 'Router Demo AX1500 doble banda. Elegí la venta. Si la caja tiene serie, pistoleala y no hace falta elegir.', { choices: [WAITING[0], WAITING[3]], method: 'ean' }),
  7790000000199: answer('unknown', 'warning', 'Ese producto no está en ningún envío cancelado', 'Mouse Demo inalámbrico. No lo pierdas: anotalo y queda en «Sin identificar» hasta saber de dónde vino.'),
  'DEMO-CM-000103': answer('progress', 'warning', 'Van 1 de 2: Cámara Demo WiFi interior', 'Envío 49000000103. Sigue en la lista hasta que esté completo.', { parcel: { ...WAITING[2], units_read: 1 } }),
  49000000200: answer('not_cancelled', 'warning', 'Ese envío no está cancelado', '49000000200: en Mercado Libre figura En camino.', { can_mark: true, shipping_id: '49000000200' }),
  49000000091: answer('already', 'warning', 'Ese envío ya había vuelto', 'Lo marcó Usuario Demo 1 el 05/02 a las 09:41. No se anotó de nuevo.', { parcel: BACK[0] }),
  49000000082: answer('back', 'success', 'Apareció: estaba como extraviado', 'Envío 49000000082, Router Demo AX1500 doble banda. Salió de Extraviados.', { settle: 'Ya estaba facturado a la mensajería (04/02 a las 12:10, Usuario Demo 1): hay que arreglarlo con ellos.', parcel: { ...came(LOST[1]), lost: null } }),
  49000000071: answer('back', 'success', 'Volvió el envío 49000000071, uno de los viejos', 'Notebook Demo 15" 16 GB. Es de antes de que empezara esta lista. Quedó anotado igual.', { parcel: came(OLD[0]) }),
};

/** The API of the screen, for `vi.mock('../../services/api')`. */
export const demoApi = {
  get: async (_url, { params } = {}) => ({ data: board(params) }),
  post: async (url, data) => ({
    data: url.endsWith('/scan')
      ? (ANSWERS[data.code] ?? answer('unknown', 'warning', 'No encontramos ese código', `${data.code}. Buscá el envío a mano, o anotalo en «Sin identificar» para no perderlo.`))
      : url.endsWith('/return')
        ? answer('back', 'success', 'Volvió el envío', 'Ya quedó anotado.', { parcel: came(WAITING[0]) })
        : { changed: 1 },
  }),
};
