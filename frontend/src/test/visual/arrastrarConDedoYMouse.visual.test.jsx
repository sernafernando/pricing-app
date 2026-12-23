/**
 * What moves a task or an event is what touches it, not how wide the window is (tablas-celular): with a finger, only
 * holding it still first; with a mouse, dragging it at once. An upright phone, a phone on its side, a tablet, a whole
 * and a half window on a computer. Real pages and CSS, real Chromium, invented data.
 *
 *   run_tests.sh frontend src/test/visual/arrastrarConDedoYMouse.visual.test.jsx
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { dedo, espera, quieto } from './celularHelpers';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import Tareas from '../../pages/Tareas';
import OdooCalendario from '../../pages/OdooCalendario';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true, tieneAlgunPermiso: () => true }) }));

const ETAPAS = [{ id: 1, nombre: 'Pendiente', plegada: false }];
const tarea = (id) => ({ id, nombre: `Tarea inventada ${id}`, proyecto: { id: 7, nombre: 'Proyecto inventado' }, etapa: ETAPAS[0], etapa_id: 1, orden: id, prioridad: 0, vence: null, vencida: false, estado: '01_in_progress', asignados: [], etiquetas: [] });
const EVENTO = {
  id: 1, nombre: 'Visita inventada', inicio: '2026-12-09T10:00:00-03:00', fin: '2026-12-09T11:00:00-03:00', todo_el_dia: false, organizador: { usuario_id: 5, nombre: 'Persona Inventada' }, invitados: [],
  ubicacion: null, descripcion: null, privado: false, recurrente: false, cust_id: null, ref: null, invitados_editan: false, puede_editar: true, puede_borrar: true,
};
const RESPUESTAS = [
  [/^\/odoo\/tareas\/proyectos$/, [{ id: 7, nombre: 'Proyecto inventado', mis_abiertas: 3 }]],
  [/^\/odoo\/tareas\/proyectos\/\d+\/tablero$/, { etapas: ETAPAS, tareas: [1, 2, 3].map(tarea) }],
  [/^\/odoo\/calendario\/eventos$/, [EVENTO]],
];

let escrituras;
beforeEach(() => {
  window.localStorage.clear();
  window.localStorage.setItem('token', 'x');
  setTheme('light');
  escrituras = [];
  // No request leaves the browser: whatever the page asks for is answered here.
  api.defaults.adapter = async (config) => {
    const ruta = config.url.split('?')[0];
    if (config.method !== 'get') escrituras.push(`${config.method} ${ruta}`);
    const data = config.method === 'patch' ? EVENTO : RESPUESTAS.find(([patron]) => patron.test(ruta))?.[1] ?? [];
    return { data, status: 200, statusText: 'OK', headers: {}, config };
  };
});

const PANTALLAS = {
  Tareas: { ui: <Tareas />, ruta: '/tareas', pieza: 'section button[aria-label^="Abrir"]', guarda: 'post /odoo/tareas/1/mover' },
  'Calendario, semana': { ui: <OdooCalendario />, ruta: '/calendario?vista=semana&fecha=2026-12-09', pieza: 'button[aria-label*="Visita inventada"]', guarda: 'patch /odoo/calendario/eventos/1' },
  'Calendario, mes': { ui: <OdooCalendario />, ruta: '/calendario?vista=mes&fecha=2026-12-09', pieza: 'button[aria-label*="Visita inventada"]', guarda: 'patch /odoo/calendario/eventos/1' },
};

describe.each(Object.entries(PANTALLAS))('%s', (nombre, { ui, ruta, pieza, guarda }) => {
  const abrir = async (ancho, alto) => {
    await page.viewport(ancho, alto);
    await render(<MemoryRouter initialEntries={[ruta]}>{ui}</MemoryRouter>);
    await expect.poll(() => document.querySelector(pieza)).not.toBeNull();
    await quieto();
    const el = document.querySelector(pieza);
    el.scrollIntoView({ block: 'center' });
    // Down to the next card, an hour and a half later, or the next week.
    const paso = { Tareas: 1.2 * (document.querySelectorAll(pieza)[1]?.getBoundingClientRect().top - el.getBoundingClientRect().top), 'Calendario, semana': 72 }[nombre] ?? el.closest('[class*="_celda"], [class*="_dia"]').getBoundingClientRect().height;
    return { el, paso };
  };

  it.each([[390, 844], [844, 390], [1024, 768]])('a finger at %ix%i: scrolling moves nothing, holding first does', async (ancho, alto) => {
    const { el, paso } = await abrir(ancho, alto);
    // `none` would leave the page without scrolling wherever there is a card.
    expect(getComputedStyle(el).touchAction).not.toBe('none');
    await dedo(el, { dy: paso });
    expect(escrituras).toEqual([]);
    await dedo(el, { dy: paso, quietoMs: 400 });
    await expect.poll(() => escrituras).toEqual([guarda]);
  });

  it.each([[1366, 768], [683, 768]])('a mouse at %ix%i: drags at once, and a click only opens', async (ancho, alto) => {
    const { el, paso } = await abrir(ancho, alto);
    await userEvent.dragAndDrop(el, document.documentElement, {
      sourcePosition: { x: 20, y: 8 },
      targetPosition: { x: el.getBoundingClientRect().left + 20 + window.scrollX, y: el.getBoundingClientRect().top + 8 + paso + window.scrollY },
      steps: 8,
    });
    await expect.poll(() => escrituras).toEqual([guarda]);
    expect(document.querySelector('.modal-tesla')).toBeNull();
    // dnd-kit swallows any click in the 50 ms after a drop, so the drop itself opens nothing.
    await espera(100);
    await userEvent.click(document.querySelector(pieza));
    await expect.poll(() => document.querySelector('.modal-tesla')).not.toBeNull();
    expect(escrituras).toEqual([guarda]);
  });
});
