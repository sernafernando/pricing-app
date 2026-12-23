import { useEffect, useRef } from 'react';
import { createLiveReader } from './live';

/** `createLiveReader` for a component: reads with its latest `read`, only once `ready`, and stops when it unmounts. */
export function useLiveReader({ read, gapMs, maxIds, ready }) {
  const readRef = useRef(read);
  const reader = useRef(null);
  useEffect(() => {
    readRef.current = read;
  });
  useEffect(() => {
    const created = createLiveReader({ read: (pending) => readRef.current(pending), gapMs, maxIds });
    reader.current = created;
    return () => created.stop();
  }, [gapMs, maxIds]);
  useEffect(() => {
    reader.current.setReady(ready);
  }, [ready, gapMs, maxIds]);
  return reader;
}
