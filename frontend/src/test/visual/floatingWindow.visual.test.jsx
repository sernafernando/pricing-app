/** Two floating windows at once (Mail's composer and another one): side by side, never on each other, and the page
 * over a minimized one still usable. On a phone the minimized ones are stacked bars. Invented data. */
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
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

// Owner 30/12: "que se pueda resizear el flotante, para que lo ajuste cada uno a su gusto y guarde eso".
describe('a floating window the user resizes', () => {
  const saved = vi.fn();
  function Resizable({ start = {}, mail = null, minimized = false }) {
    const [size, setSize] = useState(start);
    return (
      <>
        <style>{'.w400 { --floating-width: 400px } .w600 { --floating-width: 600px }'}</style>
        <Box
          name="Chat"
          className="w400"
          minimized={minimized}
          size={size}
          onResize={(change) => {
            saved(change);
            setSize((now) => ({ ...now, ...change }));
          }}
        />
        {mail && <Box name="Mail" className="w600" minimized={mail === 'bar'} />}
      </>
    );
  }
  const mount = async (width, height, props) => {
    saved.mockClear();
    await page.viewport(width, height);
    return render(<Resizable {...props} />);
  };
  const box = () => {
    const { width, height, right, bottom, left, top } = rect('Chat');
    return Object.fromEntries(Object.entries({ width, height, right, bottom, left, top }).map(([k, v]) => [k, Math.round(v)]));
  };
  const edge = (name) => page.getByRole('separator', { name });
  // A real mouse drag of `handle` to a point of the screen.
  const drag = async (handle, x, y) => {
    const target = document.createElement('div');
    target.style.cssText = `position:fixed;left:${x}px;top:${y}px;width:2px;height:2px;pointer-events:none`;
    document.body.append(target);
    await userEvent.dragAndDrop(handle, target, { force: true });
    target.remove();
  };

  it('from its left edge, its top edge and its corner, saving only what was dragged', async () => {
    await mount(1440, 900);
    const before = box();
    await drag(edge('Ancho de la ventana'), before.left - 150, 500);
    const wide = box();
    expect(wide.width).toBeGreaterThan(before.width + 130);
    expect([wide.right, wide.bottom, wide.height]).toEqual([before.right, before.bottom, before.height]);
    expect(saved.mock.calls).toEqual([[{ width: wide.width }]]);

    await drag(edge('Alto de la ventana'), 1200, before.top + 100);
    const low = box();
    expect(low.height).toBeLessThan(before.height - 80);
    expect(low.width).toBe(wide.width);
    expect(saved).toHaveBeenLastCalledWith({ height: low.height });

    await drag(document.querySelector('[data-corner]'), low.left + 60, low.top - 60);
    const both = box();
    expect(both.width).toBeLessThan(low.width);
    expect(both.height).toBeGreaterThan(low.height);
    expect(saved).toHaveBeenLastCalledWith({ width: both.width, height: both.height });
    expect(saved).toHaveBeenCalledTimes(3);
  });

  it('never smaller than usable, nor out of the screen', async () => {
    await mount(1366, 768);
    await drag(document.querySelector('[data-corner]'), 1330, 760);
    expect(box()).toMatchObject({ width: 340, height: 480 });
    await drag(document.querySelector('[data-corner]'), 0, 0);
    const { left, top } = box();
    expect(left).toBeGreaterThanOrEqual(0);
    expect(top).toBeGreaterThanOrEqual(56);
    expect(saved).toHaveBeenLastCalledWith({ width: box().width, height: box().height });
  });

  it('a click on an edge saves nothing', async () => {
    await mount(1366, 768);
    await userEvent.click(edge('Ancho de la ventana'));
    expect(saved).not.toHaveBeenCalled();
  });

  it('with the keyboard too, saved once when the key is let go', async () => {
    await mount(1366, 768);
    edge('Ancho de la ventana').element().focus();
    await userEvent.keyboard('{ArrowLeft>3/}');
    expect(box().width).toBeGreaterThan(400);
    expect(saved.mock.calls).toEqual([[{ width: box().width }]]);
    edge('Alto de la ventana').element().focus();
    const { height } = box();
    await userEvent.keyboard('{ArrowDown}');
    expect(box().height).toBeLessThan(height);
    expect(saved).toHaveBeenLastCalledWith({ height: box().height });
  });

  it('a size saved on a bigger screen fits this one, and changing one side keeps the other as saved', async () => {
    await mount(1366, 768, { start: { width: 1800, height: 1000 } });
    const fit = box();
    expect(fit.left).toBeGreaterThanOrEqual(0);
    expect(fit.top).toBeGreaterThanOrEqual(56);
    expect(saved).not.toHaveBeenCalled();
    await drag(edge('Ancho de la ventana'), 700, 400);
    expect(saved.mock.calls).toEqual([[{ width: box().width }]]);
    await page.viewport(1920, 1200);
    expect(box().height).toBe(1000);
  });

  it.each([1366, 1440])('beside an open Mail at %i it gives way, and Mail keeps its own', async (width) => {
    const view = await mount(width, 768, { start: { width: 900 }, mail: 'open' });
    const mail = rect('Mail');
    expect(mail.width).toBe(600);
    expect(box().left).toBeGreaterThanOrEqual(0);
    expect(box().right).toBeLessThan(mail.left);
    expect(box().width).toBeGreaterThanOrEqual(340);
    await view.rerender(<Resizable mail="bar" />);
    expect(rect('Mail').width).toBe(320);
    expect(box().width).toBe(900);
  });

  it('minimized, or on a phone, there is nothing to drag and its size is not used', async () => {
    const view = await mount(1366, 768, { start: { width: 900, height: 600 } });
    await view.rerender(<Resizable minimized />);
    expect(box().width).toBe(320);
    expect(page.getByRole('separator').elements()).toEqual([]);
    await view.rerender(<Resizable />);
    await page.viewport(390, 844);
    expect(box()).toMatchObject({ left: 0, width: 390, top: 56, bottom: 844 });
    expect(page.getByRole('separator').elements()).toEqual([]);
  });

  it('a window without a size to give, like Mail, has no handles', async () => {
    await page.viewport(1366, 768);
    await render(<Box name="Mail" className="w600" />);
    expect(document.querySelectorAll('[role="separator"], [data-corner]')).toHaveLength(0);
  });
});
