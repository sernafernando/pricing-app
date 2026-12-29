import { useEffect, useRef, useState } from 'react';

// A change this soon after the previous one is part of the same gesture (ticking several sellers in a row).
export const GESTURE_MS = 1000;
// How long such a gesture must be quiet before the board is asked.
export const QUIET_MS = 400;

/**
 * The board's params once the user stopped changing them. A single change passes at once; while changes come one after
 * another only the last one passes, `QUIET_MS` after it (owner 29/12: each seller ticked asked the board and the
 * ranking again). `value` must keep its identity while it does not change. While `settled !== value` a change waits.
 */
export default function useSettledParams(value) {
  const [settled, setSettled] = useState(value);
  const lastChange = useRef(-Infinity);

  useEffect(() => {
    if (value === settled) return undefined;
    const now = performance.now();
    const alone = now - lastChange.current > GESTURE_MS;
    lastChange.current = now;
    if (alone) {
      setSettled(value);
      return undefined;
    }
    const timer = setTimeout(() => setSettled(value), QUIET_MS);
    return () => clearTimeout(timer);
    // Only a new value is a change: `settled` catching up is not.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);

  return settled;
}
