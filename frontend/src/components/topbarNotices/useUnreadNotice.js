import { useEffect, useRef, useState } from 'react';
import { useSSEChannel } from '../../hooks/useSSEChannel';
import { useLiveReader } from '../whatsappBandeja/useLiveReader';

const GAP_MS = 2000; // a burst of events asks at most this often

/**
 * The unread of one inbox for the top bar, live: asked when the bar mounts, on every event of `channel` that `counts`,
 * and when the stream opens again (events published meanwhile are lost). No timer of its own.
 *
 * `load()` answers the notice, its `items` newest first, each with its `at` and `ours` (our own message: no arrival), or null when the user has no such inbox.
 * `arrivals` grows when something newer than everything seen so far comes in: the icon moves once for each.
 */
export function useUnreadNotice({ channel, load, counts = () => true, enabled }) {
  const [state, setState] = useState({ notice: null, arrivals: 0 });
  const newest = useRef(null);

  const read = async () => {
    let notice;
    try {
      notice = await load();
    } catch (error) {
      const status = error?.response?.status;
      if (status !== 401 && status !== 403) throw error; // the reader tries again; the last number stays
      notice = null;
    }
    const at = Date.parse(notice?.items.find((item) => !item.ours)?.at) || 0; // our own answer is no arrival
    const arrived = newest.current !== null && at > newest.current;
    newest.current = Math.max(newest.current ?? 0, at);
    setState((prev) => ({ notice, arrivals: prev.arrivals + (arrived ? 1 : 0) }));
  };

  const reader = useLiveReader({ read, gapMs: GAP_MS, ready: enabled });
  useEffect(() => {
    if (enabled) reader.current.resync();
  }, [enabled, reader]);
  useSSEChannel(channel, ({ data }) => counts(data) && reader.current.changed([0]), {
    enabled,
    onOpen: () => reader.current.resync(),
  });

  return enabled ? state : { notice: null, arrivals: 0 };
}
