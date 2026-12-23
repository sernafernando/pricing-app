/** Checks shared by the phone tests (tablas-celular). They read the rendered page: real CSS, real Chromium. */
import { expect } from 'vitest';

export const quieto = () => Promise.all(document.getAnimations().filter((a) => a.effect.getComputedTiming().endTime !== Infinity).map((a) => a.finished.catch(() => {})));
export const sinAnchoDeMas = () => expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
/** On screen, whole, and with nothing over it. */
export const seToca = (el) => {
  const r = el.getBoundingClientRect();
  expect(r.left).toBeGreaterThanOrEqual(0);
  expect(r.right).toBeLessThanOrEqual(window.innerWidth);
  expect(r.top).toBeGreaterThanOrEqual(0);
  expect(r.bottom).toBeLessThanOrEqual(window.innerHeight);
  expect(el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2))).toBe(true);
};
/** Slides the table to its end: its last column is whole and the one that names the row is still there. */
export function llegaAlFinal(nombre, tabla = document.querySelector('table')) {
  const caja = tabla.parentElement;
  caja.scrollIntoView({ block: 'center' });
  caja.scrollLeft = caja.scrollWidth;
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
const DESLIZAN = /_(\w*[tT]abs|board|tablero)_|modal-tabs/;
/** Nothing inside the box goes past its right edge, except what slides by itself. */
export const nadaCortado = (caja) => {
  const borde = caja.getBoundingClientRect().right;
  const seDesliza = (e) => { for (let p = e.parentElement; p && p !== caja; p = p.parentElement) if (DESLIZAN.test(p.className) || p.querySelector(':scope > table')) return true; return false; };
  const fuera = [...caja.querySelectorAll('input, select, textarea, button, label, span, p')].filter((e) => {
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.right > borde + 1 && !seDesliza(e);
  });
  // A button shrunk under its own text.
  const apretados = [...caja.querySelectorAll('button')].filter((e) => e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1);
  expect(apretados.map((e) => e.textContent)).toEqual([]);
  expect(fuera.map((e) => `${e.tagName} ${e.textContent.slice(0, 30)}`)).toEqual([]);
};
