import { useCallback, useEffect, useRef, useState } from 'react';
import { useSSEChannel } from '../../hooks/useSSEChannel';
import api from '../../services/api';
import { CHANNEL } from '../documentMessages/useDocumentMessages';
import { mensajeError } from '../ventasFueraPdf/formato';
import { ISSUED, SENDING } from './invoiceState';

const POLL_MS = 3_000;
// ARCA is asked again after minutes, up to an hour: there is no point in asking every 3 seconds.
const SLOW_POLL_MS = 30_000;

const signature = ({ documentos }) => documentos.map(({ id, estado }) => `${id}:${estado}`).join();

function pollEvery(data) {
  const sending = data?.documentos.filter(({ estado }) => estado === SENDING) ?? [];
  if (sending.some((d) => !d.sin_respuesta && !d.necesita_persona)) return POLL_MS;
  const waiting = sending.length > 0 || data?.documentos.some((d) => d.estado === ISSUED && !d.tiene_pdf);
  return waiting ? SLOW_POLL_MS : null;
}

/**
 * The invoices of a sale, read again while one is on its way. `version`: the sale on the screen (`actualizado_el`).
 * `onChange` is called when a document changed its state, or when the sale on the screen looks like a draft
 * (`editable`) and is not one any more: the sale has to be read again. `waitingForOdoo`: something of it is not in Odoo;
 * when that changes, so does why it cannot be invoiced.
 */
export function useSaleInvoices(saleId, { version, editable, waitingForOdoo, onChange }) {
  const url = `/ventas-fuera-pedidos/${saleId}`;
  const [state, setState] = useState({ data: null, version: null, error: null });
  const turn = useRef(0);
  const known = useRef(null);
  const latest = useRef({ version, editable, onChange });

  useEffect(() => {
    latest.current = { version, editable, onChange };
  });
  useEffect(
    () => () => {
      turn.current += 1; // what arrives after leaving is of another sale
    },
    [],
  );

  const show = useCallback((data, ofVersion) => {
    const now = signature(data);
    const changed = known.current === null ? latest.current.editable && data.sale_state !== 'borrador' : known.current !== now;
    known.current = now;
    setState({ data, version: ofVersion, error: null });
    if (changed) latest.current.onChange();
  }, []);

  const refresh = useCallback(async () => {
    turn.current += 1;
    const mine = turn.current;
    const ofVersion = latest.current.version;
    try {
      const { data } = await api.get(`${url}/documentos`);
      if (mine === turn.current) show(data, ofVersion);
    } catch (err) {
      if (mine !== turn.current) return;
      setState((previous) => ({ ...previous, error: mensajeError(err, 'No se pudo leer la factura.') }));
    }
  }, [url, show]);

  useEffect(() => {
    refresh();
  }, [refresh, version, waitingForOdoo]);

  // Also after an error: `state` is a new one each time.
  useEffect(() => {
    const wait = pollEvery(state.data);
    if (wait === null) return undefined;
    const timer = setTimeout(refresh, wait);
    return () => clearTimeout(timer);
  }, [state, refresh]);

  // Each step of an invoice is a line of the sale's history: somebody else's arrive here too.
  useSSEChannel(
    CHANNEL,
    (event) => {
      if (event?.data?.document_kind === 'sales_order' && event.data.document_id === saleId) refresh();
    },
    { onOpen: refresh },
  );

  /** Asks for something, and returns what went wrong or null. The server answers at once: ARCA comes later. */
  const send = async (path, body, fallback) => {
    const before = known.current;
    turn.current += 1; // a reading on its way is older than this answer
    const mine = turn.current;
    try {
      const { data } = await api.post(`${url}${path}`, body);
      if (mine === turn.current) show(data, latest.current.version);
      else await refresh();
      return null;
    } catch (err) {
      await refresh();
      const status = err?.response?.status;
      // No answer, or one of the proxy: it was lost, not the order, when the document is there.
      if (!(status < 500) && known.current !== before) return null;
      if (status === 409) latest.current.onChange();
      return mensajeError(err, fallback);
    }
  };

  return {
    data: state.data,
    error: state.error,
    // What was read is of the sale on the screen, not of the one before saving it.
    upToDate: state.data !== null && state.version === version,
    refresh,
    issue: (total) =>
      send('/facturar', { actualizado_el: version, total }, 'No se pudo pedir la factura. Probá de nuevo: no se emite dos veces.'),
    credit: (documentId, motivo) =>
      send(`/documentos/${documentId}/acreditar`, { motivo }, 'No se pudo pedir la nota de crédito. Probá de nuevo: no se emite dos veces.'),
    askAgain: (documentId) => send(`/documentos/${documentId}/preguntar`, undefined, 'No se pudo preguntar de nuevo. Probá otra vez.'),
    /** Also says whether it was issued after all: then it is not closed. */
    close: async (documentId, nota) => {
      const wrong = await send(`/documentos/${documentId}/cerrar`, { nota }, 'No sabemos si se cerró. Fijate cómo quedó antes de probar de nuevo.');
      return { wrong, issued: !wrong && known.current.split(',').includes(`${documentId}:${ISSUED}`) };
    },
    reopen: async () => {
      try {
        await api.post(`${url}/abrir`);
        return null;
      } catch (err) {
        return mensajeError(err, 'No se pudo abrir la venta para corregirla. Probá de nuevo.');
      } finally {
        latest.current.onChange();
      }
    },
    readPdf: async (documentId) => (await api.get(`${url}/documentos/${documentId}/pdf`, { responseType: 'blob' })).data,
  };
}
