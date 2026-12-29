/** What the screens of Depósito share. An order somebody goes to fetch is "retirado", as today. */
const ARRIVES = {
  banner: 'Cargá y guardá cuánto recibiste por línea. Al cubrir el total, “Guardar esta recepción” se deshabilita y tenés que marcar el pedido como recibido completo.',
  save: 'Guardar esta recepción',
  whole: 'Marcar pedido como recibido completo',
  already: 'Ya recibido',
  now: 'A recibir ahora',
  undo: 'Deshacer recibido',
};
const IS_FETCHED = {
  banner: 'Cargá y guardá cuánto retiraste por línea. Al cubrir el total, “Guardar este retiro” se deshabilita y tenés que marcar el pedido como retirado completo.',
  save: 'Guardar este retiro',
  whole: 'Marcar pedido como retirado completo',
  already: 'Ya retirado',
  now: 'A retirar ahora',
  undo: 'Deshacer retiro',
};

export const wordsOf = (needsPickup) => (needsPickup ? IS_FETCHED : ARRIVES);

/** `{line_id: '2'}` as it is sent, without the ones in zero. */
export const unitsToSend = (batch) =>
  Object.entries(batch)
    .map(([id, quantity]) => ({ line_id: Number(id), quantity: Number(quantity) }))
    .filter((one) => one.quantity > 0);
