/**
 * A text with its variables already replaced, that remembers where each value is: changing a variable changes only its
 * values, and what the person wrote by hand is never overwritten. A value they retouched is their own text from then on.
 *
 * draft: {text, slots: [{datum, field, start, end, filled}]}, the slots in order. `field`: how it was written ("{nombre}"),
 * which is what is there while it has no value.
 */
import { FIELD, nameOf } from '../mail/knownFields';
import { fieldDatum, slotDatum } from './variables';

export const draftOf = (text) => ({ text, slots: [] });

/** Puts `piece` (a draft) in place of [start, end). The slots it touches are forgotten. */
function splice(draft, start, end, piece) {
  const delta = piece.text.length - (end - start);
  const move = (slot, by) => ({ ...slot, start: slot.start + by, end: slot.end + by });
  return {
    text: draft.text.slice(0, start) + piece.text + draft.text.slice(end),
    slots: [
      ...draft.slots.filter((s) => s.end <= start),
      ...piece.slots.map((s) => move(s, start)),
      ...draft.slots.filter((s) => s.start >= end).map((s) => move(s, delta)),
    ],
  };
}

const slotPiece = (datum, field, value) => {
  const filled = value.trim() !== '';
  const text = filled ? value : field;
  return { text, slots: [{ datum, field, start: 0, end: text.length, filled }] };
};

/** Whether [start, end) touches what was changed; `within` null: everything was. A deletion touches what it is inside of. */
export const touches = (within, start, end) =>
  !within || (within[0] === within[1] ? start < within[0] && end > within[0] : start < within[1] && end > within[0]);

/** What the person typed, deleted or pasted: `text` is the box's whole new text. */
export function edited(draft, text) {
  const [head, tail] = changedPart(draft.text, text);
  return splice(draft, head, draft.text.length - tail, draftOf(text.slice(head, text.length - tail)));
}

/** How much of the start and of the end is the same in both texts. */
export function changedPart(old, text) {
  const most = Math.min(old.length, text.length);
  let head = 0;
  while (head < most && old[head] === text[head]) head += 1;
  let tail = 0;
  while (tail < most - head && old[old.length - 1 - tail] === text[text.length - 1 - tail]) tail += 1;
  return [head, tail];
}

/**
 * Replaces the {fields} in the text that `data` has. `ask`: the others are asked for too (a saved reply's); if not,
 * they are plain text. `within`: only the fields that touch [start, end), what the person has just written. `unread`: the
 * user's variables are not known yet, so a field may be one (`maybeDatum`). `reopened`: as in `fieldDatum`.
 * Returns {draft, caret}, the cursor moved with the text.
 */
export function filled(draft, data, valueOf, { caret = 0, ask = false, unread = false, reopened = false, within = null } = {}) {
  let next = draft;
  let at = caret;
  const taken = (start, end) => draft.slots.some((s) => s.start < end && s.end > start);
  for (const { index, 0: field, 1: inside } of [...draft.text.matchAll(FIELD)].reverse()) {
    const end = index + field.length;
    const datum = fieldDatum(nameOf(inside), data, { ask, unread, reopened });
    if (datum && touches(within, index, end) && !taken(index, end)) {
      const piece = slotPiece(datum, field, valueOf(datum));
      next = splice(next, index, end, piece);
      if (at >= end) at += piece.text.length - field.length;
      else if (at > index) at = index + piece.text.length;
    }
  }
  return { draft: next, caret: at };
}

/** Puts a body, with its {fields} replaced, in place of [start, end). Returns {draft, caret}: after what was put. */
export function put(draft, start, end, body, data, valueOf, options) {
  const piece = filled(draftOf(body), data, valueOf, options).draft;
  return { draft: splice(draft, start, end, piece), caret: start + piece.text.length };
}

/**
 * What is known of the variables changed after they were put: each place still as it was filled in takes its value now.
 * The same `draft` when nothing changes; the cursor moves with the text. `options`: as in `slotDatum`.
 */
export function refilled(draft, data, valueOf, caret, options) {
  let next = draft;
  let at = caret;
  for (const slot of [...draft.slots].reverse()) {
    const datum = slotDatum(slot.datum, data, options);
    const piece = datum ? slotPiece(datum, slot.field, valueOf(datum)) : draftOf(slot.field);
    if (piece.text === draft.text.slice(slot.start, slot.end) && datum?.key === slot.datum.key && datum.original === slot.datum.original) continue;
    next = splice(next, slot.start, slot.end, piece);
    if (at >= slot.end) at += piece.text.length - (slot.end - slot.start);
    else if (at > slot.start) at = slot.start + piece.text.length;
  }
  return { draft: next, caret: at };
}

/** The text without what the variables put. */
export const ownText = ({ text, slots }) => [...slots].reverse().reduce((t, s) => t.slice(0, s.start) + t.slice(s.end), text);

/** The variable has another value: only its places in the text change. */
export const changed = (draft, key, value) =>
  [...draft.slots].reverse().reduce((d, s) => (s.datum.key === key ? splice(d, s.start, s.end, slotPiece(s.datum, s.field, value)) : d), draft);

/** The variables that are in the text, once each. */
export const dataIn = ({ slots }) => slots.map((s) => s.datum).filter((d, i, all) => all.findIndex((x) => x.key === d.key) === i);

/** Without what is already filled in: it is plain text from then on. */
export const plainFilled = (draft) => ({ ...draft, slots: draft.slots.filter((s) => !s.filled) });

/** Those still without a value. */
export const missingIn = ({ slots }) => dataIn({ slots: slots.filter((s) => !s.filled) });
