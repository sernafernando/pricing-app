import { useEffect, useState } from 'react';
import api from '../services/api';

const URL = '/ventas-fuera-pedidos/odoo';
const PASANDO_MS = 3_000;
// Not a matter of seconds: it is turned off, or tried again after minutes.
const DEMORADO_MS = 30_000;
const NADA = { cliente: null, productos: {} };

/**
 * What was chosen in a sale goes to Odoo by itself: it is asked once for each choice, and then read again until all of it
 * is there. Nobody waits for it, and saving the sale asks too: one that fails here is only tried again.
 * Returns the notices, `{ texto, demorado }`: `cliente` and `productos` by id, only of what is not in Odoo yet.
 */
export default function usePaseOdoo(custId, itemIds) {
  const elegido = custId || itemIds.length ? JSON.stringify([custId ?? null, [...new Set(itemIds)].sort((a, b) => a - b)]) : null;
  const [avisos, setAvisos] = useState({ de: null, data: NADA });

  useEffect(() => {
    if (!elegido) return undefined;
    const [cust_id, item_ids] = JSON.parse(elegido);
    let vigente = true;
    let espera;
    const seguir = async (pedir) => {
      let pedido = false;
      let ms = DEMORADO_MS;
      try {
        const { data } = pedir
          ? await api.post(URL, { cust_id, item_ids })
          : await api.get(URL, { params: { cust_id: cust_id ?? undefined, item_id: item_ids }, paramsSerializer: { indexes: null } });
        if (!vigente) return;
        pedido = true;
        const leidos = { cliente: data?.cliente ?? null, productos: data?.productos ?? {} };
        setAvisos({ de: elegido, data: leidos });
        const faltan = [leidos.cliente, ...Object.values(leidos.productos)].filter(Boolean);
        if (faltan.length === 0) return;
        if (faltan.some((aviso) => !aviso.demorado)) ms = PASANDO_MS;
      } catch {
        if (!vigente) return;
      }
      espera = setTimeout(() => seguir(pedir && !pedido), ms);
    };
    seguir(true);
    return () => {
      vigente = false;
      clearTimeout(espera);
    };
  }, [elegido]);

  // Until the new choice is answered, what is known of the ones that were already chosen stays.
  return elegido ? avisos.data : NADA;
}
