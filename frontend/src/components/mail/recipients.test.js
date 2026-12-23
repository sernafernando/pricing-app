import { describe, it, expect } from 'vitest';
import { closesRecipient, isValidAddress, parseRecipients } from './recipients';

describe('parseRecipients', () => {
  it.each([
    ['a@example.org, b@example.org;c@example.org', ['a@example.org', 'b@example.org', 'c@example.org']],
    ['a@example.org b@example.org\nc@example.org\t', ['a@example.org', 'b@example.org', 'c@example.org']],
    ['Ana Gómez <ana@example.org>, <b@example.org>', ['ana@example.org', 'b@example.org']],
    ['"Gómez, Ana" <ana@example.org>; Beto <b@example.org>', ['ana@example.org', 'b@example.org']],
    ['Ana <ana@example.org> Beto <b@example.org>', ['ana@example.org', 'b@example.org']],
    // Never lose an address silently (review of #2838).
    ['a@example.org Beto <b@example.org>', ['a@example.org', 'b@example.org']],
    ['a@example.org, 5" caños <b@example.org>, Carla <c@example.org>', ['a@example.org', 'b@example.org', 'c@example.org']],
    ['Ana "la jefa <ana@example.org>, Beto <b@example.org>', ['ana@example.org', 'b@example.org']],
    ['5" caños <a@example.org>, 7" tubos <b@example.org>', ['a@example.org', 'b@example.org']],
    ['juan@ Beto <b@example.org>', ['juan@', 'b@example.org']],
    ['a@example.org <Ana>', ['a@example.org', 'Ana']],
    ['Ana <a@example.org b@example.org>', ['a@example.org', 'b@example.org']],
    ['Ana <a@example.org, Beto <b@example.org>', ['a@example.org', 'b@example.org']],
    ['"ana@vieja.example" <ana@example.org>', ['ana@vieja.example', 'ana@example.org']],
    ['no es un mail', ['no es un mail']],
    [' ,; ', []],
  ])('%j', (text, expected) => expect(parseRecipients(text)).toEqual(expected));
});

describe('isValidAddress', () => {
  it.each(['a@example.org', 'juan.perez+x@sub.example.com.ar'])('accepts %s', (a) => expect(isValidAddress(a)).toBe(true));
  it.each(['juan', 'juan@', '@example.org', 'juan@example', 'a@b@example.org', 'a@example..org', 'a b@example.org', 'juan.@example.org'])(
    'refuses %s',
    (a) => expect(isValidAddress(a)).toBe(false),
  );
});

describe('closesRecipient: the character just typed ends the address', () => {
  it.each(['a@example.org ', 'a@example.org,', 'juan;', 'Ana <a@example.org> '])('%j does', (t) => expect(closesRecipient(t)).toBe(true));
  it.each(['a@example.org', 'Ana ', 'Ana <a@example.org', '"Gómez,'])('%j does not', (t) => expect(closesRecipient(t)).toBe(false));
});
