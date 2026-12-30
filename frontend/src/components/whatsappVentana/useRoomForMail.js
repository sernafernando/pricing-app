import { useLayoutEffect, useRef, useSyncExternalStore } from 'react';
import { useMailComposeStore } from '../../store/mailComposeStore';

const BOTH_FIT = '(min-width: 1004px)'; // Mail's 600 px, this one at its narrowest (340), the gap and the margins
const subscribe = (callback) => {
  const query = window.matchMedia(BOTH_FIT);
  query.addEventListener('change', callback);
  return () => query.removeEventListener('change', callback);
};
const bothFit = () => window.matchMedia(BOTH_FIT).matches;

/** Where this window and Mail's do not fit side by side, the one just opened minimizes the other. */
export default function useRoomForMail(minimized, setMinimized) {
  const fits = useSyncExternalStore(subscribe, bothFit, () => true);
  const mailOpen = useMailComposeStore((state) => state.mail !== null && !state.minimized);
  const wasShown = useRef(false);
  useLayoutEffect(() => {
    const first = wasShown.current;
    wasShown.current = !minimized;
    const { mail, minimized: mailMinimized, setMinimized: minimizeMail } = useMailComposeStore.getState();
    if (fits || minimized || !mail || mailMinimized) return;
    if (first) setMinimized(true); // the mail came after, or the screen got smaller
    else minimizeMail(true);
  }, [fits, minimized, mailOpen, setMinimized]);
}
