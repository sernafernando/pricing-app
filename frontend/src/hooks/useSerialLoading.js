import { useCallback, useEffect, useRef, useState } from 'react';
import { mensajeError } from '../components/ventasFueraPdf/formato';
import api from '../services/api';
import useScanQueue from './useScanQueue';

const TITLES = { taken: 'Esa serie ya está cargada', ean: 'Leíste el EAN' };
const same = (a, b) => a.toUpperCase() === b.toUpperCase();
const keyOf = (line) => [line.oc_comp_id, line.oc_bra_id, line.oc_poh_id, line.pod_id, line.supplier_order_line_id, line.item_id].join('-');
// A line of an order made in Pricing has its own id, and none of the others.
const lineIn = ({ oc_comp_id, oc_bra_id, oc_poh_id, pod_id, item_id, supplier_order_line_id: id }) => ({
  ...(id ? { supplier_order_line_id: id } : { oc_comp_id, oc_bra_id, oc_poh_id, pod_id }),
  item_id,
});
const countOf = (line) => `${line.arrived - line.pending} de ${line.arrived}`;
const firstPending = (lines) => lines.find((line) => line.pending > 0) || lines[0];

/** One purchase in "Seriar productos". A scan is the EAN of one of its products, which changes to it, or a serial for the
 * product being loaded. */
export default function useSerialLoading(purchaseId, operatorId) {
  const [purchase, setPurchase] = useState(null);
  const [error, setError] = useState(null);
  const [activeKey, setActiveKey] = useState(null);
  // What the queue reads: the state of a render would be the one from before the scans still waiting.
  const now = useRef({ lines: [], activeKey: null });

  const keep = useCallback((data) => {
    now.current.lines = data.lines;
    setPurchase(data);
  }, []);
  const reread = useCallback(async () => {
    const read = await api.get(`/serial-units/purchases/${purchaseId}`).catch(() => null);
    if (read) keep(read.data);
    return Boolean(read);
  }, [purchaseId, keep]);
  const { messages, say, enqueue } = useScanQueue(reread);
  const choose = useCallback((line) => {
    now.current.activeKey = line ? keyOf(line) : null;
    setActiveKey(now.current.activeKey);
  }, []);

  useEffect(() => {
    let current = true;
    api
      .get(`/serial-units/purchases/${purchaseId}`)
      .then(({ data }) => {
        if (!current) return;
        keep(data);
        choose(firstPending(data.lines));
      })
      .catch((err) => current && setError(mensajeError(err, 'No se pudo abrir la compra. Probá de nuevo.')));
    return () => {
      current = false;
    };
  }, [purchaseId, keep, choose]);

  /** In its turn, like a scan: the ones still waiting belong to the product that was chosen when they were read. */
  const pick = useCallback((line) => enqueue(async () => choose(line), 'No se cambió de producto'), [enqueue, choose]);

  const scan = useCallback(
    (raw) => {
      const code = raw.trim();
      if (!code) return;
      enqueue(async () => {
        const { lines, activeKey: key } = now.current;
        const ofCode = lines.filter((line) => same(line.code, code));
        if (ofCode.length > 0) {
          const line = firstPending(ofCode);
          choose(line);
          say({ tone: 'success', title: line.name, text: line.pending > 0 ? 'Ahora pistoleá sus series.' : 'Ya tiene todas sus series.' });
          return;
        }
        const active = lines.find((line) => keyOf(line) === key);
        const { data } = await api.post(`/serial-units/purchases/${purchaseId}`, {
          line: lineIn(active),
          serial: code,
          operador_id: operatorId,
        });
        keep(data.purchase);
        if (data.rejected) {
          say({
            tone: 'danger',
            title: TITLES[data.rejected.code] || 'Esa serie no se puede cargar',
            text: `${data.rejected.serial}: ${data.rejected.reason}. No se cargó.`,
          });
          return;
        }
        const line = data.purchase.lines.find((one) => keyOf(one) === key);
        const loaded = `Serie ${code}. Van ${countOf(line)}.`;
        say({
          tone: data.notice ? 'warning' : 'success',
          title: `Cargada: ${line.name}`,
          text: data.notice ? `${loaded} ${data.notice}. Revisá que sea la de esta caja.` : loaded,
        });
      }, `No se cargó ${code}`, code);
    },
    [enqueue, choose, keep, say, purchaseId, operatorId],
  );

  const takeOut = useCallback(
    (unit) =>
      enqueue(async () => {
        const { data } = await api.delete(`/serial-units/${unit.id}`, { params: { operador_id: operatorId ?? undefined } });
        keep(data);
        say({ tone: 'success', title: 'Serie sacada', text: `${unit.serial} salió del stock. Esa unidad vuelve a faltar.` });
      }, `No se sacó ${unit.serial}`, unit.serial),
    [enqueue, keep, say, operatorId],
  );

  const lines = purchase?.lines || [];
  return { purchase, error, active: lines.find((line) => keyOf(line) === activeKey), pick, messages, scan, takeOut, keyOf };
}
