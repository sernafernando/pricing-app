/**
 * Calendario columns: in the week and day views the day columns of the header and the "Todo el día" row sit exactly
 * over the timed columns below, whether or not the timed grid shows its vertical scrollbar (the scrollbar used to take
 * its width from the timed grid only, so the columns drifted apart). The month header sits over the month cells the
 * same way. Measured with getBoundingClientRect at 1440 and 1024, light and dark. Invented events.
 *
 * Needs real scrollbars: Playwright's headless Chromium starts with `--hide-scrollbars`, which makes every scrollbar
 * 0px wide and hides this bug, so each scrolling case first asserts the scrollbar takes width. With
 * `VITE_CALENDARIO_COLUMNAS_SHOTS_DIR` it also takes the review screenshots:
 *
 *   VITE_CALENDARIO_COLUMNAS_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/odooCalendarioColumnas.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import OdooCalendario from '../../pages/OdooCalendario';
import styles from '../../components/odooCalendario/Calendario.module.css';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (code) => code === 'odoo.calendario_tareas', cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const SHOTS_DIR = import.meta.env.VITE_CALENDARIO_COLUMNAS_SHOTS_DIR;
const ROOT_ID = 'calendario-root';
const TOLERANCIA = 0.5;

const evento = (id, nombre, inicio, fin, extra) => ({
  id,
  nombre,
  inicio,
  fin,
  todo_el_dia: false,
  organizador: { usuario_id: 5, nombre: 'Ana Demo' },
  invitados: [],
  ubicacion: null,
  descripcion: null,
  privado: false,
  recurrente: false,
  cust_id: null,
  ref: null,
  invitados_editan: false,
  puede_editar: true,
  puede_borrar: true,
  ...extra,
});
const todoElDia = (id, nombre, desde, hasta) => evento(id, nombre, desde, hasta, { todo_el_dia: true });

// Week of Monday 7/12/2026: timed events every day from 08:00 to 19:00 (overlapping ones too), plus all-day ones,
// one of them spanning three days.
const SEMANA = ['2026-12-07', '2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11', '2026-12-12', '2026-12-13'];
const EVENTOS = [
  ...SEMANA.flatMap((dia, i) => [
    evento(100 + i * 4, `Reunión demo ${i + 1}`, `${dia}T08:00:00-03:00`, `${dia}T09:30:00-03:00`),
    evento(101 + i * 4, `Visita cliente demo ${i + 1}`, `${dia}T10:00:00-03:00`, `${dia}T12:00:00-03:00`),
    evento(102 + i * 4, `Llamada demo ${i + 1}`, `${dia}T11:00:00-03:00`, `${dia}T11:45:00-03:00`),
    evento(103 + i * 4, `Cierre demo ${i + 1}`, `${dia}T17:00:00-03:00`, `${dia}T19:00:00-03:00`),
  ]),
  todoElDia(200, 'Inventario demo', '2026-12-09', '2026-12-11'),
  todoElDia(201, 'Feriado demo', '2026-12-08', '2026-12-08'),
  todoElDia(202, 'Capacitación demo', '2026-12-09', '2026-12-09'),
];

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === '/odoo/calendario/eventos') return Promise.resolve({ data: EVENTOS });
    if (url === '/odoo/calendario/cumpleanos') return Promise.resolve({ data: [] });
    if (url === '/odoo/calendario/personas') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: [] });
  });
});

afterAll(() => vi.restoreAllMocks());

const shot = async (name) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};

const abrir = (query) =>
  render(
    <MemoryRouter initialEntries={[`/calendario?${query}`]}>
      <div id={ROOT_ID}>
        <OdooCalendario />
      </div>
    </MemoryRouter>,
  );

const bordes = (el) => {
  const r = el.getBoundingClientRect();
  return { left: r.left, right: r.right };
};

const expectMismasColumnas = (arriba, abajo, que) => {
  expect(arriba.length, `${que}: column count`).toBe(abajo.length);
  arriba.forEach((celda, i) => {
    const a = bordes(celda);
    const b = bordes(abajo[i]);
    const nombre = `${que}, column ${i + 1} (${abajo[i].getAttribute('aria-label')})`;
    expect(Math.abs(a.left - b.left), `${nombre}: left ${a.left} vs ${b.left}`).toBeLessThanOrEqual(TOLERANCIA);
    expect(Math.abs(a.right - b.right), `${nombre}: right ${a.right} vs ${b.right}`).toBeLessThanOrEqual(TOLERANCIA);
  });
};

const grupos = () => [...document.querySelectorAll('[role="group"][aria-label]')];

// Week and day: the timed columns, the all-day cells and the header cells, in day order.
function columnasTiempo() {
  const celdasTodoElDia = grupos().filter((g) => g.getAttribute('aria-label').endsWith(', todo el día'));
  const columnas = celdasTodoElDia.map((celda) => {
    const nombre = celda.getAttribute('aria-label').replace(/, todo el día$/, '');
    return grupos().find((g) => g.getAttribute('aria-label') === nombre);
  });
  const cabecera = [...document.querySelector(`.${styles.cabeceraDias}`).querySelectorAll(`.${styles.cabeceraDia}`)];
  return { celdasTodoElDia, columnas, cabecera };
}

const ancho = (el) => el.offsetWidth - el.clientWidth;

describe.each(['light', 'dark'])('Calendario columns, %s theme', (theme) => {
  describe.each([
    // [view, query, width, height, does the timed grid scroll]
    ['semana', 'vista=semana&fecha=2026-12-09', 1440, 900, true],
    ['semana', 'vista=semana&fecha=2026-12-09', 1440, 1800, false],
    ['semana', 'vista=semana&fecha=2026-12-09', 1024, 768, true],
    ['dia', 'vista=dia&fecha=2026-12-09', 1440, 900, true],
    ['dia', 'vista=dia&fecha=2026-12-09', 1440, 1800, false],
    ['dia', 'vista=dia&fecha=2026-12-09', 1024, 768, true],
  ])('%s view (%s) at %ix%i', (vista, query, w, h, scrolls) => {
    beforeEach(async () => {
      await page.viewport(w, h);
      setTheme(theme);
    });

    it(`header and all-day columns sit over the timed columns (${scrolls ? 'scrolling' : 'not scrolling'})`, async () => {
      abrir(query);
      await expect.element(page.getByText('Inventario demo').first()).toBeVisible();
      await expect.element(page.getByText('Visita cliente demo 3').first()).toBeVisible();

      const horas = document.querySelector(`.${styles.horas}`);
      // The condition under test really holds: a scrollbar takes width when it scrolls, none when it does not.
      expect(horas.scrollHeight > horas.clientHeight, 'timed grid scrolls').toBe(scrolls);
      if (scrolls) expect(ancho(horas), 'scrollbar width').toBeGreaterThan(0);

      const { celdasTodoElDia, columnas, cabecera } = columnasTiempo();
      expect(columnas.length).toBe(vista === 'semana' ? 7 : 1);
      expect(columnas.every(Boolean)).toBe(true);
      await shot(`${vista}-${w}x${h}-${scrolls ? 'scroll' : 'sin-scroll'}-${theme}`);
      expectMismasColumnas(celdasTodoElDia, columnas, 'all-day row');
      expectMismasColumnas(cabecera, columnas, 'header');
    });
  });

  describe.each([
    // [width, height, does the month grid scroll]
    [1440, 620, true],
    [1440, 1600, false],
    [1024, 600, true],
  ])('mes view at %ix%i', (w, h, scrolls) => {
    beforeEach(async () => {
      await page.viewport(w, h);
      setTheme(theme);
    });

    it(`the weekday header sits over the month cells (${scrolls ? 'scrolling' : 'not scrolling'})`, async () => {
      abrir('vista=mes&fecha=2026-12-09');
      await expect.element(page.getByText('Inventario demo').first()).toBeVisible();

      const mes = document.querySelector(`.${styles.mes}`);
      expect(mes.scrollHeight > mes.clientHeight, 'month grid scrolls').toBe(scrolls);
      if (scrolls) expect(ancho(mes), 'scrollbar width').toBeGreaterThan(0);
      const cabecera = [...document.querySelector(`.${styles.cabeceraMes}`).querySelectorAll(`.${styles.cabeceraDia}`)];
      const primeraSemana = [...mes.querySelectorAll(`.${styles.celda}`)].slice(0, 7);
      await shot(`mes-${w}x${h}-${scrolls ? 'scroll' : 'sin-scroll'}-${theme}`);
      expectMismasColumnas(cabecera, primeraSemana, `month header (${scrolls ? 'scrolling' : 'not scrolling'})`);
    });
  });
});
