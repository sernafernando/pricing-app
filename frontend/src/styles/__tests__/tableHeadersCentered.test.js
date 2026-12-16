import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';
import process from 'node:process';

/*
 * App-wide rule: every table column title is centred, whatever the cells below do (numbers right, text left).
 * A title aligned to one side sits far from data aligned to the other, so no stylesheet may push a header cell
 * left or right, and no <th> may do it inline. Header cells are `th`, `thead`, `[role=columnheader]` and every
 * class the app only ever puts on a <th>. Vitest runs from the frontend root; `?raw` CSS imports come back empty.
 */
const SRC = resolve(process.cwd(), 'src');

// Header rules in files another open PR owns, left alone until it lands. Each entry is `<file> <selector>`; remove
// it once that PR drops the sideways alignment (the guard then covers the file like any other).
const PENDING_ELSEWHERE = new Set([
  // Ranking de clientes (#2753) owns ClientesResumen.module.css; it takes the centred title from the base rule.
  'components/metricasMl/ClientesResumen.module.css .compras th',
]);

const walk = (dir) =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return name === 'node_modules' ? [] : walk(path);
    return [path];
  });

const files = walk(SRC);
const sources = files.filter((f) => /\.jsx?$/.test(f) && !/\.test\.jsx?$/.test(f));
const stylesheets = files.filter((f) => f.endsWith('.css'));

// The opening tag of every JSX element named `tag`: up to the first `>` that does not close an arrow (`=>`).
const openingTags = (code, tag) => {
  const found = [];
  const start = new RegExp(`<${tag}(?=[\\s>/])`, 'g');
  for (const m of code.matchAll(start)) {
    let i = m.index + m[0].length;
    let depth = 0;
    for (; i < code.length; i += 1) {
      const c = code[i];
      if (c === '{') depth += 1;
      else if (c === '}') depth -= 1;
      else if (c === '>' && depth === 0 && code[i - 1] !== '=') break;
    }
    found.push({ text: code.slice(m.index, i + 1), start: m.index, end: i + 1, line: code.slice(0, m.index).split('\n').length });
  }
  return found;
};

