import { useEffect } from 'react';
import { useMailUnreadStore } from '../store/mailUnreadStore';
import { useResync } from './useResync';
import { useSSEChannel } from './useSSEChannel';

/**
 * useMailUnread - the user's unread mail, live, from anywhere in the app. However many components use it, they share one
 * request and the app's live channel, so every number is always the same.
 *
 * @param {Object} [options]
 * @param {boolean} [options.enabled=true] - false without `mail.ver`: it asks nothing
 * @returns {{carpetas: Array, recibidos: Function, anticipar: Function, pedir: Function}}
 *   `recibidos(buzonId?)`: unread in the INBOX of one mailbox, or of all of them; undefined until it loads.
 *   `carpetas`: every folder with its `no_leidos`; empty for a user with no mailbox.
 *   `anticipar(filas, accion)`: change the counts before the server answers (see mailUnreadStore).
 *   `pedir()`: ask the server again.
 */
export function useMailUnread({ enabled = true } = {}) {
  const carpetas = useMailUnreadStore((s) => s.carpetas);
  const { pedir, anticipar, usar } = useMailUnreadStore.getState();

  useEffect(() => {
    if (!enabled) return undefined;
    const soltar = usar();
    pedir();
    return soltar;
  }, [enabled, pedir, usar]);
  const ponerseAlDia = useResync(() => enabled && pedir());
  useSSEChannel('mail:nuevo', pedir, { enabled, onOpen: ponerseAlDia });

  const recibidos = (buzonId) =>
    carpetas
      ?.filter((c) => c.nombre === 'INBOX' && (!buzonId || c.buzon_id === Number(buzonId)))
      .reduce((t, c) => t + Math.max(0, c.no_leidos), 0);

  return { carpetas: carpetas || [], recibidos, anticipar, pedir };
}
