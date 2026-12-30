/** Two floating windows at once (Mail's composer and another one): side by side, never on each other, and the page
 * over a minimized one still usable. On a phone the minimized ones are stacked bars. Invented data. */
import { describe, expect, it } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import FloatingWindow from '../../components/floating/FloatingWindow';

const Box = ({ name, width, ...props }) => (
  <FloatingWindow {...props}>
    <div role="group" aria-label={name} style={{ '--floating-width': width, flex: props.minimized ? 'none' : 1, height: 44 }}>
      {name}
    </div>
  </FloatingWindow>
);
const rect = (name) => page.getByRole('group', { name }).element().parentElement.getBoundingClientRect();
const App = ({ second = {}, first = {} }) => (
  <>
    <style>{'.w400 { --floating-width: 400px } .w600 { --floating-width: 600px }'}</style>
    <button type="button" style={{ position: 'fixed', inset: '60px 0 0 0' }}>
      Página
    </button>
    <Box name="Uno" className="w400" {...first} />
    <Box name="Dos" className="w600" {...second} />
  </>
);

describe('floating windows', () => {
  it.each([[1366, 768], [1440, 900]])('at %i x %i two stand side by side inside the screen', async (width, height) => {
    await page.viewport(width, height);
    const view = await render(<App />);
    const [a, b] = [rect('Uno'), rect('Dos')];
    expect([a.width, b.width]).toEqual([400, 600]);
    expect(a.left).toBeGreaterThanOrEqual(0);
    expect(a.right).toBeLessThan(b.left);
    expect(b.right).toBeLessThanOrEqual(width);
    expect([Math.round(a.bottom), Math.round(b.bottom)]).toEqual([height, height]);

    await view.rerender(<App second={{ minimized: true }} />);
    const bar = rect('Dos');
    expect(bar.width).toBe(320);
    expect(document.elementFromPoint(bar.left + 20, bar.top - 60).textContent).toBe('Página');
    expect(document.elementFromPoint(bar.left + 20, bar.top + 20).textContent).toBe('Dos');
  });

  it('on a phone an open one takes the page and the minimized ones are stacked bars', async () => {
    await page.viewport(390, 844);
    const view = await render(<App first={{ minimized: true }} second={{ minimized: true }} />);
    const [a, b] = [rect('Uno'), rect('Dos')];
    expect([a.width, b.width]).toEqual([390, 390]);
    expect(a.bottom).toBeLessThanOrEqual(b.top);
    expect(Math.round(b.bottom)).toBe(844);
    await view.rerender(<App first={{ inPage: false }} />);
    expect(Math.round(rect('Dos').top)).toBe(56);
  });

  it('one out of the page keeps what was written in it, and nothing is left behind when all close', async () => {
    const view = await render(<FloatingWindow><input aria-label="Texto" /></FloatingWindow>);
    await page.getByLabelText('Texto').fill('hola');
    await view.rerender(<FloatingWindow inPage={false}><input aria-label="Texto" /></FloatingWindow>);
    expect(page.getByLabelText('Texto').elements()).toEqual([]);
    await view.rerender(<FloatingWindow><input aria-label="Texto" /></FloatingWindow>);
    await expect.element(page.getByLabelText('Texto')).toHaveValue('hola');
    const before = document.body.childElementCount;
    await view.rerender(null);
    expect(document.body.childElementCount).toBe(before - 1);
  });
});
