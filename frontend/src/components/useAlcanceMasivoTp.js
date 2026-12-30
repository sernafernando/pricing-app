import { useEffect, useState } from 'react';
import api from '../services/api';
import { chunkIds } from './resolveFilteredItemIds';

const IDLE = { status: 'idle', productos: [] };
const MAX_ITEMS_POR_REQUEST = 100;

/**
 * What a bulk markup over the Costo TP would do with each product (`POST /precios/aplicar-markup-masivo/alcance`):
 * calculate it, leave it out, or ask first because another store's publications share its price. Asked again when
 * the cuotas switch changes, since it decides which lists move. A stale answer never lands.
 */
export default function useAlcanceMasivoTp(itemIds, recalcularCuotas, enabled) {
  const [state, setState] = useState(IDLE);
  useEffect(() => {
    if (!enabled) {
      setState(IDLE);
      return undefined;
    }
    let vigente = true;
    setState({ status: 'loading', productos: [] });
    (async () => {
      try {
        const productos = [];
        for (const lote of chunkIds(itemIds, MAX_ITEMS_POR_REQUEST)) {
          const { data } = await api.post('/precios/aplicar-markup-masivo/alcance', { item_ids: lote, recalcular_cuotas: recalcularCuotas });
          if (!vigente) return;
          productos.push(...data.productos);
        }
        setState({ status: 'ready', productos });
      } catch {
        if (vigente) setState({ status: 'error', productos: [] });
      }
    })();
    return () => {
      vigente = false;
    };
  }, [itemIds, recalcularCuotas, enabled]);
  return state;
}
