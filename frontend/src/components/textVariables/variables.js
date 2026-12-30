/**
 * The variables of a text ({nombre}, or one of the user's own): what each one puts, and who it comes from. One list for
 * what is filled in, for what "{" offers and for the help where texts are written, so they never differ.
 *
 * A datum: {key, name, help, original, from, saves, options?}. `original`: its value before anybody changes it; `saves`:
 * a changed value is kept for the next messages; `options`: other values offered at a touch.
 */
export const today = () =>
  new Date().toLocaleDateString('es-AR', { timeZone: 'America/Argentina/Buenos_Aires', day: '2-digit', month: '2-digit', year: 'numeric' });

export const plain = (s) => s.trim().toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');

export const toggle = (ids, id) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]);

/** For the box that keeps the focus while the arrows move over a list: which option they are on. */
export const activeOption = (listId, key) => (key === undefined ? {} : { 'aria-controls': listId, 'aria-activedescendant': `${listId}-${key}` });

/** Enter on a line of its own would save the form around it. */
export const noSubmit = (e) => { if (e.key === 'Enter') e.preventDefault(); };

/** The system's. `chat`: {contact, customer, me}: the name in the chat, the linked customer's, and the user's. */
export function systemData({ contact, customer, me } = {}) {
  const options = [{ from: 'Del chat', value: contact }, { from: 'Del cliente', value: customer }].filter((o) => o.value);
  return [
    { key: 'nombre', name: 'nombre', help: 'Nombre del cliente', original: options[0]?.value ?? '', from: options[0]?.from ?? '', saves: true, options, sample: 'Martín' },
    { key: 'mi_nombre', name: 'mi_nombre', help: 'Tu nombre', original: me || '', from: 'De tu usuario', saves: true, sample: 'Carla' },
    { key: 'fecha', name: 'fecha', help: 'Fecha de hoy', original: today(), from: 'De hoy', saves: false },
  ];
}

/** One made by a user, as the server gives it. */
export const variableDatum = ({ id, name, value, mine, shared_by: by }) => ({
  key: `v${id}`,
  id,
  mine,
  name,
  help: mine ? 'Tuya' : `De ${by || 'otra persona'}`,
  original: value,
  from: mine ? 'De tus variables' : `De ${by || 'otra persona'}`,
  saves: true,
});

/** What nothing fills in ({número de pedido}): asked for, only for this message. */
export const askedDatum = (name) => ({ key: `ask:${plain(name)}`, name, original: '', from: '', saves: false, asked: true });

/** A field typed while the user's variables are not known: it may be one of them. */
const maybeDatum = (name) => ({ ...askedDatum(name), key: `maybe:${plain(name)}`, asked: false, maybe: true });

/**
 * What a field written in a text is: one of `data`, one that is asked for (`ask`), or null, plain text. `reopened`: it was
 * there from before (a draft), so one of `data` is asked for and not filled in by itself.
 */
export const fieldDatum = (name, data, { ask, unread, reopened = false } = {}) => {
  const known = findDatum(data, name);
  if (known) return reopened ? askedDatum(name) : known;
  if (unread) return { ...maybeDatum(name), reopened };
  return ask ? askedDatum(name) : null;
};

/** What one already in the text is now, with what is known of `data` now. Null: plain text after all. */
export const slotDatum = (datum, data, options) =>
  datum.maybe ? fieldDatum(datum.name, data, { ...options, reopened: datum.reopened }) : data.find((d) => d.key === datum.key) ?? datum;

/** My private variables in a text I share, that nobody gets until I say so. */
export const unanswered = (text) => (text.own_variables ?? []).filter((v) => v.shared === null);

/** Once each: the system's names are reserved, and mine go before the shared ones. Not those only seen to manage them. */
export function allData(system, variables) {
  const seen = new Set();
  return [...system, ...variables.filter((v) => v.for_me !== false).sort((a, b) => b.mine - a.mine).map(variableDatum)].filter(({ name }) => {
    const first = !seen.has(plain(name));
    seen.add(plain(name));
    return first;
  });
}

/** `name` as written between braces: capitals and accents don't matter. */
export const findDatum = (data, name) => data.find((d) => plain(d.name) === plain(name)) ?? null;

/** The "{" being typed just before the cursor: {start, query}, or null. */
export function openBrace(text, caret) {
  const found = /\{([^{}\n]*)$/.exec(text.slice(0, caret));
  return found && { start: found.index, query: found[1] };
}

export function searchData(data, query) {
  const q = plain(query);
  const rank = ({ name }) => (plain(name).startsWith(q) ? 0 : plain(name).includes(q) ? 1 : null);
  return data.filter((d) => rank(d) !== null).sort((a, b) => rank(a) - rank(b));
}

const squashed = (s) => plain(s).replace(/[\s_-]+/g, '');
function distance(a, b) {
  let row = [...Array(b.length + 1).keys()];
  for (let i = 1; i <= a.length; i += 1) {
    const next = [i];
    for (let j = 1; j <= b.length; j += 1) next[j] = Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] !== b[j - 1]));
    row = next;
  }
  return row[b.length];
}

/** The valid name it was probably meant to be ({nombres}), or null: it is another datum, or it is right. */
export function meantName(data, name) {
  if (findDatum(data, name)) return null;
  const typed = squashed(name);
  return data.find((d) => distance(typed, squashed(d.name)) <= (typed.length < 6 ? 1 : 2))?.name ?? null;
}
