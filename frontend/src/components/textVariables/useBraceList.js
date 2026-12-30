import { useId, useState } from 'react';
import { activeOption, searchData } from './variables';

/**
 * The list "{" opens over a text box that keeps the focus. `brace`: the "{" being typed ({start, query}), or null.
 * `onPick(datum)`: it goes in its place.
 */
export default function useBraceList(brace, data, onPick) {
  const [active, setActive] = useState(0);
  const [closedAt, setClosedAt] = useState(null); // the "{" whose list was closed with Escape
  const [last, setLast] = useState(null);
  const listId = useId();
  const now = brace && `${brace.start} ${brace.query}`;
  if (now !== last) {
    setLast(now);
    setActive(0);
    if (brace?.start !== closedAt) setClosedAt(null);
  }
  const options = brace && brace.start !== closedAt ? searchData(data, brace.query) : [];
  return {
    listId,
    options,
    active,
    activeOption: activeOption(listId, options[active]?.key),
    setActive,
    pick: onPick,
    /** The box's keys while the list is open, from React or from the browser: true when it took the key. */
    onKeyDown: (e) => {
      if (options.length === 0 || (e.nativeEvent ?? e).isComposing) return false;
      if (e.key === 'Escape') setClosedAt(brace.start);
      else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') setActive((active + (e.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length);
      else if (e.key === 'Enter' && !e.shiftKey) onPick(options[active]);
      else return false;
      e.preventDefault();
      e.stopPropagation();
      return true;
    },
  };
}
