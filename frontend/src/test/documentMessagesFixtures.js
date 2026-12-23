/** Invented messages of a document's chat, newest first, as the API gives them. */
const NONE = { changes: [], mentions: [], attachments: [], edited_at: null, deleted: false, mine: false };
const ANA = { id: 7, name: 'Ana Demo' };

export const PEOPLE = [ANA, { id: 8, name: 'Ana Demo Paz' }, { id: 9, name: 'Beto Muñoz' }];

export const MESSAGES = [
  {
    ...NONE,
    id: 15,
    kind: 'message',
    author: { id: 1, name: 'Operador Demo' },
    mine: true,
    body: '@Ana Demo el cliente pide que salga mañana a la mañana. Va el remito firmado.',
    mentions: [ANA],
    attachments: [{ id: 3, filename: 'remito-firmado-con-un-nombre-bastante-largo.pdf', mime_type: 'application/pdf', size_bytes: 340_000 }],
    created_at: '2026-12-23T18:42:00-03:00',
    edited_at: '2026-12-23T18:44:00-03:00',
  },
  {
    ...NONE,
    id: 14,
    kind: 'event',
    author: { id: 1, name: 'Operador Demo' },
    body: 'Corrigió la venta',
    changes: [
      { label: 'Cliente', before: 'Comercio Demo SA (N° 501)', after: 'Distribuidora Ejemplo SRL (N° 503)' },
      { label: 'Cantidad de Cable de red demo 2 m', before: '3', after: '5' },
      { label: 'Precio sin IVA de Mouse demo', before: '$ 1.000,00', after: '$ 950,00' },
      { label: 'Producto agregado', before: null, after: 'Teclado demo: 1 × $ 12.500,00' },
    ],
    created_at: '2026-12-23T18:30:00-03:00',
  },
  { ...NONE, id: 13, kind: 'message', author: ANA, body: '', deleted: true, created_at: '2026-12-23T17:05:00-03:00' },
  { ...NONE, id: 12, kind: 'message', author: ANA, body: '¿Le confirmamos el precio?', created_at: '2026-12-23T16:58:00-03:00' },
  { ...NONE, id: 11, kind: 'event', author: null, body: 'No se pudo emitir la factura: el CUIT no es válido', created_at: '2026-12-23T16:20:00-03:00' },
  { ...NONE, id: 10, kind: 'event', author: { id: 1, name: 'Operador Demo' }, body: 'Creó la venta', created_at: '2026-12-23T15:10:00-03:00' },
];

/** `api.get` of a document's chat over the data above. */
export function answerChat(page = { messages: MESSAGES, has_more: false }) {
  return (url) => Promise.resolve({ data: url.endsWith('/people') ? PEOPLE : page });
}