const classNamesIn = (tagText) => {
  const attr = tagText.match(/className=(\{[\s\S]*\}|"[^"]*"|'[^']*')/);
  if (!attr) return [];
  const value = attr[1];
  const names = [...value.matchAll(/styles(?:\.(\w+)|\[['"]([\w-]+)['"]\])/g)].map((m) => m[1] ?? m[2]);
  for (const m of value.matchAll(/['"`]([^'"`$]*)['"`]/g)) names.push(...m[1].split(/\s+/).filter(Boolean));
  return names.filter((n) => /^[A-Za-z_][\w-]*$/.test(n));
};

// Per stylesheet: the classes its importers put on column-header cells (a `<th>` that is no row or group label:
// `scope="row"`, `"rowgroup"` and `"colgroup"` label a row or a span, not one column),
// minus any class they also put on another element (a shared `.num` or `.numeric` that cells wear too). A plain
// `.css` file is global, so every file counts for it.
const usage = new Map(); // stylesheet -> { onHeaders, elsewhere }
const usageOf = (sheet) => {
  if (!usage.has(sheet)) usage.set(sheet, { onHeaders: new Set(), elsewhere: new Set() });
  return usage.get(sheet);
};
const OTHER_TAGS = ['td', 'div', 'span', 'button', 'tr', 'table', 'p', 'li', 'section', 'tbody', 'thead', 'label'];
// Comments out (a `<th>` named in prose is no element); kept line count so reported lines still match.
const codeOf = (file) =>
  readFileSync(file, 'utf8')
    .replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, ' '))
    .replace(/(^|[^:'"`])\/\/[^\n]*/g, '$1');
// Header cells: <th>, and TableShell's HeadCell, which renders its `className` on a <th>.
const headerCellsIn = (code) => [...openingTags(code, 'th'), ...openingTags(code, 'HeadCell')];

for (const file of sources) {
  const code = codeOf(file);
  const sheets = [...code.matchAll(/import\s+\w+\s+from\s+['"](\.{1,2}\/[^'"]+\.module\.css)['"]/g)].map((m) =>
    resolve(join(file, '..'), m[1]),
  );
  const targets = [...sheets, 'global'];
  const isLabel = ({ text }) => /scope=['"](row|rowgroup|colgroup)['"]/.test(text);
  const headerTags = headerCellsIn(code).filter((tag) => !isLabel(tag));
  const rowHeaders = headerCellsIn(code).filter(isLabel);
  const others = [...OTHER_TAGS.flatMap((tag) => openingTags(code, tag)), ...rowHeaders];
  for (const target of targets) {
    const { onHeaders, elsewhere } = usageOf(target);
    headerTags.forEach(({ text }) => classNamesIn(text).forEach((n) => onHeaders.add(n)));
    others.forEach(({ text }) => classNamesIn(text).forEach((n) => elsewhere.add(n)));
    // A class handed out by an expression outside any tag (`cellClass(col)`) may land on any cell.
    for (const m of code.matchAll(/styles\.(\w+)/g)) {
      const inHeader = headerTags.some(({ start, end }) => m.index >= start && m.index < end);
      if (!inHeader && !others.some(({ start, end }) => m.index >= start && m.index < end)) elsewhere.add(m[1]);
    }
  }
}
const headerOnly = (sheet) => {
  const { onHeaders, elsewhere } = usageOf(sheet.endsWith('.module.css') ? sheet : 'global');
  return [...onHeaders].filter((n) => !elsewhere.has(n));
};
const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const classPattern = (names) => new RegExp(`\\.(?:${names.map(escape).join('|') || '$^'})(?![\\w-])`);

// The compound a selector styles: the part after its last combinator, pseudo-elements kept.
const subjectOf = (selector) => {
  const parts = selector.replace(/\s*([>+~])\s*/g, ' ').trim().split(/\s+(?![^(]*\))/);
  return parts[parts.length - 1];
};

const elementOf = (subject) => subject.replace(/:global\(([^)]*)\)/g, '$1').match(/^[a-z]+/)?.[0];

const isHeaderSubject = (subject, headerClass = classPattern([])) => {
  const element = elementOf(subject);
  if (element && element !== 'th' && element !== 'thead') return false;
  return Boolean(element) || /role=['"]?columnheader/.test(subject) || headerClass.test(subject);
};

const sidewaysRules = () => {
  const found = [];
  for (const file of stylesheets) {
    const headerClass = classPattern(headerOnly(file));
    const css = readFileSync(file, 'utf8').replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, ' '));
    for (const m of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      const align = m[2].match(/text-align\s*:\s*(left|right|start|end)\b/);
      if (!align) continue;
      const headers = m[1]
        .split(',')
        .map((s) => s.trim())
        .filter((s) => s && !/\b(tbody|tfoot)\b/.test(s) && isHeaderSubject(subjectOf(s), headerClass));
      const owned = headers.filter((h) => !PENDING_ELSEWHERE.has(`${relative(SRC, file)} ${h}`));
      if (owned.length === 0) continue;
      const line = css.slice(0, m.index + m[0].length - m[0].trimStart().length).split('\n').length;
      found.push(`${relative(SRC, file)}:${line} ${owned.join(', ')} -> ${align[1]}`);
    }
  }
  return found;
};

describe('table column titles are centred app-wide', () => {
  it('finds the header cells it guards (the scan is not vacuous)', () => {
    const guarded = new Set(stylesheets.flatMap(headerOnly));
    expect(guarded.size).toBeGreaterThan(20);
    expect(headerOnly(join(SRC, 'components/kit/TableShell.module.css'))).toContain('headCell');
    expect(isHeaderSubject('th')).toBe(true);
    expect(isHeaderSubject('th.num')).toBe(true);
    expect(isHeaderSubject(':global(th)')).toBe(true);
    expect(isHeaderSubject('td')).toBe(false);
    expect(isHeaderSubject('td.numeric', classPattern(['numeric']))).toBe(false);
    // A class the page also hands to body cells (Ventas ML builds `styles.numeric` for its <td>s) is no header class.
    expect(headerOnly(join(SRC, 'pages/VentasML.module.css'))).not.toContain('numeric');
    // A group label spanning the table (`scope="colgroup"`) keeps its own alignment.
    expect(headerOnly(join(SRC, 'components/roles/MatrizRoles.module.css'))).not.toContain('categoria');
    expect(isHeaderSubject('.thumbnail')).toBe(false);
  });

  it('no stylesheet aligns a header cell left or right', () => {
    expect(sidewaysRules()).toEqual([]);
  });

  it('no <th> aligns itself left or right inline', () => {
    const inline = [];
    for (const file of sources) {
      for (const { text, line } of openingTags(codeOf(file), 'th')) {
        if (/textAlign\s*:\s*['"](left|right|start|end)['"]|\balign=['"](left|right)['"]/.test(text)) {
          inline.push(`${relative(SRC, file)}:${line}`);
        }
      }
    }
    expect(inline).toEqual([]);
  });

  it('the base stylesheet centres every header cell', () => {
    const css = readFileSync(join(SRC, 'styles/table-tesla.css'), 'utf8');
    expect(css).toMatch(/(^|\n)th,\s*\[role='columnheader'\]\s*\{[^}]*text-align:\s*center/);
  });
});
