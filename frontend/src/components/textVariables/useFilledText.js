import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { extractFields } from '../mail/knownFields';
import { changed, dataIn, draftOf, edited, filled, missingIn, ownText, put, refilled } from './filledText';
import { activeOption, openBrace, searchData } from './variables';

/** The panel's first one without a value, else the text. */
const firstMissing = (panel, box) => panel?.querySelector('textarea:placeholder-shown') ?? box;

/**
 * A text box where variables work: typing "{" offers them, a whole {nombre} (typed or pasted) is replaced in sight, and
 * `rows` is what the panel shows. `vars`: from `useVariables`. `box`: the textarea's ref. `onPanelChange`: the text changed
 * from the panel, or with what was read late, not from the box. `paused`: it is being sent, and doesn't change.
 * `held`: `{draft, setDraft, typed, setTyped}` of who keeps them after the box goes away; without it they go with it.
 */
export default function useFilledText(vars, box, { initial = '', onPanelChange, paused = false, held = null } = {}) {
  const [ownDraft, setOwnDraft] = useState(() => draftOf(initial));
  const [ownTyped, setOwnTyped] = useState({});
  // `typed`: {key: value} being changed, or only for this message
  const { draft, setDraft, typed, setTyped } = held ?? { draft: ownDraft, setDraft: setOwnDraft, typed: ownTyped, setTyped: setOwnTyped };
  const [caret, setCaret] = useState(0);
  const [active, setActive] = useState(0);
  const [closedAt, setClosedAt] = useState(null); // the "{" whose list was closed with Escape
  const [notSaved, setNotSaved] = useState(false);
  const [place, setPlace] = useState(null); // where the cursor goes after changing the text: {at, focus, missing}
  const panel = useRef(null);
  const listId = useId();
  const saving = useRef({ last: Promise.resolve(), asked: {} }); // one at a time; asked: {key: value} not answered yet
  const valueOf = ({ key, original }) => typed[key] ?? vars.saved[key] ?? original;

  const goToMissing = () => firstMissing(panel.current, box.current)?.focus();
  // With the text and not a frame later: a key typed in between would move the cursor.
  useLayoutEffect(() => {
    if (!place) return;
    if (place.focus) box.current?.focus();
    box.current?.setSelectionRange(place.at, place.at);
    if (place.missing) firstMissing(panel.current, box.current)?.focus();
  }, [place, box]);
  const show = ({ draft: next, caret: at }, { focus = true, missing = false } = {}) => {
    setDraft(next);
    setCaret(at);
    setActive(0);
    setPlace({ at, focus, missing });
  };

  // What is read late, or again, takes its place in what is already written.
  const known = JSON.stringify([vars.data.map((d) => [d.key, d.name, d.original]), vars.saved]);
  useEffect(() => {
    if (paused) return;
    const values = refilled(draft, vars.data, valueOf, caret);
    const next = draft.text === initial ? values : filled(values.draft, vars.data, valueOf, values);
    if (next.draft === draft) return;
    if (next.draft.text === draft.text) setDraft(next.draft);
    else {
      show(next, { focus: false });
      onPanelChange?.();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when what is known changes
  }, [known, paused]);

  // What could go out wrong because it was not read (yet): braces that may be a variable, a value somebody corrected.
  const { read } = vars;
  const own = ownText(draft);
  const doubts = dataIn(draft).filter((d) => d.saves && typed[d.key] === undefined && read[d.key === 'mi_nombre' ? 'variables' : 'values'] !== true);
  const unsure = {
    fields: read.variables === true ? [] : extractFields(own),
    braces: read.variables === false && own.includes('{'),
    values: doubts.map((d) => d.name),
    failed: (read.variables === false && (own.includes('{') || doubts.some((d) => d.key === 'mi_nombre'))) || (read.values === false && doubts.some((d) => d.key !== 'mi_nombre')),
  };

  const brace = openBrace(draft.text, caret);
  const inValue = brace && draft.slots.some((s) => s.start <= brace.start && s.end > brace.start);
  const options = brace && !inValue && brace.start !== closedAt ? searchData(vars.data, brace.query) : [];

  const pick = (datum) => {
    const end = draft.text[caret] === '}' ? caret + 1 : caret;
    show(put(draft, brace.start, end, `{${datum.name}}`, [datum], valueOf), { missing: !valueOf(datum).trim() });
  };
  const set = (datum, value) => {
    setTyped((t) => ({ ...t, [datum.key]: value }));
    setDraft((d) => changed(d, datum.key, value));
    onPanelChange?.();
  };
  /** `value` null: the original. In order: going back at once must not be overtaken by the change it undoes. */
  const keep = async (datum, value) => {
    const { asked, last } = saving.current;
    const { key } = datum;
    if (value === (key in asked ? asked[key] : (vars.saved[key] ?? null))) return;
    asked[key] = value;
    setNotSaved(false);
    const turn = last.then(() => vars.save(datum, value));
    saving.current.last = turn.catch(() => {});
    try {
      await turn;
    } catch {
      setNotSaved(true);
    } finally {
      if (asked[key] === value) delete asked[key];
    }
  };
  /** Keeps what was changed for the next messages. An empty one is not kept: this message still lacks it. */
  const confirm = (datum, value = typed[datum.key]) => {
    if (datum.saves && value?.trim()) keep(datum, value === datum.original ? null : value.trim());
  };
  const restore = (datum) => {
    set(datum, datum.original);
    keep(datum, null);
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
    unsure,
    /** Something in the text may be wrong for not having been read: it is not sent without asking. */
    isUnsure: unsure.fields.length + unsure.values.length > 0,
    readAgain: vars.reload,
    valueOf,
    panel,
    listId,
    options,
    active,
    activeOption: activeOption(listId, options[active]?.key),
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
      } else show(next, { focus: false });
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
      show(put(draft, start, end, body, data, valueOf, { ask: true }), { missing: true });
    },
    clear: () => {
      setDraft(draftOf(''));
      setTyped({});
      setCaret(0);
      setNotSaved(false);
    },
  };
}
