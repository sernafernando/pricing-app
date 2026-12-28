/** What a shipment says (`etiquetas_envio`), on the box of a sale and in the list of sales. */

const STATES = {
  ready_to_ship: { text: 'Pendiente', tone: 'warning' },
  shipped: { text: 'En tránsito', tone: 'info' },
  delivered: { text: 'Entregado', tone: 'success' },
};
const FLAGS = {
  envio_cancelado: 'Cancelado',
  duplicado: 'Duplicado',
  mal_pasado: 'Mal pasado',
  otro: 'Fuera de circuito',
};

export const stateOf = ({ flag, status }) =>
  flag ? { text: FLAGS[flag] ?? flag, tone: 'danger' } : (STATES[status] ?? { text: status, tone: 'neutral' });
