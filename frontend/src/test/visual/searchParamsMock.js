import { useCallback, useState } from 'react';

/** `useSearchParams` for the page-level visual tests, which mock react-router-dom (a live one pulls a second React
 * graph into browser mode): an in-memory query that starts empty and that the page's writes update. As the router's,
 * the setter takes a function too and does not change on every render: one that did would rerun the page's URL effect
 * against the query before the write, and undo a click. */
export function useSearchParams() {
  const [params, setParams] = useState(() => new URLSearchParams());
  const setSearchParams = useCallback((next) => {
    setParams((prev) => new URLSearchParams(typeof next === 'function' ? next(prev) : next));
  }, []);
  return [params, setSearchParams];
}
