/**
 * The variables in a formatted message (TipTap): what `filledText` does for a plain text box. The editor remembers where
 * each value is, so changing a variable changes only its places; one retouched by hand is plain text from then on.
 *
 * A slot: {datum, field, from, to, text, filled}, as a draft's, with the positions of the document. `text`: what is there.
 */
import { Extension } from '@tiptap/react';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { FIELD, nameOf } from '../mail/knownFields';
import { touches } from './filledText';
import { fieldDatum, openBrace, slotDatum } from './variables';

const KEY = new PluginKey('textVariables');
export const slotsOf = (state) => KEY.getState(state);

// One character per position: a line break takes one too.
const textIn = (doc, from, to) => doc.textBetween(from, to, undefined, '\n');

const fieldsIn = (doc) => {
  const found = [];
  doc.descendants((node, pos) => {
    if (!node.isTextblock) return true;
    const text = node.textBetween(0, node.content.size, undefined, '\n');
    for (const { index, 0: field, 1: inside } of text.matchAll(FIELD)) {
      const from = pos + 1 + index;
      found.push({ field, name: nameOf(inside), from, to: from + field.length });
    }
    return false;
  });
  return found;
};

const asNodes = (schema, text, marks) =>
  text.split('\n').flatMap((line, i) => [
    ...(i > 0 ? [schema.nodes.hardBreak.create(null, null, marks)] : []),
    ...(line ? [schema.text(line, marks)] : []),
  ]);

/**
 * Puts in `tr` what every place says now. `within`: a list of [from, to) with what was just written, where new fields
 * are looked for; null, in the whole message. `config`: {data, valueOf, ask, unread}, as in `filledText`.
 */
function settle(tr, slots, { data, valueOf, ...options }, within) {
  const isNew = ({ from, to }) => !slots.some((s) => s.from < to && s.to > from) && (!within || within.some((w) => touches(w, from, to)));
  const places = [
    ...slots.map((s) => ({ ...s, datum: slotDatum(s.datum, data, options) })),
    ...fieldsIn(tr.doc).filter(isNew).map((f) => ({ ...f, datum: fieldDatum(f.name, data, options) })).filter((f) => f.datum),
  ].sort((a, b) => b.from - a.from);
  let settled = [];
  for (const { datum, field, from, to, filled: was } of places) {
    const nameAt = was ? from : from + 1 + field.slice(1).search(/\S/);
    const value = datum ? valueOf(datum).replace(/\r\n?/g, '\n') : '';
    const filled = value.trim() !== '';
    const text = filled ? value : field;
    if (text !== textIn(tr.doc, from, to)) {
      tr.replaceWith(from, to, asNodes(tr.doc.type.schema, text, tr.doc.nodeAt(nameAt).marks)); // the formatting of its name
      const by = text.length - (to - from);
      settled = settled.map((s) => ({ ...s, from: s.from + by, to: s.to + by }));
    }
    if (datum) settled.unshift({ datum, field, from, to: from + text.length, text, filled });
  }
  return tr.setMeta(KEY, settled);
}

const writtenIn = (transactions) => {
  const maps = transactions.flatMap((tr) => tr.mapping.maps);
  const found = [];
  maps.forEach((map, i) => {
    const now = (pos, side) => maps.slice(i + 1).reduce((at, m) => m.map(at, side), pos);
    map.forEach((_from, _to, from, to) => found.push([now(from, -1), now(to, 1)]));
  });
  return found;
};

/** `config`: a ref with what `settle` needs, as it is when something is written. */
export const editorVariables = (config) =>
  Extension.create({
    name: 'textVariables',
    addProseMirrorPlugins: () => [
      new Plugin({
        key: KEY,
        state: {
          init: () => [],
          apply: (tr, slots) => {
            const settled = tr.getMeta(KEY);
            if (settled) return settled;
            if (!tr.docChanged) return slots;
            return slots
              .map((s) => ({ ...s, from: tr.mapping.map(s.from, 1), to: tr.mapping.map(s.to, -1) }))
              .filter((s) => s.to - s.from === s.text.length && textIn(tr.doc, s.from, s.to) === s.text); // an Enter in it only shows in its length
          },
        },
        appendTransaction: (transactions, _old, state) => {
          if (!transactions.some((tr) => tr.docChanged) || transactions.some((tr) => tr.getMeta(KEY))) return null;
          const slots = slotsOf(state);
          const tr = settle(state.tr, slots, config.current, config.current.ask ? null : writtenIn(transactions));
          return tr.docChanged || tr.getMeta(KEY).length !== slots.length ? tr : null;
        },
      }),
    ],
  });

/** What is known of the variables changed, or the person changed one. Undo is for what they write, not for this. */
export const refill = (editor, config) =>
  editor.view.dispatch(settle(editor.state.tr, slotsOf(editor.state), config, []).setMeta('addToHistory', false));

/** The {data} already there is asked for, and never filled in by itself. */
export const askForAll = (editor) =>
  editor.view.dispatch(settle(editor.state.tr, [], { data: [], valueOf: () => '', ask: true }, null).setMeta('addToHistory', false));

/** A saved text (`doc`, TipTap's JSON) in place of the whole message, in one step to undo. */
export const replaceAll = (editor, doc, config) => {
  const { state } = editor;
  const tr = state.tr.replaceWith(0, state.doc.content.size, state.schema.nodeFromJSON(doc).content);
  editor.view.dispatch(settle(tr, [], config, null));
};

/** The "{" being typed: {start, end, query}, or null. */
export const braceAt = (state) => {
  const { $from, empty, from } = state.selection;
  if (!empty || !$from.parent.isTextblock) return null;
  const text = $from.parent.textBetween(0, $from.parent.content.size, undefined, '\n');
  const brace = openBrace(text, $from.parentOffset);
  if (!brace) return null;
  const start = $from.start() + brace.start;
  if (slotsOf(state).some((s) => s.from <= start && s.to > start)) return null;
  return { start, end: text[$from.parentOffset] === '}' ? from + 1 : from, query: brace.query };
};

/** The chosen one, in place of the "{" being typed. */
export const pickInto = (editor, { start, end }, datum, config) => {
  const { state } = editor;
  const field = `{${datum.name}}`;
  const tr = state.tr.insertText(field, start, end);
  const slots = slotsOf(state)
    .map((s) => ({ ...s, from: tr.mapping.map(s.from, 1), to: tr.mapping.map(s.to, -1) }))
    .filter((s) => s.from < s.to);
  editor.view.dispatch(settle(tr, slots, { ...config, data: [datum, ...config.data] }, [[start, start + field.length]]).scrollIntoView());
};
