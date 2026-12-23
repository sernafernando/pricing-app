import { useCallback, useEffect, useRef } from 'react';

const JUNTAR_MS = 100; // a tab coming back is visible AND reconnects: one call for both

/**
 * useResync - calls `callback` when live events may have been missed: the tab is visible again (SSEContext closes the
 * channel while it is hidden) or the network is back. Returns the same joined call: pass it as `onOpen` to
 * `useSSEChannel` (the stream reopened), or use it for live events that come in bursts.
 */
export function useResync(callback) {
  const callbackRef = useRef(callback);
  useEffect(() => {
    callbackRef.current = callback;
  }, [callback]);

  const timer = useRef(null);
  const avisar = useCallback(() => {
    if (document.hidden) return;
    // The first signal sets the time: a run of live events never puts it off.
    timer.current ??= setTimeout(() => {
      timer.current = null;
      callbackRef.current();
    }, JUNTAR_MS);
  }, []);

  useEffect(() => {
    document.addEventListener('visibilitychange', avisar);
    window.addEventListener('online', avisar);
    return () => {
      clearTimeout(timer.current);
      timer.current = null;
      document.removeEventListener('visibilitychange', avisar);
      window.removeEventListener('online', avisar);
    };
  }, [avisar]);

  return avisar;
}
