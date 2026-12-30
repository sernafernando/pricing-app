import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { extractFields } from '../mail/knownFields';
import { changed, changedPart, dataIn, draftOf, edited, filled, missingIn, ownText, plainFilled, put, refilled } from './filledText';
import useBraceList from './useBraceList';
import useValues from './useValues';
import { openBrace } from './variables';

/** The panel's first one without a value, else the text. */
const firstMissing = (panel, box) => panel?.querySelector('textarea:placeholder-shown') ?? box;

/**
 * A text box where variables work: typing "{" offers them, a whole {nombre} (typed or pasted) is replaced in sight, and
 * `rows` is what the panel shows. `vars`: from `useVariables`. `box`: the textarea's ref. `onPanelChange`: the text changed
 * from the panel, or with what was read late, not from the box. `paused`: it is being sent, and doesn't change.
 * `values`: when the message has more boxes (`useValues`). `onlyWritten`: the text was not all written here (a mail's
 * reply), so only what the person writes is replaced. `ask`: the {data} nobody has is asked for from the start.
 * `reopened`: in what it starts with, only the variables are asked for (a reopened reply: the customer's braces stay).
 * `held`: `{draft, setDraft, typed, setTyped}` of who keeps them after the box goes away; without it they go with it.
 */
export default function useFilledText(vars, box, { initial = '', onPanelChange, paused = false, values: shared, onlyWritten = false, ask = false, reopened = false, held = null } = {}) {
  const unread = onlyWritten && vars.read.variables !== true;
  const [ownDraft, setOwnDraft] = useState(() => {
    const start = draftOf(initial);
    if (reopened) return filled(start, vars.data, () => '', { unread, reopened: true }).draft;
    return ask ? filled(start, [], () => '', { ask }).draft : start;
  });
  const { draft, setDraft } = held ?? { draft: ownDraft, setDraft: setOwnDraft };
  const own = useValues(vars, held);
  const values = shared ?? own;
  const { typed, valueOf } = values;
  const [caret, setCaret] = useState(0);
  const [place, setPlace] = useState(null); // where the cursor goes after changing the text: {at, focus, missing}
  const panel = useRef(null);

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
    setPlace({ at, focus, missing });
  };

  // What is read late, or again, takes its place in what is already written.
  const known = JSON.stringify([vars.data.map((d) => [d.key, d.name, d.original]), vars.saved, typed, unread]);
  useEffect(() => {
    if (paused) return;
    const now = refilled(draft, vars.data, valueOf, caret, { ask, unread });
    const next = onlyWritten || draft.text === initial ? now : filled(now.draft, vars.data, valueOf, now);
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
  const written = ownText(draft);
  const doubts = dataIn(draft).filter(values.isDoubtful);
  const unsure = {
    fields: read.variables === true ? [] : extractFields(written),
    braces: read.variables === false && written.includes('{'),
    values: doubts.map((d) => d.name),
    failed: (read.variables === false && (written.includes('{') || doubts.some((d) => d.key === 'mi_nombre'))) || (read.values === false && doubts.some((d) => d.key !== 'mi_nombre')),
  };

  const brace = openBrace(draft.text, caret);
  const inValue = brace && draft.slots.some((s) => s.start <= brace.start && s.end > brace.start);
  const list = useBraceList(inValue ? null : brace, vars.data, (datum) => {
    const end = draft.text[caret] === '}' ? caret + 1 : caret;
    show(put(draft, brace.start, end, `{${datum.name}}`, [datum], valueOf), { missing: !valueOf(datum).trim() });
  });
  const set = (datum, value) => {
    values.set(datum, value);
    setDraft((d) => changed(d, datum.key, value));
    onPanelChange?.();
  };
  const restore = (datum) => {
    set(datum, datum.original);
    values.forget(datum);
  };

  return {
    ...list,
    text: draft.text,
    slots: draft.slots,
    rows: dataIn(draft).map((datum) => {
      const { start, end, filled: has } = draft.slots.find((s) => s.datum.key === datum.key);
      const value = has ? draft.text.slice(start, end) : '';
      return { datum, value, changed: value !== datum.original };
    }),
    missing: missingIn(draft),
    notSaved: values.notSaved,
    unsure,
    /** Something in the text may be wrong for not having been read: it is not sent without asking. */
    isUnsure: unsure.fields.length + unsure.values.length > 0,
    readAgain: vars.reload,
    valueOf,
    panel,
    set,
    confirm: values.confirm,
    restore,
    goToMissing,
    /** The box's onChange. */
    onChange: (e) => {
      const { value, selectionStart } = e.target;
      const [head, tail] = changedPart(draft.text, value);
      const options = onlyWritten ? { ask, unread, within: [head, value.length - tail] } : {};
      const next = filled(edited(draft, value), vars.data, valueOf, { caret: selectionStart, ...options });
      if (next.draft.text === value) {
        setDraft(next.draft);
        setCaret(selectionStart);
      } else show(next, { focus: false });
    },
    onSelect: (e) => setCaret(e.target.selectionStart),
    /** A saved text, with its own `data`, in place of [start, end): what it lacks is asked for. */
    putText: (start, end, body, data, options = { missing: true }) => {
      show(put(draft, start, end, body, data, valueOf, { ask: true }), options);
    },
    /** What is filled in stays, as text. */
    leaveFilled: () => setDraft(plainFilled),
    clear: () => {
      setDraft(draftOf(''));
      setCaret(0);
      values.clear();
    },
  };
}
