import { useRef, useState } from 'react';
import { changed, dataIn, draftOf, edited, filled, missingIn, put } from './filledText';
import { openBrace, searchData } from './variables';

/**
 * A text box where variables work: typing "{" offers them, a whole {nombre} (typed or pasted) is replaced in sight, and
 * `rows` is what the panel shows. `vars`: from `useVariables`. `box`: the textarea's ref. `onPanelChange`: the text changed
 * from the panel, not from the box.
 */
export default function useFilledText(vars, box, { initial = '', onPanelChange } = {}) {
  const [draft, setDraft] = useState(() => draftOf(initial));
  const [typed, setTyped] = useState({}); // {key: value} being changed, or only for this message
  const [caret, setCaret] = useState(0);
  const [active, setActive] = useState(0);
  const [closedAt, setClosedAt] = useState(null); // the "{" whose list was closed with Escape
  const [notSaved, setNotSaved] = useState(false);
  const panel = useRef(null);
  const valueOf = ({ key, original }) => typed[key] ?? vars.saved[key] ?? original;

  const show = ({ draft: next, caret: at }, focus = true) => {
    setDraft(next);
    setCaret(at);
    setActive(0);
    requestAnimationFrame(() => {
      if (focus) box.current?.focus();
      box.current?.setSelectionRange(at, at);
    });
  };
  const goToMissing = () => requestAnimationFrame(() => (panel.current?.querySelector('textarea:placeholder-shown') ?? box.current)?.focus());

  const brace = openBrace(draft.text, caret);
  const inValue = brace && draft.slots.some((s) => s.start <= brace.start && s.end > brace.start);
  const options = brace && !inValue && brace.start !== closedAt ? searchData(vars.data, brace.query) : [];

  const pick = (datum) => {
    const end = draft.text[caret] === '}' ? caret + 1 : caret;
    show(put(draft, brace.start, end, `{${datum.name}}`, [datum], valueOf));
    if (!valueOf(datum).trim()) goToMissing();
  };
  const set = (datum, value) => {
    setTyped((t) => ({ ...t, [datum.key]: value }));
    setDraft((d) => changed(d, datum.key, value));
    onPanelChange?.();
  };
  /** Keeps what was changed for the next messages. An empty one is not kept: this message still lacks it. */
  const confirm = async (datum, value = typed[datum.key]) => {
    if (!datum.saves || value === undefined || !value.trim() || value === (vars.saved[datum.key] ?? datum.original)) return;
    setNotSaved(false);
    try {
      await vars.save(datum, value === datum.original ? null : value.trim());
    } catch {
      setNotSaved(true);
    }
  };
  const restore = async (datum) => {
    set(datum, datum.original);
    setNotSaved(false);
    try {
      if (vars.saved[datum.key] !== undefined) await vars.save(datum, null);
    } catch {
      setNotSaved(true);
    }
  };

  return {
    text: draft.text,
    rows: dataIn(draft).map((datum) => {
      const { start, end, filled: has } = draft.slots.find((s) => s.datum.key === datum.key);
      const value = has ? draft.text.slice(start, end) : '';
      return { datum, value, changed: value !== datum.original };
    }),
    missing: missingIn(draft),
    notSaved,
    valueOf,
    panel,
    options,
    active,
    setActive,
    pick,
    set,
    confirm,
    restore,
    goToMissing,
    /** The box's onChange. */
    onChange: (e) => {
      const { value, selectionStart } = e.target;
      const next = filled(edited(draft, value), vars.data, valueOf, { caret: selectionStart });
      if (next.draft.text === value) {
        setDraft(next.draft);
        setCaret(selectionStart);
        setActive(0);
      } else show(next, false);
      if (openBrace(value, selectionStart)?.start !== closedAt) setClosedAt(null);
    },
    onSelect: (e) => setCaret(e.target.selectionStart),
    /** The box's keys while the list is open: true when it took the key. */
    onKeyDown: (e) => {
      if (options.length === 0 || e.nativeEvent.isComposing) return false;
      if (e.key === 'Escape') setClosedAt(brace.start);
      else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') setActive((active + (e.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length);
      else if (e.key === 'Enter' && !e.shiftKey) pick(options[active]);
      else return false;
      e.preventDefault();
      e.stopPropagation();
      return true;
    },
    /** A saved text, with its own `data`, in place of [start, end): what it lacks is asked for. */
    putText: (start, end, body, data) => {
      show(put(draft, start, end, body, data, valueOf, { ask: true }));
      goToMissing();
    },
    clear: () => {
      setDraft(draftOf(''));
      setTyped({});
      setCaret(0);
      setNotSaved(false);
    },
  };
}
