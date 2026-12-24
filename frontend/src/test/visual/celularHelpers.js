/** Checks shared by the phone tests (tablas-celular). They read the rendered page: real CSS, real Chromium. */
import { expect } from 'vitest';

// The app has no box-sizing reset of its own: the only `* { box-sizing }` is in a stylesheet that loads with other
// pages (ModalInfoProducto.css). A page opened first, straight from its link, does not have it: that is what is tested.
document.head.append(Object.assign(document.createElement('style'), { textContent: 'html * { box-sizing: revert }' }));
export const quieto = () => Promise.all(document.getAnimations().filter((a) => a.effect.getComputedTiming().endTime !== Infinity).map((a) => a.finished.catch(() => {})));
export const sinAnchoDeMas = () => {
  const ancho = window.innerWidth;
  if (document.documentElement.scrollWidth <= ancho) return;
  // The culprits by name, so a failure says what to fix: not what slides inside a box that fits.
  const adentro = (e) => {
    let suelto = getComputedStyle(e).position === 'absolute';
    for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) {
      const { overflowX, position } = getComputedStyle(p);
      if (suelto && position === 'static') continue; // an absolute child escapes a box that is not its reference
      if (overflowX !== 'visible' && p.getBoundingClientRect().right <= ancho) return true;
      suelto = position === 'absolute';
    }
    return false;
  };
  const fuera = [...document.body.querySelectorAll('*')].filter((e) => e.getBoundingClientRect().right > ancho && !adentro(e)).slice(0, 12);
  expect(fuera.map((e) => `${e.tagName}.${e.className} ${Math.round(e.getBoundingClientRect().right)}`).join('\n'), `the page is ${document.documentElement.scrollWidth} px wide`).toBe('');
  expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(ancho);
};
/** On screen, whole, and with nothing over it. */
export const seToca = (el) => {
  const r = el.getBoundingClientRect();
  expect(r.left).toBeGreaterThanOrEqual(0);
  // Half a pixel: a scroll box's last item ends on a fraction.
  expect(r.right).toBeLessThanOrEqual(window.innerWidth + 0.5);
  expect(r.top).toBeGreaterThanOrEqual(0);
  expect(r.bottom).toBeLessThanOrEqual(window.innerHeight);
  expect(el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2))).toBe(true);
};
/** Slides the table to its end: its last column is whole and the one that names the row is still there. */
export function llegaAlFinal(nombre, tabla = document.querySelector('table')) {
  const caja = tabla.parentElement;
  caja.scrollIntoView({ block: 'center' });
  caja.scrollTo({ left: caja.scrollWidth, behavior: 'instant' });
  const borde = caja.getBoundingClientRect();
  const titulos = [...tabla.querySelectorAll('thead th')];
  expect(titulos.at(-1).getBoundingClientRect().right).toBeLessThanOrEqual(borde.right + 1);
  const columna = titulos.findIndex((th) => th.textContent.trim() === nombre);
  const fija = titulos[columna].getBoundingClientRect();
  expect(fija.left).toBeGreaterThanOrEqual(borde.left - 1);
  expect(fija.right).toBeLessThan(borde.right);
  const fila = tabla.querySelector('tbody tr');
  expect(Math.abs(fila.children[columna].getBoundingClientRect().height - fila.getBoundingClientRect().height)).toBeLessThanOrEqual(2);
}
export const filas = () => document.querySelectorAll('table tbody tr').length;
/** What slides sideways on purpose. A window's body also has `overflow: auto`, and there a cut field is a fault. */
const DESLIZAN = /_(\w*[tT]abs(Container)?|board|tablero)_|modal-tabs/;
/** Nothing inside the box goes past its right edge, except what slides by itself. */
export const nadaCortado = (caja) => {
  const borde = caja.getBoundingClientRect().right;
  const seDesliza = (e) => { for (let p = e.parentElement; p && p !== caja; p = p.parentElement) if (DESLIZAN.test(p.className) || p.querySelector(':scope > table')) return true; return false; };
  const fuera = [...caja.querySelectorAll('input, select, textarea, button, label, span, p')].filter((e) => {
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.right > borde + 1 && !seDesliza(e);
  });
  // A button shrunk under its own text. A switch has none: what sticks out of it is the area the finger hits.
  const apretados = [...caja.querySelectorAll("button:not([role='switch'][aria-label])")].filter((e) => e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1);
  expect(apretados.map((e) => e.textContent)).toEqual([]);
  expect(fuera.map((e) => `${e.tagName} ${e.textContent.slice(0, 30)}`)).toEqual([]);
};
export const espera = (ms) => new Promise((listo) => { setTimeout(listo, ms); });
/** A finger, as the browser reports it: a touch that moves in steps, after holding still for `quietoMs`. */
export async function dedo(el, { dx = 0, dy = 0, quietoMs = 0 }) {
  const r = el.getBoundingClientRect();
  const [x, y] = [r.left + 40, r.top + 20];
  const manda = (tipo, cx, cy) => {
    const toque = new Touch({ identifier: 1, target: el, clientX: cx, clientY: cy });
    const activos = tipo === 'end' ? [] : [toque];
    const punto = { bubbles: true, cancelable: true, isPrimary: true, pointerId: 5, pointerType: 'touch', button: 0, clientX: cx, clientY: cy };
    el.dispatchEvent(new PointerEvent({ start: 'pointerdown', move: 'pointermove', end: 'pointerup' }[tipo], punto));
    el.dispatchEvent(new TouchEvent(`touch${tipo}`, { bubbles: true, cancelable: true, touches: activos, targetTouches: activos, changedTouches: [toque] }));
  };
  manda('start', x, y);
  await espera(quietoMs);
  for (let paso = 1; paso <= 6; paso += 1) {
    manda('move', x + (dx * paso) / 6, y + (dy * paso) / 6);
    await espera(30);
  }
  manda('end', x + dx, y + dy);
  await espera(100);
}
