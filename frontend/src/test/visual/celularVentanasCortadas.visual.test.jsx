/**
 * Tareas, Sanciones and Vacaciones on a phone (tablas-celular): their windows fit with their buttons in reach, their
 * tables slide with the name pinned, and a finger that scrolls the board of Tareas never moves a task. The Document
 * Designer says it is for a computer. Real pages and CSS, real Chromium, invented data.
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularVentanasCortadas.visual.test.jsx
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import { filas, llegaAlFinal, nadaCortado, quieto, seToca, sinAnchoDeMas } from './celularHelpers';
import api from '../../services/api';
import Tareas from '../../pages/Tareas';
import RRHHSanciones from '../../pages/RRHHSanciones';
import RRHHVacaciones from '../../pages/RRHHVacaciones';
import DocumentDesigner from '../../pages/DocumentDesigner';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true, tieneAlgunPermiso: () => true }) }));
const disenador = vi.hoisted(() => ({ abiertos: 0, cerrados: 0 }));
vi.mock('@pdfme/ui', () => ({
  Designer: class {
    constructor() { disenador.abiertos += 1; }
    destroy() { disenador.cerrados += 1; }
  },
}));
vi.mock('../../utils/pdfmePlugins', () => ({ plugins: {} }));
vi.mock('../../utils/pdfmeFonts', () => ({ getFont: async () => ({}) }));

const SHOTS_DIR = import.meta.env.VITE_CELULAR_SHOTS_DIR;
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

const LARGO = 'Llamar al cliente inventado por la entrega demorada del pedido de la semana pasada';
const PERSONA = 'Apellido Inventado Largo, Persona';
const varios = (fila) => Array.from({ length: 8 }, (_, i) => ({ ...fila, id: i + 1 }));
const PERSONAS = Array.from({ length: 12 }, (_, i) => ({ usuario_id: i + 1, nombre: `Persona Inventada ${i + 1}` }));
const ETAPAS = ['Pendiente', 'En curso', 'Hecho'].map((nombre, i) => ({ id: i + 1, nombre, plegada: i === 2 }));
const PROYECTO = { id: 7, nombre: 'Proyecto inventado de nombre muy largo para el celular', mis_abiertas: 3 };
const TAREA = {
  id: 1, nombre: LARGO, proyecto: PROYECTO, etapa: ETAPAS[0], etapa_id: 1, orden: 1, prioridad: 1, vence: '2026-12-08T23:59:59-03:00', vencida: true, estado: '02_changes_requested',
  asignados: [PERSONAS[0]], etiquetas: ['Urgente'], descripcion: 'Descripción inventada', cust_id: 100, ref: 'Pedido 100',
};
const EMPLEADO = { id: 1, legajo: '1042', nombre: 'Persona Inventada', apellido: 'Apellido Inventado Largo' };
const SANCION = { empleado_id: 1, empleado_nombre: PERSONA, tipo_sancion_id: 1, fecha: '2026-12-22', motivo: 'Motivo inventado bastante largo para la tabla', fecha_desde: '2026-12-23', fecha_hasta: '2026-12-26', anulada: false, descripcion: LARGO, texto_sancion: LARGO };
const TIPO = { nombre: 'Tipo de sanción inventado', orden: 1, requiere_descuento: true, activo: true };
const TEXTO = { nombre: 'Texto predefinido inventado', orden: 1, activo: true, texto: 'Se notifica a {nombre_empleado}, legajo {legajo}, por {motivo_detallado}.' };
const PERIODO = { empleado_id: 1, empleado_nombre: PERSONA, anio: 2026, antiguedad_anios: 5, dias_correspondientes: 21, dias_gozados: 7, dias_pendientes: 14 };
const SOLICITUD = { empleado_id: 1, empleado_nombre: PERSONA, periodo_anio: 2026, fecha_desde: '2027-01-04', fecha_hasta: '2027-01-17', dias_solicitados: 14, estado: 'pendiente', motivo_rechazo: null };

const RESPUESTAS = [
  [/^\/odoo\/tareas\/proyectos$/, [PROYECTO, { id: 8, nombre: 'Otro proyecto', mis_abiertas: 0 }]],
  [/^\/odoo\/tareas\/proyectos\/\d+\/tablero$/, { etapas: ETAPAS, tareas: varios(TAREA).map((t) => ({ ...t, orden: t.id })) }],
  [/^\/odoo\/tareas\/proyectos\/\d+$/, { ...PROYECTO, miembros: PERSONAS.slice(0, 2), etapas: ETAPAS }],
  [/^\/odoo\/tareas\/mias$/, varios(TAREA)],
  [/^\/odoo\/calendario\/personas$/, PERSONAS],
  [/^\/rrhh\/empleados$/, { items: varios(EMPLEADO), total: 8 }],
  [/placeholders$/, { nombre_empleado: 'Nombre completo del empleado', legajo: 'Legajo del empleado', fecha_suspension_desde: 'Primer día de la suspensión, inclusive' }],
  [/^\/rrhh\/sanciones$/, { items: varios(SANCION), total: 128 }],
  [/sancion.*textos|textos-predefinidos/, varios(TEXTO)],
  [/tipos-sancion/, varios(TIPO)],
  [/^\/rrhh\/vacaciones\/periodos$/, { items: varios(PERIODO), total: 8 }],
  [/^\/rrhh\/vacaciones\/solicitudes$/, { items: varios(SOLICITUD), total: 128 }],
  [/^\/document-templates\/contextos$/, ['ventas']],
];

let escrituras;
beforeEach(() => {
  window.localStorage.clear();
  window.localStorage.setItem('token', 'x');
  escrituras = [];
  disenador.abiertos = 0;
  disenador.cerrados = 0;
  // No request leaves the browser: whatever the page asks for is answered here.
  api.defaults.adapter = async (config) => {
    const ruta = config.url.split('?')[0];
    if (config.method !== 'get') escrituras.push(`${config.method} ${ruta}`);
    return { data: RESPUESTAS.find(([patron]) => patron.test(ruta))?.[1] ?? [], status: 200, statusText: 'OK', headers: {}, config };
  };
});

async function pantalla(ancho, alto, theme, ui) {
  await page.viewport(ancho, alto);
  setTheme(theme);
  return render(<MemoryRouter>{ui}</MemoryRouter>);
}

/** The window on top: its X and its buttons are in reach without scrolling, and nothing in it is cut. */
async function ventanaEntra(botones) {
  await expect.poll(() => document.querySelector('.modal-tesla')).not.toBeNull();
  await quieto();
  const ventana = [...document.querySelectorAll('.modal-tesla')].at(-1);
  seToca(ventana.querySelector('.btn-close-tesla'));
  const pie = ventana.querySelector('.modal-footer-tesla');
  for (const nombre of botones) seToca([...pie.querySelectorAll('button')].find((b) => b.textContent.trim() === nombre));
  nadaCortado(ventana);
  // The fields of a form are as wide as each other, not each its own width.
  const anchos = [...ventana.querySelectorAll('[class*="_formGroup_"] :is(input, select, textarea)')].filter((c) => !c.closest('[class*="_placeholderGrid_"], [class*="_configForm_"]')).map((c) => Math.round(c.getBoundingClientRect().width));
  expect(new Set(anchos).size).toBeLessThanOrEqual(1);
  ventana.querySelectorAll('input:not([type="checkbox"]), select, textarea').forEach((campo) => expect(parseFloat(getComputedStyle(campo).fontSize)).toBeGreaterThanOrEqual(16));
  sinAnchoDeMas();
  return ventana;
}

