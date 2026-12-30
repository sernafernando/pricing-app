import { useRef, useState } from 'react';
import { dataIn, missingIn } from '../textVariables/filledText';
import useFilledText from '../textVariables/useFilledText';
import useValues from '../textVariables/useValues';
import { allData } from '../textVariables/variables';
import { extractFields } from './knownFields';

const isMaybe = ({ datum }) => datum.maybe;
const names = (slots) => dataIn({ slots }).map((d) => d.name);

/**
 * The subject and the message of the mail being written, with their variables: one value for both. What was already
 * there (a reply's subject and quote, a draft) is never filled in by itself, only what the person writes and the
 * templates. After a template, any other {data} is asked for; in a reopened draft that had some, too.
 *
 * @param {object} props
 * @param {object} props.vars From `useVariables`, for the first Para address.
 * @param {{asunto: ?string, cuerpo: ?string}} props.initial What it is opened with.
 * @param {boolean} props.isReply A reply keeps its own subject: the customer's braces in it are not asked for.
 * @param {boolean} props.isDraft A reopened draft may have been saved with fields still to fill.
 * @param {boolean} props.paused It is being sent.
 */
export default function useMailText({ vars, initial, isReply, isDraft, paused }) {
  const firstSubject = initial.asunto || '';
  const firstBody = initial.cuerpo || '';
  const [asks, setAsks] = useState(() => {
    const unfinished = isDraft && extractFields(`${isReply ? '' : firstSubject}\n${firstBody}`).length > 0;
    return { subject: unfinished && !isReply, body: unfinished };
  });
  const [body, setBody] = useState({ text: firstBody, html: null, slots: [] });
  const [byHand, setByHand] = useState({ subject: true, body: true }); // written by the user, not by a template
  const values = useValues(vars);
  // A subject is one line.
  const oneLine = { ...values, valueOf: (datum) => values.valueOf(datum).replace(/\s*[\r\n]+\s*/g, ' ') };
  const subjectBox = useRef(null);
  const editor = useRef(null);
  const panel = useRef(null);
  const subject = useFilledText(vars, subjectBox, { initial: firstSubject, values: oneLine, onlyWritten: true, ask: asks.subject, reopened: isDraft && isReply, paused });

  const slots = [...subject.slots, ...body.slots];
  const settled = slots.filter((s) => !isMaybe(s));
  const rows = dataIn({ slots: settled }).map((datum) => {
    const value = values.valueOf(datum);
    return { datum, value, changed: value !== datum.original };
  });
  const maybe = names(slots.filter(isMaybe));
  const doubts = dataIn({ slots: settled }).filter(values.isDoubtful);
  const failed = (vars.read.variables === false && (maybe.length > 0 || doubts.some((d) => d.key === 'mi_nombre'))) || (vars.read.values === false && doubts.some((d) => d.key !== 'mi_nombre'));
  const goToMissing = () => (panel.current?.querySelector('textarea:placeholder-shown') ?? editor.current)?.focus();
  const [unread, isUnread] = [vars.read.variables !== true, vars.read.variables === false];

  return {
    subject: { ...subject, ref: subjectBox, onChange: (e) => { setByHand((b) => ({ ...b, subject: true })); subject.onChange(e); } },
    body: {
      text: body.text,
      html: body.html,
      ref: editor,
      variables: { data: vars.data, valueOf: values.valueOf, typed: values.typed, saved: vars.saved, ask: asks.body, unread, onMissing: () => setTimeout(goToMissing) },
      onChange: ({ byHand: written, ...next }) => {
        setBody(next);
        if (written) setByHand((b) => ({ ...b, body: true }));
      },
    },
    /** For the panel (`DataPanel`) and what is said by it (`NotRead`). */
    box: {
      rows,
      panel,
      goToMissing,
      notSaved: values.notSaved,
      set: values.set,
      confirm: values.confirm,
      restore: (datum) => { values.set(datum, datum.original); values.forget(datum); },
      unsure: { fields: maybe, braces: isUnread && maybe.length > 0, values: doubts.map((d) => d.name), failed },
      isUnsure: maybe.length + doubts.length > 0,
      readAgain: vars.reload,
    },
    choosing: subject.options.length > 0,
    pending: missingIn({ slots: settled }).map((d) => d.name),
    /** What was changed, for the next mails to this address: also what was typed before there was one. */
    keep: () => rows.forEach(({ datum }) => { if (values.typed[datum.key] !== undefined) values.confirm(datum); }),
    wouldReplace: (template) =>
      Boolean((byHand.body && body.text.trim()) || (template.subject && !isReply && byHand.subject && subject.text.trim())),
    apply: (template) => {
      const data = allData(vars.system, template.variables ?? []); // its author's
      const usesSubject = Boolean(template.subject) && !isReply;
      values.clearAsked();
      if (usesSubject) subject.putText(0, subject.text.length, template.subject, data, { focus: false });
      else subject.leaveFilled();
      setAsks((a) => ({ subject: a.subject || usesSubject, body: true }));
      setByHand((b) => ({ subject: usesSubject ? false : b.subject, body: false }));
      editor.current.putText(template.body, data);
    },
  };
}
