import { useState } from 'react';
import { extractPlaceholders, interpolateText } from '../../hooks/usePlaceholders';
import { fillDocument, plainText, toDocument } from './composeDocument';

const own = (values, name) => (Object.hasOwn(values, name) ? values[name] : undefined);
const sameValues = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/**
 * The template of the mail being written: its {fields}, their values, and the subject and message with them filled in.
 *
 * `base` is the text with its fields still in it: `{subject, doc}`, and `subject` is null while the template does not
 * touch the subject (a reply, or a template without one). What is written by hand becomes the base, so the fields
 * already filled in turn into plain text and the ones left can still be filled. `auto`: the known fields fill in by
 * themselves; not in a reopened draft, where the braces may be text the user meant.
 *
 * @param {object} props
 * @param {string} props.subject
 * @param {(subject: string) => void} props.setSubject
 * @param {string} props.body The message as plain text.
 * @param {boolean} props.isReply A reply keeps its own subject.
 * @param {boolean} props.isDraft A reopened draft may have been saved with fields still to fill.
 * @param {object} props.initialKnown The automatic values (knownFields.js).
 */
export default function useMailTemplate({ subject, setSubject, body, isReply, isDraft, initialKnown }) {
  const [base, setBase] = useState(() =>
    isDraft && extractPlaceholders(`${isReply ? '' : subject} ${body}`).length > 0
      ? { subject: isReply ? null : subject, doc: toDocument(body), auto: false }
      : null,
  );
  const [typed, setTyped] = useState({});
  const [known, setKnown] = useState(initialKnown);
  const [replacement, setReplacement] = useState(null); // what the editor shows next
  const [byHand, setByHand] = useState({ subject: true, body: true }); // written by the user, not by a template

  const namesIn = (b) => (b ? extractPlaceholders(`${b.subject ?? ''} ${plainText(b.doc)}`) : []);
  const pending = base ? extractPlaceholders(`${base.subject === null ? '' : subject} ${body}`) : [];

  const fill = (nextBase, nextTyped, nextKnown) => {
    const values = Object.fromEntries(
      namesIn(nextBase).map((name) => [name, own(nextTyped, name) ?? (nextBase.auto ? own(nextKnown, name) : undefined) ?? '']),
    );
    if (nextBase.subject !== null) setSubject(interpolateText(nextBase.subject, values));
    setReplacement({ doc: fillDocument(nextBase.doc, values) });
  };

  const usesSubject = (template) => Boolean(template.subject) && !isReply;

  // Without a subject of its own, a template leaves the one there as it is, completed or not.
  const nextSubject = (template) => {
    if (usesSubject(template)) return template.subject;
    return base && base.subject !== null ? subject : null;
  };

  return {
    replacement,
    pending,
    fields: namesIn(base).map((name) => ({
      name,
      auto: base.auto,
      // Still in the text (typed by hand, say): it has no value yet, whatever is known.
      value: own(typed, name) ?? (pending.includes(name) ? '' : own(known, name) ?? ''),
    })),
    wouldReplace: (template) =>
      Boolean((byHand.body && body.trim()) || (usesSubject(template) && byHand.subject && subject.trim())),
    apply: (template) => {
      const next = { subject: nextSubject(template), doc: toDocument(template.body), auto: true };
      setBase(next);
      setTyped({});
      setByHand({ subject: usesSubject(template) ? false : byHand.subject, body: false });
      fill(next, {}, known);
    },
    setField: (name, value) => {
      const next = { ...typed, [name]: value };
      setTyped(next);
      fill(base, next, known);
    },
    changeKnown: (next) => {
      if (sameValues(next, known)) return;
      setKnown(next);
      if (base) fill(base, typed, next);
    },
    subjectWritten: (text) => {
      setByHand((b) => ({ ...b, subject: true }));
      if (base && base.subject !== null) setBase({ ...base, subject: text });
    },
    bodyWritten: (doc) => {
      setByHand((b) => ({ ...b, body: true }));
      if (base) setBase({ ...base, doc });
    },
  };
}
