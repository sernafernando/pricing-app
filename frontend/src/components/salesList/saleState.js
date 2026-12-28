/** The states of a sale in the list (`services/sales_list.py`): each sale is in exactly one, and each has its filter. */
export const SALE_STATES = {
  draft: { filter: 'Borradores', text: 'Borrador', tone: 'neutral', hint: 'Todavía no se mandaron a facturar' },
  sending: { filter: 'Enviando', text: 'Enviando', tone: 'info', hint: 'La factura va en camino a ARCA' },
  unanswered: {
    filter: 'Sin respuesta',
    text: 'Sin respuesta',
    tone: 'warning',
    hint: 'La factura se mandó y todavía no hubo respuesta: se vuelve a preguntar solo',
  },
  review: {
    filter: 'En revisión',
    text: 'La revisa un administrador',
    tone: 'warning',
    hint: 'La factura se mandó varias veces sin respuesta: la revisa un administrador',
  },
  refused: { filter: 'Rechazadas', text: 'Rechazada', tone: 'danger', hint: 'ARCA rechazó la factura' },
  closed: {
    filter: 'Cerradas sin emitir',
    text: 'Cerrada sin emitir',
    tone: 'neutral',
    hint: 'Un administrador cerró la factura porque no llegó a salir',
  },
  invoiced: { filter: 'Facturadas', text: 'Facturada', tone: 'success', hint: 'Tienen su factura emitida' },
  credited: {
    filter: 'Con nota de crédito',
    text: 'Con nota de crédito',
    tone: 'warning',
    hint: 'Quedaron sin factura: hay que volver a facturarlas o anularlas',
  },
  cancelled: { filter: 'Anuladas', text: 'Venta anulada', tone: 'danger', hint: 'Ya no hay venta' },
};
const each = (field) => Object.fromEntries(Object.entries(SALE_STATES).map(([key, state]) => [key, state[field]]));

export const STATE_KEYS = Object.keys(SALE_STATES);
export const STATE_LABELS = each('filter');
export const STATE_HINTS = each('hint');
