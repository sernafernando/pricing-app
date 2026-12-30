import { useRef, useState } from 'react';

// Whoever the text is for, these are the same: the rest typed for somebody never goes to another.
const forAnybody = (key) => key.startsWith('ask:') || ['mi_nombre', 'mi_mail', 'fecha'].includes(key);
const only = (typed, keep) => Object.fromEntries(Object.entries(typed).filter(([key]) => keep(key)));

/**
 * The values of the variables of what is being written: the ones changed in the panel, on top of the kept ones. `vars`:
 * from `useVariables`. One for all the boxes of a message (a mail's subject and text). `held`: `{typed, setTyped}` of who
 * keeps them after the box goes away.
 */
export default function useValues(vars, held = null) {
  const [ownTyped, setOwnTyped] = useState({});
  // `typed`: {key: value} being changed, or only for this message
  const { typed, setTyped } = held ?? { typed: ownTyped, setTyped: setOwnTyped };
  const [notSaved, setNotSaved] = useState(false);
  const [place, setPlace] = useState(vars.place);
  if (place !== vars.place) {
    setPlace(vars.place);
    if (place) setTyped((t) => only(t, forAnybody));
  }
  const saving = useRef({ last: Promise.resolve(), asked: {} }); // one at a time; asked: {key: value} not answered yet
  const valueOf = ({ key, original }) => typed[key] ?? vars.saved[key] ?? original;

  /** `value` null: the original. In order: going back at once must not be overtaken by the change it undoes. */
  const keep = async (datum, value) => {
    const { asked, last } = saving.current;
    const key = `${vars.place} ${datum.key}`;
    if (!vars.canSave(datum) || value === (key in asked ? asked[key] : (vars.saved[datum.key] ?? null))) return;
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

  return {
    typed,
    valueOf,
    notSaved,
    set: (datum, value) => setTyped((t) => ({ ...t, [datum.key]: value })),
    /** Keeps what was changed for the next messages. An empty one is not kept: this message still lacks it. */
    confirm: (datum, value = typed[datum.key]) => {
      if (datum.saves && value?.trim()) keep(datum, value === datum.original ? null : value.trim());
    },
    /** Back to the original, for the next ones too. */
    forget: (datum) => keep(datum, null),
    /** Whether what it puts was changed by somebody is not known (yet). */
    isDoubtful: (datum) => datum.saves && typed[datum.key] === undefined && vars.read[datum.key === 'mi_nombre' ? 'variables' : 'values'] !== true,
    clear: () => {
      setTyped({});
      setNotSaved(false);
    },
    /** Another saved text: what was asked for the one before is asked again. */
    clearAsked: () => setTyped((t) => only(t, (key) => !key.startsWith('ask:'))),
  };
}
