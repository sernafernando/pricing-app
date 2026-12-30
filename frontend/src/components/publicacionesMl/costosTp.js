import { createContext, useContext } from 'react';

/**
 * "Costos TP" of Publicaciones ML (owner, 30/12): on, the TP store's publications show their markup over today's
 * Costo TP and the rest over the costo SI. Off by default, so a component shared with other screens (the promotions,
 * the variations) asks and shows what it always did unless Publicaciones ML turns it on.
 */
export const CostosTpContext = createContext(false);

export const useCostosTp = () => useContext(CostosTpContext);

const NO_ARGS = [];
const TP_ARGS = [{ costos_tp: true }];

/** The extra argument of a read that follows the tick, to spread: nothing at all while it is off. */
export const useCostosTpArgs = () => (useCostosTp() ? TP_ARGS : NO_ARGS);

/** The cost a publication's markup is over, as its caption: only with the tick on (`costoTp`: the row's `costo_tp`,
 * which only the TP store's publications bring). */
export function markupSobre(costosTp, costoTp) {
  if (!costosTp) return null;
  return costoTp ? 's/ Costo TP' : 's/ Costo SI';
}

/** A markup "c/ SO" of a product without sell out today, with the tick on: said, never the plain markup repeated. */
export const SIN_SO = { label: 'sin sell out', title: 'El producto no tiene sell out hoy: vale el markup sin sell out' };

/** Why a TP publication shows no Costo TP. */
export const COSTO_TP_ESTADOS = {
  sin_costo: { label: 'sin costo TP', title: 'El producto no está en la lista TP-Link ni en la de GBP' },
  por_variacion: { label: 'por variación', title: 'Sus variaciones son de productos distintos: el costo TP va en cada una' },
  no_leido: { label: '—', title: 'No se pudo leer el costo TP: recargá para volver a intentar' },
  sin_producto: { label: '—', title: 'La publicación no está vinculada a un producto' },
};
