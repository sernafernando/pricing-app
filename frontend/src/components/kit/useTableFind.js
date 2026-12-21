/**
 * buscar-en-tabla: find a text in the WHOLE current list of a table that pages or loads in parts (the browser's Ctrl+F
 * only sees the rows in the DOM). It never filters: the page's endpoint answers where the matches sit in the list
 * (`{ total, matches: [{ index, key }] }`, same filters / sort / permissions as the list), and the page goes there
 * (`useFindNavigation`) and marks the row (`markedKey` of TableShell / BoardTable).
 *
 * - Enter asks for the text (a new text, or the same one after the list changed: `resetKey`), else goes to the next
 *   match; Shift+Enter to the previous one; both wrap around. Esc closes and drops the mark.
 * - Ctrl+F (Cmd+F) opens it focused; a second Ctrl+F inside it, or one while a dialog is open, is left to the browser.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

// The pages' open dialogs (Tesla modals, the shortcuts help, a phone sheet).
const DIALOG = '.modal-overlay-tesla, .modal-overlay, .shortcuts-modal-overlay, [aria-modal="true"]';
const IDLE = { status: 'idle', text: null, resetKey: null, total: 0, matches: [], position: 0, visit: 0 };

/**
 * @param {object} options
 * @param {(text: string) => Promise<{total: number, matches: Array<{index: number, key: string}>}>} options.fetchMatches
 * @param {string} options.resetKey Identity of the current list (its filters and sort): a change forgets the matches.
 * @param {boolean} [options.enabled=true] Off: Ctrl+F is not captured -- a view without the find, or a page whose
 *   Ctrl+F already means something else (the bar still opens from its button).
 */
export function useTableFind({ fetchMatches, resetKey, enabled = true }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [result, setResult] = useState(IDLE);
  // Each open (the button, Ctrl+F) asks TableFind to focus and select its box, even when it is already open.
  const [focusTick, setFocusTick] = useState(0);
  const inputRef = useRef(null);
  const requestRef = useRef(0);

  // Another list (filters, sort, page size): the positions no longer hold. Reset during render, no stale frame.
  if (result.status !== 'idle' && result.resetKey !== resetKey) setResult(IDLE);

  const openFind = useCallback(() => {
    setOpen(true);
    setFocusTick((tick) => tick + 1);
  }, []);

  const close = useCallback(() => {
    requestRef.current += 1;
    setOpen(false);
    setResult(IDLE);
  }, []);

  const move = (step) =>
    setResult((current) => {
      const count = current.matches.length;
      if (count === 0) return current;
      // `visit` counts every landing, so a single match is gone back to after the user paged away by hand.
      return { ...current, position: (current.position + step + count) % count, visit: current.visit + 1 };
    });

  const submit = async (backwards = false) => {
    const wanted = text.trim();
    if (!wanted) return;
    if (result.status === 'done' && result.text === wanted && result.resetKey === resetKey) {
      move(backwards ? -1 : 1);
      return;
    }
    const request = ++requestRef.current;
    setResult({ ...IDLE, status: 'loading', text: wanted, resetKey });
    try {
      const data = await fetchMatches(wanted);
      if (request !== requestRef.current) return;
      setResult({ ...IDLE, status: 'done', text: wanted, resetKey, total: data?.total ?? 0, matches: data?.matches ?? [] });
    } catch {
      if (request !== requestRef.current) return;
      setResult({ ...IDLE, status: 'error', text: wanted, resetKey });
    }
  };

  useEffect(() => {
    if (!enabled) return undefined;
    const onKey = (event) => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey || event.key.toLowerCase() !== 'f') return;
      if (open && document.activeElement === inputRef.current) return; // the second Ctrl+F: the browser's own
      // A dialog over the page owns the keyboard: the find never opens behind it.
      if (document.querySelector(DIALOG)) return;
      event.preventDefault();
      openFind();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [enabled, open, openFind]);

  const match = result.status === 'done' ? result.matches[result.position] ?? null : null;
  // A new object per landing (`visit`): Enter on the same match still takes the page back to it.
  const marked = useMemo(() => (match ? { ...match, visit: result.visit } : null), [match, result.visit]);
  return {
    open,
    // Whether Ctrl+F opens it here: the bar names the shortcut only then.
    ctrlF: enabled,
    openFind,
    close,
    text,
    setText,
    inputRef,
    focusTick,
    status: result.status,
    total: result.total,
    listed: result.matches.length,
    position: result.position,
    marked,
    submit,
    next: () => move(1),
    prev: () => move(-1),
  };
}

/**
 * Takes the page to the match the find marks: a paged list to the page that holds `marked.index` (`offset`,
 * `pageSize`, `setOffset`); a list loaded in parts ("Todos") asks its next part (`loadMore`) while the match is past
 * the `loaded` rows -- once per part, as the rows arrive.
 */
export function useFindNavigation({ marked, offset, pageSize, setOffset, loaded, loadMore }) {
  const index = marked?.index ?? -1;
  const visit = marked?.visit;
  useEffect(() => {
    if (index < 0) return;
    if (loadMore) {
      if (index >= loaded) loadMore();
      return;
    }
    if (!setOffset || !pageSize) return;
    const start = Math.floor(index / pageSize) * pageSize;
    if (start !== offset) setOffset(start);
    // Only when the find lands on a match (again, too) or more rows arrive, never when the user pages away by hand.
  }, [index, visit, loaded]); // eslint-disable-line react-hooks/exhaustive-deps
}
