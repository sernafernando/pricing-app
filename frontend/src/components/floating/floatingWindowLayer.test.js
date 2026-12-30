/** The floating windows (Mail's composer) stay on every page, so whatever a page opens over itself must go above them: a dialog
 * under a window would have its buttons covered. */

import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const SRC = path.resolve(import.meta.dirname, '../..');
const OWN = 'components/floating/FloatingWindow.module.css';
const EXCEPTIONS = [
  'pages/Login.module.css', // whole pages without a session or without the app around them
  'pages/McpAutorizar.module.css',
  'pages/TacticalNuevo.module.css', // the form's own button bar: minimize the window to use it
  'components/topbarNotices/TopbarNotice.module.css', // inside the top bar, which is above the window as a whole
];

const read = (file) => fs.readFileSync(path.join(SRC, file), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
const fixedLayers = (css) =>
  [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
    .filter(([, , body]) => /position:\s*fixed/.test(body))
    .map(([, selector, body]) => ({ selector: selector.trim(), z: body.match(/z-index:\s*([^;]+)/)?.[1].trim() }));

describe('floating windows layer', () => {
  it('every fixed layer of the app is above it', () => {
    const own = Number(fixedLayers(read(OWN))[0].z);
    expect(own).toBeGreaterThan(0);
    expect(own).toBeLessThan(1000); // where the tokens start (--z-dropdown), so a layer with a token is above
    const below = fs
      .readdirSync(SRC, { recursive: true })
      .map((file) => file.replaceAll('\\', '/'))
      .filter((file) => file.endsWith('.css') && file !== OWN && !EXCEPTIONS.includes(file))
      .flatMap((file) => fixedLayers(read(file)).filter(({ z }) => !z || Number(z) <= own).map(({ selector }) => `${file} ${selector}`));
    expect(below).toEqual([]);
  });
});
