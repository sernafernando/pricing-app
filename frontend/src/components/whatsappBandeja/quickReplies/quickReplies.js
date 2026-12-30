/** Quick replies: what opens the list, how it is searched, and how a pasted list is read. */
import { plain } from '../../textVariables/variables';

/** What is typed after the "/", or null. Only at the start of the box, so a date or a link opens nothing. */
export const slashQuery = (text) => /^\/(\S*)$/.exec(text)?.[1] ?? null;

/** Those whose shortcut starts with it first, then those that have it anywhere. Mine before the shared ones, and not those only
 * seen to manage them. */
export function search(replies, query) {
  const q = plain(query);
  const rank = ({ shortcut, body }) => {
    if (plain(shortcut).startsWith(q)) return 0;
    return plain(`${shortcut}\n${body}`).includes(q) ? 1 : null;
  };
  return replies
    .filter((r) => r.for_me !== false && rank(r) !== null)
    .sort((a, b) => rank(a) - rank(b) || b.mine - a.mine || a.shortcut.localeCompare(b.shortcut, 'es'));
}

export const cleanShortcut = (text) => text.trim().replace(/^\/+/, '').replace(/\s+/g, '-');

/**
 * Two ways to paste: a line that starts with "/" and the text below it, or two columns copied from a spreadsheet.
 * [{shortcut, body, problem}], `problem`: null | 'no_text' | 'no_shortcut' | 'repeated'.
 */
export function readPasted(text) {
  const rows = [];
  for (const line of text.replace(/\r/g, '').split('\n')) {
    const tab = line.indexOf('\t');
    const onlyShortcut = /^\/\S+\s*$/.test(line);
    if (tab > 0) rows.push({ shortcut: cleanShortcut(line.slice(0, tab)), body: line.slice(tab + 1) });
    else if (onlyShortcut) rows.push({ shortcut: cleanShortcut(line), body: '' });
    else if (rows.length > 0) rows.at(-1).body += `${rows.at(-1).body && '\n'}${line}`;
    else if (line.trim()) rows.push({ shortcut: '', body: line });
  }
  const seen = new Set();
  return rows.map(({ shortcut, body }) => {
    const row = { shortcut, body: body.trim() };
    const repeated = seen.has(plain(shortcut));
    seen.add(plain(shortcut));
    return { ...row, problem: !shortcut ? 'no_shortcut' : !row.body ? 'no_text' : repeated ? 'repeated' : null };
  });
}

export const sameShortcut = (a, b) => plain(a) === plain(b);

/** My private variables in a reply I share, that nobody gets until I say so. */
export const unanswered = (reply) => (reply.own_variables ?? []).filter((v) => v.shared === null);
