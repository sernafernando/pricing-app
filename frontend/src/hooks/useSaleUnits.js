import { useCallback, useEffect, useRef, useState } from 'react';
import { CHANNEL } from '../components/documentMessages/useDocumentMessages';
import { mensajeError } from '../components/ventasFueraPdf/formato';
import api from '../services/api';
import useScanQueue from './useScanQueue';
import { useSSEChannel } from './useSSEChannel';

/** What has to be scanned of a sale and what already was (`/sale-units`). `version`: the saved sale on the screen; null
 * `saleId`, there is none. Somebody else's scans arrive here too. */
export default function useSaleUnits(saleId, version) {
  const url = `/sale-units/${saleId}`;
  const [state, setState] = useState({ id: null, data: null, error: null });
  const turn = useRef(0);
  const open = useRef(saleId); // an answer that comes after changing to another sale is not for the screen

  const keep = useCallback(
    (data) => {
      if (open.current !== saleId) return;
      turn.current += 1; // a reading on its way is older than this answer
      setState({ id: saleId, data, error: null });
    },
    [saleId],
  );
  const refresh = useCallback(async () => {
    if (saleId === null || open.current !== saleId) return false;
    turn.current += 1;
    const mine = turn.current;
    try {
      const { data } = await api.get(url);
      if (mine === turn.current) setState({ id: saleId, data, error: null });
      return true;
    } catch (err) {
      const error = mensajeError(err, 'No se pudo leer lo pistoleado de la venta.');
      if (mine === turn.current) setState((now) => ({ id: saleId, data: now.id === saleId ? now.data : null, error }));
      return false;
    }
  }, [url, saleId]);

  useEffect(() => {
    open.current = saleId;
  }, [saleId]);
  useEffect(() => {
    refresh();
    return () => {
      turn.current += 1; // what arrives after leaving is of another sale
    };
  }, [refresh, version]);
  useSSEChannel(
    CHANNEL,
    (event) => {
      if (event?.data?.document_kind === 'sales_order' && event.data.document_id === saleId) refresh();
    },
    { onOpen: refresh },
  );

  const { messages, say, enqueue } = useScanQueue(refresh, saleId);
  const send = useCallback(
    (ask, failed, subject, code) =>
      enqueue(async () => {
        const { data } = await ask();
        keep(data.sale);
        if (data.answer) say({ ...data.answer, code, tone: data.answer.tone === 'error' ? 'danger' : data.answer.tone });
      }, failed, subject),
    [enqueue, keep, say],
  );

  const current = state.id === saleId ? state : { data: null, error: null };
  return {
    data: current.data,
    error: current.error,
    refresh,
    messages,
    /** `itemId`: which one it is, when two products share that EAN. */
    scan: (raw, itemId = null) => {
      const code = raw.trim();
      if (code) send(() => api.post(url, { code, item_id: itemId }), `No se sumó ${code}`, code, code);
    },
    count: (item, quantity, byHand) =>
      send(() => api.post(`${url}/count`, { item_id: item.item_id, quantity, by_hand: byHand }), 'No se sumó nada', item.name),
    takeOut: (tick) => send(() => api.delete(`${url}/units/${tick.id}`), `No se sacó ${tick.serial}`, tick.serial),
    startOver: (item) =>
      send(() => api.delete(`${url}/products/${item.item_id}`), `No se volvió a cero ${item.name}`, item.name),
  };
}
