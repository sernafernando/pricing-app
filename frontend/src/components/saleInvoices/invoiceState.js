/** What each state of a document says (`ventas_documentos.estado`), on the box and in the list of sales. */

export const SENDING = 'enviando';
export const ISSUED = 'emitido';
export const REFUSED = 'rechazado';
export const CLOSED = 'cerrado';
export const INVOICE = 'factura';

const STATES = {
  [SENDING]: { text: 'Enviando', tone: 'info' },
  [ISSUED]: { text: 'Emitida', tone: 'success' },
  [REFUSED]: { text: 'Rechazada', tone: 'danger' },
  [CLOSED]: { text: 'Cerrada sin emitir', tone: 'neutral' },
};

export function stateOf({ estado, sin_respuesta: noAnswer, necesita_persona: needsPerson }) {
  if (estado === SENDING && needsPerson) return { text: 'La revisa un administrador', tone: 'warning' };
  if (estado === SENDING && noAnswer) return { text: 'Sin respuesta', tone: 'warning' };
  return STATES[estado] ?? { text: estado, tone: 'neutral' };
}

/** `Factura A 00001-00000007`, or only what it is while it has no number. */
export const nameOf = ({ clase = INVOICE, letra, numero }) =>
  [clase === INVOICE ? 'Factura' : 'Nota de crédito', letra, numero].filter(Boolean).join(' ');

/** The button and the window that close one that waits for a person. */
export const closeLabel = ({ clase }) => `Cerrar sin ${clase === INVOICE ? 'factura' : 'nota de crédito'}`;

/** Only production is a real one: anything else, or not knowing, is marked. */
export const isTest = (environment) => environment !== 'production';

/** Where a document was issued, whatever Pricing uses today. Until ARCA answers, today's. */
export const environmentOf = (document, today) => document.ambiente ?? today;

/** ARCA approved the credit note of that invoice: it is as if it had not been issued. */
export const isCredited = (invoice, documents) =>
  documents.some(({ clase, estado, origen_id: of }) => clase !== INVOICE && estado === ISSUED && of === invoice.id);
