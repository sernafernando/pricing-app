import { useEffect, useRef, useState } from 'react';

const MAX_WAIT_MS = 6 * 60 * 60 * 1000; // looked at again: a timer cannot wait a month, nor count while the PC sleeps
const SLACK_MS = 1500; // an end is stored as the last second of its day

/** Calls `onEnd` once just after each of these loan ends (ISO, null = without one) passes, the first one first. */
export function useLoanEnd(ends, onEnd) {
  const latest = useRef(onEnd);
  useEffect(() => {
    latest.current = onEnd;
  });
  // Told already, up to here. The next one is not compared with the clock: a render just as it passes would drop it.
  const [told, setTold] = useState(0);
  const next = Math.min(...ends.filter(Boolean).map((end) => Date.parse(end)).filter((end) => end > told), Infinity);
  useEffect(() => {
    if (next === Infinity) return undefined;
    let timer;
    const wait = () => {
      clearTimeout(timer);
      const left = next + SLACK_MS - Date.now();
      if (left > 0) {
        timer = setTimeout(wait, Math.min(left, MAX_WAIT_MS));
        return;
      }
      setTold(next);
      latest.current();
    };
    timer = setTimeout(wait, 0);
    const onReturn = () => !document.hidden && wait();
    document.addEventListener('visibilitychange', onReturn);
    return () => {
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', onReturn);
    };
  }, [next]);
}
