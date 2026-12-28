import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../services/api';

const URL = '/ventas-fuera-pedidos/odoo';
const PASANDO_MS = 3_000;
// Not a matter of seconds: it is turned off, or tried again after minutes.
const DEMORADO_MS = 30_000;
const NADA = { cliente: null, productos: {} };

/**
 * What is chosen in a sale goes to Odoo by itself. Nobody waits for it, and saving the sale asks for it too.
 * - `elegir({ cust_id, item_ids })`: the one just chosen; what a saved sale already had is only read.
 * - `cliente` and `productos` (by id): `{ texto, demorado }` of what the sale has and is not in Odoo yet, read again
 *   until all of it is there.
 */
export default function usePaseOdoo(custId, itemIds) {
  const elegido = custId || itemIds.length ? JSON.stringify([custId ?? null, [...new Set(itemIds)].sort((a, b) => a - b)]) : null;
  const [avisos, setAvisos] = useState({ custId: null, ...NADA });
  const pedido = useRef(null);

  const elegir = useCallback((cuerpo) => {
    // All of them: two may be chosen in a row.
    pedido.current = Promise.all([pedido.current, api.post(URL, cuerpo).catch(() => null)]);
  }, []);

  useEffect(() => {
    if (!elegido) return undefined;
    const [cust_id, item_ids] = JSON.parse(elegido);
    let vigente = true;
    let espera;
    const leer = async () => {
      let ms = DEMORADO_MS;
      try {
        await pedido.current; // read before that, it would say it was not asked for
        if (!vigente) return;
        const { data } = await api.get(URL, {
          params: { cust_id: cust_id ?? undefined, item_id: item_ids },
          paramsSerializer: { indexes: null },
        });
        if (!vigente) return;
        const [cliente, productos] = [data?.cliente ?? null, data?.productos ?? {}];
        setAvisos({ custId: cust_id, cliente, productos });
        const faltan = [cliente, ...Object.values(productos)].filter(Boolean);
        if (faltan.length === 0) return;
        if (faltan.some((aviso) => !aviso.demorado)) ms = PASANDO_MS;
      } catch {
        if (!vigente) return;
      }
      espera = setTimeout(leer, ms);
    };
    leer();
    return () => {
      vigente = false;
      clearTimeout(espera);
    };
  }, [elegido]);

  // Until the new choice is read, what is known of the ones the sale already had stays; another customer's does not.
  return {
    elegir,
    cliente: custId && avisos.custId === custId ? avisos.cliente : null,
    productos: itemIds.length ? avisos.productos : NADA.productos,
  };
}
