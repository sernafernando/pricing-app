/** Mentions in a document's chat: `@Name` in the text, for the people the API offers. */

/** The text in pieces, `{ text, person }`: the longest name wins (`@Ana Paz` is not `@Ana`). */
export function splitMentions(text, people = []) {
  const byLength = [...people].sort((a, b) => b.name.length - a.name.length);
  const pieces = [];
  let plain = '';
  let i = 0;
  while (i < text.length) {
    const person = text[i] === '@' && byLength.find(({ name }) => text.startsWith(name, i + 1));
    if (person) {
      if (plain) pieces.push({ text: plain });
      plain = '';
      pieces.push({ text: `@${person.name}`, person });
      i += person.name.length + 1;
    } else {
      plain += text[i];
      i += 1;
    }
  }
  if (plain) pieces.push({ text: plain });
  return pieces;
}

/** Two people with the same name cannot be told apart in the text: both are told. */
export const mentionedIds = (text, people) => {
  const names = new Set(splitMentions(text, people).map((piece) => piece.person?.name));
  return people.filter(({ name }) => names.has(name)).map(({ id }) => id);
};

const plainName = (text) => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

/** What is being typed after an `@`, up to the cursor: `{ start, query }`, or null. */
export function mentionAt(text, cursor) {
  const typed = /(?:^|\s)@([^\s@]*(?: [^\s@]+)?)$/.exec(text.slice(0, cursor));
  return typed ? { start: cursor - typed[1].length - 1, query: typed[1] } : null;
}

export const matchingPeople = (people, query) =>
  people.filter(({ name }) => ` ${plainName(name)}`.includes(` ${plainName(query)}`)).slice(0, 6);
