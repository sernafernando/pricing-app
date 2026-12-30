import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../../services/api';

/** The sources of a customer's history, in the order of the filter. */
export const SOURCES = {
  fuera: 'Por fuera',
  ml: 'Mercado Libre',
  tn: 'Tienda Nube',
  orders: 'Pedidos',
  guarantees: 'Garantías',
};
/** Each row's label. */
export const ROW_LABELS = { ...SOURCES, orders: 'Pedido', guarantees: 'Garantía' };

/**
 * The sources of the chat's customer this user may see (`GET /whatsapp/chats/{id}/history`): `null` while they load,
 * then `{ generic, sources }`, or `{ error: true }`. Nothing is asked for a chat without a customer.
 */
export function useHistorySources(chatId, custId) {
  const [answer, setAnswer] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const key = custId ? `${chatId}:${custId}` : null;
  useEffect(() => {
    if (!key) return undefined;
    let current = true;
    setAnswer(null);
    api
      .get(`/whatsapp/chats/${chatId}/history`)
      .then(({ data }) => current && setAnswer({ key, generic: data?.generic === true, sources: data?.sources ?? [] }))
      .catch(() => current && setAnswer({ key, error: true, sources: [] }));
    return () => {
      current = false;
    };
  }, [key, chatId, attempt]);
  // Never the previous customer's, not even for one paint.
  return { history: key && answer?.key === key ? answer : null, retry: () => setAttempt((n) => n + 1) };
}

/**
 * Each source on its own, so a slow or failed one never holds the others: `{ [source]: { rows, count, total,
 * purchases, last_purchase, loading, error } }`. `load(source)` reads its next page, or again the one that failed.
 */
export function useHistoryPages(chatId, sources, { recent, limit }) {
  const [pages, setPages] = useState({});
  const latest = useRef(pages);
  latest.current = pages;
  const alive = useRef(true);
  const load = useCallback(
    (source) => {
      const offset = latest.current[source]?.read ?? 0;
      setPages((all) => ({ ...all, [source]: { rows: [], ...all[source], loading: true, error: false } }));
      api
        .get(`/whatsapp/chats/${chatId}/history/${source}`, { params: { recent, limit, offset } })
        .then(({ data }) => {
          if (!alive.current) return;
          setPages((all) => {
            const before = all[source]?.rows ?? [];
            const known = new Set(before.map((r) => r.key));
            // An operation that arrived meanwhile moves the pages: a repeated row is shown once.
            const rows = [...before, ...data.rows.filter((r) => !known.has(r.key)).map((r) => ({ ...r, source }))];
            return { ...all, [source]: { ...data, rows, read: offset + data.rows.length, loading: false, error: false } };
          });
        })
        .catch(() => {
          if (alive.current) setPages((all) => ({ ...all, [source]: { ...all[source], loading: false, error: true } }));
        });
    },
    [chatId, recent, limit],
  );
  const wanted = sources.join();
  useEffect(() => {
    alive.current = true;
    wanted.split(',').filter(Boolean).forEach(load);
    return () => {
      alive.current = false;
    };
  }, [wanted, load]);
  return { pages, load };
}

const byDay = (a, b) => (b.day ?? '').localeCompare(a.day ?? '');
export const hasMore = (page) => Boolean(page) && page.read < page.count;

/**
 * The rows of `sources` together, newest first. While a source has more pages, only the days it already covers are
 * shown: an older row of another one would leave a gap in the middle. `next` are the sources to read for more.
 * What may not be the customer's goes apart, in `doubtful`: each source gives those after all its certain ones, so a
 * page that ends in one holds nothing back.
 */
export function merge(pages, sources) {
  const read = sources.map((s) => ({ source: s, page: pages[s] })).filter(({ page }) => page);
  const rows = read.flatMap(({ page }) => page.rows);
  const open = read.filter(({ page }) => hasMore(page)).map(({ source, page }) => {
    const last = page.rows.at(-1);
    return { source, day: last?.doubt ? '' : (last?.day ?? '') };
  });
  const from = open.reduce((day, o) => (o.day > day ? o.day : day), '');
  return {
    rows: rows.filter((r) => !r.doubt && (r.day ?? '') >= from).sort(byDay),
    doubtful: rows.filter((r) => r.doubt).sort(byDay),
    next: open.filter((o) => o.day === from).map((o) => o.source),
  };
}
