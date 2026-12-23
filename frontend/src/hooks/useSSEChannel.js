import { useEffect, useRef } from 'react';
import { useSSE } from '../contexts/SSEContext';

/**
 * useSSEChannel - subscribe to an SSE channel with automatic cleanup.
 *
 * @param {string} channel - Channel name (e.g., 'etiquetas:changed')
 * @param {Function} callback - Called when an event arrives on this channel.
 *   Receives the parsed event data: { channel, data, timestamp }
 * @param {Object} [options]
 * @param {boolean} [options.enabled=true] - Set to false to skip subscription
 * @param {Function} [options.onOpen] - Called each time the stream opens (first connection and every reconnection):
 *   events published while it was down are lost, so this is where to ask for what was missed.
 *   While the stream cannot open it is called about once a minute, as a slow fallback.
 *
 * Usage:
 *   useSSEChannel('etiquetas:changed', () => {
 *     cargarDatos(); // silent reload, no loading spinner
 *   });
 *
 *   useSSEChannel('notificaciones:updated', fetchNotificaciones);
 */
export function useSSEChannel(channel, callback, options = {}) {
  const { enabled = true, onOpen } = options;
  const { subscribe, subscribeOpen } = useSSE();
  const callbackRef = useRef(callback);
  const onOpenRef = useRef(onOpen);

  // Keep callback ref fresh without re-subscribing
  useEffect(() => {
    callbackRef.current = callback;
    onOpenRef.current = onOpen;
  }, [callback, onOpen]);

  useEffect(() => {
    if (!enabled || !channel) return;

    const unsubscribe = subscribe(channel, (event) => {
      callbackRef.current(event);
    });

    return unsubscribe;
  }, [channel, enabled, subscribe]);

  const listensOpen = Boolean(onOpen);
  useEffect(() => {
    if (!enabled || !channel || !listensOpen) return;
    return subscribeOpen(() => onOpenRef.current?.());
  }, [channel, enabled, listensOpen, subscribeOpen]);
}
