import { useState } from 'react';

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

/**
 * What is typed of each line, `{line_id: '2'}`. It begins again when the saved units (`done`, 'arrived' or 'counted')
 * change, also if somebody else saved them or if the answer was lost: they are not offered twice.
 */
export function useBatch(lines, done, first) {
  const saved = lines.map((line) => line[done]).join();
  const begin = () => ({ saved, units: Object.fromEntries(lines.map((line) => [line.line_id, first(line)])) });
  const [batch, setBatch] = useState(begin);
  if (batch.saved !== saved) setBatch(begin());
  return [batch.units, (units) => setBatch({ saved, units })];
}

/** The batch as it is sent, without the ones in zero. `already` is what the screen shows: the server checks it. */
export const unitsToSend = (batch, lines, done) =>
  lines
    .map((line) => ({ line_id: line.line_id, quantity: Number(batch[line.line_id]), already: line[done] }))
    .filter((one) => one.quantity > 0);