const espera = (ms) => new Promise((listo) => { setTimeout(listo, ms); });
/** A finger, as the browser reports it: a touch that moves in steps, after holding still for `quietoMs`. */
async function dedo(el, { dx = 0, dy = 0, quietoMs = 0 }) {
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

describe.each([
  [360, 640, 'light'],
  [390, 844, 'light'],
  [390, 844, 'dark'],
])('phone %ix%i %s', (ancho, alto, theme) => {
  const abrir = (ui) => pantalla(ancho, alto, theme, ui);
  const boton = (screen, name) => screen.getByRole('button', { name, exact: true }).first().element();

  it('tareas: the board fits, and its windows keep their buttons in reach', async () => {
    const screen = await abrir(<Tareas />);
    await expect.poll(() => document.querySelectorAll('section button[aria-label^="Abrir"]').length).toBe(8);
    sinAnchoDeMas();
    ['Nueva tarea', 'Editar proyecto', 'Nuevo proyecto'].forEach((nombre) => seToca(boton(screen, nombre)));
    await shot(`tareas-${ancho}-${theme}`);
    for (const [abre, guarda] of [['Nueva tarea', 'Crear'], ['Nuevo proyecto', 'Crear'], ['Editar proyecto', 'Guardar'], [`Abrir ${LARGO}`, 'Guardar']]) {
      boton(screen, abre).click();
      if (abre === 'Editar proyecto') {
        await expect.poll(() => document.querySelector('[aria-label="Etapa 1"]')).not.toBeNull();
        [...document.querySelectorAll('.modal-tesla button')].find((b) => b.textContent === 'Agregar etapa').click();
        await expect.poll(() => document.querySelector('[aria-label="Etapa 4"]')).not.toBeNull();
      }
      await ventanaEntra(['Cancelar', guarda]);
      document.querySelectorAll('.modal-tesla [aria-label^="Etapa"]').forEach((campo) => expect(campo.clientWidth).toBeGreaterThan(110));
      await shot(`tareas-${abre.split(' ').slice(0, 2).join('-')}-${ancho}-${theme}`);
      document.querySelector('.modal-tesla .btn-close-tesla').click();
      await expect.poll(() => document.querySelector('.modal-tesla')).toBeNull();
    }
    expect(escrituras).toEqual([]);
  });

  it('tareas: a finger that scrolls never moves a task; holding the card does', async () => {
    const screen = await abrir(<Tareas />);
    const tarjetas = () => document.querySelectorAll('section button[aria-label^="Abrir"]');
    await expect.poll(() => tarjetas().length).toBe(8);
    const paso = tarjetas()[1].getBoundingClientRect().top - tarjetas()[0].getBoundingClientRect().top;
    // `none` would leave the page without scrolling wherever there is a card.
    expect(getComputedStyle(tarjetas()[0]).touchAction).not.toBe('none');
    await dedo(tarjetas()[0], { dy: paso * 1.2 });
    expect(escrituras).toEqual([]);
    await dedo(tarjetas()[0], { dy: paso * 1.2, quietoMs: 400 });
    await expect.poll(() => escrituras).toEqual(['post /odoo/tareas/1/mover']);
    expect(screen.getByRole('alert').query()).toBeNull();
  });

  it('mis tareas: every column is reached', async () => {
    const screen = await abrir(<Tareas />);
    screen.getByRole('tab', { name: 'Mis tareas' }).element().click();
    await expect.poll(filas).toBe(8);
    sinAnchoDeMas();
    expect(document.querySelector('thead').textContent).toBe('TareaProyectoVenceEstado');
    document.querySelectorAll('thead th').forEach((th) => expect(th.clientWidth).toBeGreaterThan(0));
    llegaAlFinal('Tarea');
    await shot(`mis-tareas-${ancho}-${theme}`);
  });

  it('sanciones: the table slides, a row opens whole and every window fits', async () => {
    const screen = await abrir(<RRHHSanciones />);
    await expect.poll(filas).toBe(8);
    sinAnchoDeMas();
    ['Tipos', 'Nueva sancion'].forEach((nombre) => seToca(boton(screen, nombre)));
    await shot(`sanciones-${ancho}-${theme}`);
    llegaAlFinal('Empleado');
    document.querySelector('table tbody tr td').click();
    const ficha = screen.getByRole('dialog');
    await expect.element(ficha).toBeVisible();
    await quieto();
    ['Ver detalle', 'Generar PDF', 'Anular sancion'].forEach((nombre) => expect(ficha.getByRole('button', { name: nombre }).query()).not.toBeNull());
    await shot(`sanciones-ficha-${ancho}-${theme}`);
    ficha.getByRole('button', { name: 'Anular sancion' }).element().click();
    await ventanaEntra(['Cancelar', 'Confirmar anulacion']);
    await shot(`sanciones-anular-${ancho}-${theme}`);
    document.querySelector('.modal-tesla .btn-close-tesla').click();
    document.querySelector('td button[title="Ver detalle"]').click();
    await ventanaEntra(['Generar PDF', 'Cerrar']);
    await shot(`sanciones-detalle-${ancho}-${theme}`);
    document.querySelector('.modal-tesla .btn-close-tesla').click();
    boton(screen, 'Nueva sancion').click();
    const nueva = await ventanaEntra(['Cancelar', 'Crear sancion']);
    await shot(`sanciones-nueva-${ancho}-${theme}`);
    nueva.querySelector('button[title="Ver placeholders disponibles"]').click();
    await expect.poll(() => document.querySelectorAll('.modal-tesla').length).toBe(2);
    const ayuda = (await ventanaEntra(['Cerrar'])).querySelector('.modal-body-tesla');
    expect(ayuda.scrollWidth).toBeLessThanOrEqual(ayuda.clientWidth);
    await shot(`sanciones-ayuda-${ancho}-${theme}`);
    expect(escrituras).toEqual([]);
  });

  it.each(['Tipos de sancion', 'Textos predefinidos'])('sanciones, configuración: %s fits', async (solapa) => {
    const screen = await abrir(<RRHHSanciones />);
    await expect.poll(filas).toBe(8);
    boton(screen, 'Tipos').click();
    await expect.element(screen.getByRole('button', { name: solapa })).toBeVisible();
    screen.getByRole('button', { name: solapa }).element().click();
    await expect.poll(() => document.querySelectorAll('.modal-tesla tbody tr').length).toBe(8);
    const ventana = await ventanaEntra(['Cerrar']);
    llegaAlFinal('Nombre', ventana.querySelector('table'));
    ventana.querySelector('td button[title="Editar"]').click();
    const guardar = screen.getByRole('button', { name: 'Guardar cambios' });
    await expect.element(guardar).toBeInTheDocument();
    guardar.element().scrollIntoView({ block: 'center' });
    nadaCortado(ventana);
    await shot(`sanciones-config-${solapa.split(' ')[0]}-${ancho}-${theme}`);
  });

  it('vacaciones: both tables slide, a row opens whole and every window fits', async () => {
    const screen = await abrir(<RRHHVacaciones />);
    await expect.poll(filas).toBe(8);
    sinAnchoDeMas();
    seToca(boton(screen, 'Nueva Solicitud'));
    await shot(`vacaciones-${ancho}-${theme}`);
    llegaAlFinal('Empleado');
    screen.getByRole('button', { name: /^Solicitudes/ }).element().click();
    await expect.poll(() => document.querySelector('thead').textContent).toContain('Motivo Rechazo');
    await expect.poll(filas).toBe(8);
    sinAnchoDeMas();
    llegaAlFinal('Empleado');
    await shot(`vacaciones-solicitudes-${ancho}-${theme}`);
    document.querySelector('table tbody tr td').click();
    const ficha = screen.getByRole('dialog');
    await expect.element(ficha).toBeVisible();
    await quieto();
    // "Cancelar" alone, in a sheet, reads as "close this".
    ['Aprobar', 'Rechazar', 'Cancelar solicitud'].forEach((nombre) => expect(ficha.getByRole('button', { name: nombre, exact: true }).query()).not.toBeNull());
    await shot(`vacaciones-ficha-${ancho}-${theme}`);
    ficha.getByRole('button', { name: 'Rechazar' }).element().click();
    // Without a reason, "Rechazar" is off.
    await screen.getByPlaceholder('Indique el motivo del rechazo...').fill('Motivo inventado');
    await ventanaEntra(['Cancelar', 'Rechazar']);
    document.querySelector('.modal-tesla .btn-close-tesla').click();
    document.querySelector('td button[title="Cancelar"]').click();
    await ventanaEntra(['Volver', 'Confirmar cancelación']);
    document.querySelector('.modal-tesla .btn-close-tesla').click();
    boton(screen, 'Nueva Solicitud').click();
    await ventanaEntra(['Cancelar', 'Crear Solicitud']);
    await shot(`vacaciones-nueva-${ancho}-${theme}`);
    expect(escrituras).toEqual([]);
  });

  it('designer: says it is for a computer, and does not load the editor', async () => {
    const screen = await abrir(<DocumentDesigner />);
    await expect.element(screen.getByRole('heading', { name: 'Document Designer se usa desde la computadora' })).toBeVisible();
    sinAnchoDeMas();
    expect(screen.getByRole('button').query()).toBeNull();
    await espera(100);
    expect(disenador.abiertos).toBe(0);
    await shot(`designer-${ancho}-${theme}`);
  });
});

it('with the keyboard open, the buttons of a new task and of a new leave request stay in reach', async () => {
  // Android shrinks the page to what the keyboard leaves.
  for (const [Pagina, abre, guarda] of [[Tareas, 'Nueva tarea', 'Crear'], [RRHHVacaciones, 'Nueva Solicitud', 'Crear Solicitud'], [RRHHSanciones, 'Nueva sancion', 'Crear sancion']]) {
    const screen = await pantalla(360, 640, 'light', <Pagina />);
    const boton = screen.getByRole('button', { name: abre, exact: true });
    await expect.element(boton).toBeVisible();
    boton.element().click();
    await expect.poll(() => document.querySelector('.modal-tesla')).not.toBeNull();
    await page.viewport(360, 340);
    await ventanaEntra(['Cancelar', guarda]);
    screen.unmount();
  }
});

it('designer: a computer window made narrow and wide again keeps the editor, with what is not saved', async () => {
  const screen = await pantalla(1366, 768, 'light', <DocumentDesigner />);
  await expect.poll(() => disenador.abiertos).toBeGreaterThan(0);
  const nombre = screen.getByPlaceholder('Nombre del template...');
  await nombre.fill('Sin guardar');
  await espera(200);
  const { cerrados } = disenador;
  await page.viewport(600, 768);
  await expect.element(screen.getByRole('heading', { name: 'Document Designer se usa desde la computadora' })).toBeVisible();
  await expect.element(nombre).not.toBeVisible();
  await page.viewport(1366, 768);
  await expect.element(nombre).toHaveValue('Sin guardar');
  await expect.element(nombre).toBeVisible();
  expect(disenador.cerrados).toBe(cerrados);
});
