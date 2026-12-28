import { useCallback, useEffect, useRef, useState } from 'react';
import { mensajeError } from '../components/ventasFueraPdf/formato';
import api from '../services/api';
import { useDebounce } from './useDebounce';

const EMPTY = {
  text: '',
  state: '',
  noShipment: false,
  seller: '',
  range: { desde: '', hasta: '', filtro: null },
  offset: 0,
  pageSize: 50,
};

function paramsOf({ text, state, noShipment, seller, range, offset, pageSize }) {
  const all = {
    q: text.trim(),
    state,
    no_shipment: noShipment,
    seller_id: seller,
    date_from: range.desde,
    date_to: range.hasta,
  };
  const used = Object.fromEntries(Object.entries(all).filter(([, value]) => value));
  return { ...used, limit: pageSize, offset };
}

/** The list of sales with its filters. They live here, in the page, so that going back to the list finds them as they
 * were. It is read while `shown`: each time it is, and when a filter changes. */
export default function useSalesList(shown) {
  const [filters, setFilters] = useState(EMPTY);
  const [answer, setAnswer] = useState({ data: null, error: null });
  const [loading, setLoading] = useState(true);
  const turn = useRef(0);
  const text = useDebounce(filters.text, 300);

  /** Any filter goes back to the first page. */
  const change = useCallback((some) => setFilters((now) => ({ ...now, offset: 0, ...some })), []);
  const clear = useCallback(() => setFilters((now) => ({ ...EMPTY, pageSize: now.pageSize })), []);

  const read = useCallback(async () => {
    turn.current += 1;
    const mine = turn.current;
    setLoading(true);
    try {
      const { data } = await api.get('/ventas-fuera-pedidos', { params: paramsOf({ ...filters, text }) });
      if (mine !== turn.current) return;
      setAnswer({ data, error: null });
      // Sales left this page while it was not on the screen: the last one that exists.
      if (data.pedidos.length === 0 && data.total > 0) {
        setFilters((now) => ({ ...now, offset: Math.floor((data.total - 1) / now.pageSize) * now.pageSize }));
      }
    } catch (err) {
      if (mine === turn.current) {
        setAnswer((before) => ({ ...before, error: mensajeError(err, 'No se pudieron leer las ventas cargadas.') }));
      }
    } finally {
      if (mine === turn.current) setLoading(false);
    }
    // The typed text counts when it rests, not at each key.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text, filters.state, filters.noShipment, filters.seller, filters.range, filters.offset, filters.pageSize]);

  useEffect(() => {
    if (shown) read();
  }, [shown, read]);

  return { ...answer, loading, filters, change, clear, read };
}
