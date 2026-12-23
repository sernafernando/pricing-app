// Addresses typed or pasted in the composer's Para / CC / CCO, one by one: "a@x.com, Ana <b@x.com>; c@x.com".

export const MAX_RECIPIENTS = 10; // per field, the same limit as the API

// Cut at commas, semicolons, tabs and line breaks (and after a "<...>"), never inside quotes or angle brackets.
const segments = (text) => {
  const parts = [];
  let part = '';
  let quoted = false;
  let angle = false;
  for (const c of text) {
    if (c === '"' && !angle) quoted = !quoted;
    else if (!quoted && c === '<') angle = true;
    else if (!quoted && c === '>') angle = false;
    if (!quoted && !angle && /[,;\t\r\n>]/.test(c)) {
      parts.push(c === '>' ? `${part}>` : part);
      part = '';
    } else part += c;
  }
  return { parts: [...parts, part], quoted, open: quoted || angle };
};

// Everything with an @ in a piece of text, without the punctuation around it.
const addressLike = (text) =>
  text
    .split(/[\s,;<>"()]+/)
    .map((word) => word.replace(/^'+|'+$/g, ''))
    .filter((word) => word.includes('@') && word !== '@');

// Nothing that looks like an address is ever dropped: at worst it becomes a chip to fix.
export const parseRecipients = (text) =>
  // A quote that never closes is a plain character: it must not swallow the commas after it.
  segments(segments(text).quoted ? text.replaceAll('"', '') : text)
    .parts.flatMap((part) => {
      const angle = part.match(/^(.*)<([^<>]*)>?\s*$/s);
      if (angle) {
        const [, name, address] = angle;
        return [...addressLike(name), ...(address.includes('@') ? addressLike(address) : [address.trim()])];
      }
      // Spaces separate addresses; words without any @ stay together, as one thing to fix.
      return part.includes('@') ? part.trim().split(/\s+/) : part.trim();
    })
    .filter(Boolean);

export const isValidAddress = (address) =>
  /^[^\s@<>()[\]\\,;:"]+@[\p{L}\p{N}](?:[\p{L}\p{N}-]*[\p{L}\p{N}])?(?:\.[\p{L}\p{N}](?:[\p{L}\p{N}-]*[\p{L}\p{N}])?)+$/u.test(address) &&
  !/^\.|\.\.|\.@/.test(address);

// While typing: a comma or semicolon ends the address, a space only once there is one (so "Ana <a@x.com>" can be typed).
export const closesRecipient = (text) => {
  if (segments(text).open) return false;
  return /[,;]$/.test(text) || (/\s$/.test(text) && text.includes('@'));
};

// A field's value: its chips plus what is still being typed.
export const recipientsField = (addresses) => ({ addresses: addresses || [], draft: '' });

const unique = (addresses) => {
  const seen = new Set();
  return addresses.filter((a) => !seen.has(a.toLowerCase()) && seen.add(a.toLowerCase()));
};

export const addressesOf = ({ addresses, draft }) => unique([...addresses, ...parseRecipients(draft)]);

// Why these fields ({label: value}) cannot go out, or null.
export const recipientsError = (fields) => {
  for (const [label, field] of Object.entries(fields)) {
    const addresses = addressesOf(field);
    const invalid = addresses.filter((a) => !isValidAddress(a));
    if (invalid.length === 1) return `Corregí o quitá esta dirección de ${label}: ${invalid[0]}`;
    if (invalid.length > 1) return `Corregí o quitá estas direcciones de ${label}: ${invalid.join(', ')}`;
    if (addresses.length > MAX_RECIPIENTS) return `${label} acepta hasta ${MAX_RECIPIENTS} direcciones y tiene ${addresses.length}`;
  }
  return null;
};
